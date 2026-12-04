"""Publish the master recording of one recs session as a public MP3 player."""

import json
import re
import subprocess
import sys
from datetime import UTC, datetime
from hashlib import sha256
from html import escape
from math import ceil
from pathlib import Path
from shutil import copy2, move
from string import Template
from tempfile import TemporaryDirectory
from threading import Lock

import boto3
import tyro
from botocore import UNSIGNED
from botocore.config import Config
from nmr.nmr import Nmr
from pint import get_application_registry
from pydantic import BaseModel, PositiveInt
from tqdm import tqdm

ROOT = Path(__file__).resolve().parents[1]
PLAYER = ROOT / "auth/remite.ax.to"
BUCKET = "axto"
REGION = "nbg1"
ENDPOINT = f"{REGION}.your-objectstorage.com"
WEB_ROOT = "root@server.swirly.com:~ax/public_html/loop/"
PCM_FRAME_BYTES = 4
BLOCK_BYTES = 256 * 1024
MP3_SAMPLE_RATE = 48000
WAVEFORM_COLUMNS = 1000


class PublishMp3(BaseModel, frozen=True):
    session_directory: tyro.conf.Positional[Path]
    bitrate: PositiveInt = 160
    """Constant MP3 bitrate in kilobits per second."""
    player_only: bool = False
    """Refresh only the HTML for an already published session."""
    preview: bool = False
    """Build a local player and waveform without uploading anything."""
    no_upload: bool = False
    """Build the MP3 locally and print its path."""

    def run(self) -> None:
        if self.preview and self.player_only:
            raise ValueError("--preview and --player-only cannot be combined")
        if self.no_upload and self.player_only:
            raise ValueError("--no-upload and --player-only cannot be combined")
        if self.no_upload and self.preview:
            raise ValueError("--no-upload and --preview cannot be combined")
        session = self.session_directory.resolve()
        title, recorded_at = read_session_identity(session)
        slug = title.replace(" ", "-")
        if not re.fullmatch(r"[a-z0-9]+(?:-[a-z0-9]+)*", slug):
            raise ValueError(f"Cannot use {title!r} as a project directory")
        audio = None
        if not self.player_only:
            rate, spans = read_master(session)
            audio = cache_mp3(slug, spans, rate, self.bitrate)
            if self.no_upload:
                print(audio)
                return
            duration = (max(s.start + s.count for s in spans) - spans[0].start) / rate
        key = f"loop/{slug}/{slug}.mp3"
        source = f"https://{BUCKET}.{ENDPOINT}/{key}"
        date = datetime.fromisoformat(recorded_at).astimezone(UTC).strftime("%Y/%m/%d")
        with TemporaryDirectory() as directory:
            work = Path(directory)
            project = work / slug
            project.mkdir(mode=0o755)
            page = project / "index.html"
            page.write_text(
                Template((PLAYER / "player.html").read_text()).substitute(
                    title=escape(f"{date} - {title}"),
                    heading=escape(f"{title} - {recorded_at}"),
                    source=f"{slug}.mp3" if self.preview else escape(source),
                    feedback="" if self.preview else f"/loop/{slug}/feedback.cgi",
                    waveform="waveform.svg",
                    skip_minutes=10,
                    unheard_minutes=10,
                ),
                encoding="utf-8",
            )
            if audio is None:
                verify_public_audio(key)
                files, destination = page, WEB_ROOT + slug + "/"
            else:
                waveform = project / "waveform.svg"
                print("Rendering waveform...", flush=True)
                render_waveform(audio, duration, waveform)
                if self.preview:
                    preview = ROOT / "previews" / slug
                    preview.mkdir(parents=True, exist_ok=True)
                    copy2(audio, preview / f"{slug}.mp3")
                    for asset in (waveform, page):
                        move(asset, preview / asset.name)
                    print((preview / page.name).as_uri())
                    return
                copy2(ROOT / "auth/ax.to/player.htaccess", project / ".htaccess")
                cgi = project / "feedback.cgi"
                copy2(PLAYER / "playback_feedback.py", cgi)
                cgi.chmod(0o755)
                upload_audio(audio, key)
                files, destination = project, WEB_ROOT
            print("Uploading player page...", flush=True)
            subprocess.run(
                ["rsync", "-av", "--chown=ax:ax", str(files), destination],
                check=True,
            )
        print(f"https://ax.to/loop/{slug}")


class AudioRecord(BaseModel, frozen=True):
    path: Path
    stream_id: str
    clock_id: str
    frame_count: int
    sample_rate: PositiveInt
    source_channels: list[int]
    track_name: str | None = None


class AudioSpan(BaseModel, frozen=True):
    start: int
    count: PositiveInt
    asset_start: int = 0


class MasterSpan(AudioSpan, frozen=True):
    path: Path


def cache_mp3(slug: str, spans: list[MasterSpan], rate: int, bitrate: int) -> Path:
    """Reuse a conversion while its master spans and source files match."""
    files: dict[str, tuple[int, int]] = {}
    for path in dict.fromkeys(s.path for s in spans):
        stat = path.stat()
        files[str(path)] = (stat.st_size, stat.st_mtime_ns)
    inputs = json.dumps(
        [rate, [s.model_dump(mode="json") for s in spans], files], sort_keys=True
    )
    digest = sha256(inputs.encode()).hexdigest()
    directory = ROOT / ".mp3-cache" / slug
    audio = directory / f"{bitrate}-{digest}.mp3"
    if not audio.is_file():
        print(f"Encoding {slug}...", file=sys.stderr, flush=True)
        directory.mkdir(parents=True, exist_ok=True)
        with TemporaryDirectory(dir=directory) as work:
            output = Path(work) / audio.name
            encode_mp3(spans, rate, bitrate, output)
            output.replace(audio)
    return audio


def read_session_identity(session: Path) -> tuple[str, str]:
    """Name the first event in UTC and keep its full timestamp for display."""
    with (session / "session-record.jsonl").open(encoding="utf-8") as journal:
        recorded_at = json.loads(next(journal))["started_at"]
    started = datetime.fromisoformat(recorded_at)
    if started.tzinfo is None:
        raise ValueError("The session start must include its UTC offset")
    timestamp = started.astimezone(UTC).replace(tzinfo=None).isoformat("T", "seconds")
    title = Nmr().encode(timestamp, "datetime", scope="").truename
    return title, recorded_at


def read_master(session: Path) -> tuple[int, list[MasterSpan]]:
    """Read the recorded native frame positions and select one master stream."""
    starts: dict[tuple[str, str], AudioRecord] = {}
    finishes: dict[tuple[str, str], dict[str, object]] = {}
    with (session / "session-record.jsonl").open(encoding="utf-8") as journal:
        for line in journal:
            event = json.loads(line)
            if "clock_id" not in event:
                continue
            if event["type"] not in {"file_started", "file_finished", "file_discarded"}:
                continue
            identity = event["stream_id"], event["path"]
            if event["type"] == "file_started":
                starts[identity] = AudioRecord.model_validate(event)
            elif event["type"] == "file_finished":
                finishes[identity] = event
            else:
                starts.pop(identity, None)
                finishes.pop(identity, None)
    if not starts:
        raise ValueError("The session journal contains no audio recordings")

    named = {
        r.stream_id
        for r in starts.values()
        if (r.track_name or "").casefold().startswith(("master", "main"))
    }
    if not named:
        # Match baccy's main-channel rule for mixers without named tracks.
        maximum = max(max(r.source_channels) for r in starts.values())
        named = {
            r.stream_id
            for r in starts.values()
            if r.source_channels == [maximum - 1, maximum]
        }
    if len(named) != 1:
        raise ValueError(
            "The session must identify one unambiguous master audio stream"
        )

    selected = [(k, r) for k, r in starts.items() if r.stream_id in named]
    clocks = {(r.clock_id, r.sample_rate) for _, r in selected}
    if len(clocks) != 1:
        raise ValueError("Master recordings must share one sample clock and rate")
    _, rate = clocks.pop()
    spans: list[MasterSpan] = []
    for identity, start in selected:
        if (finish := finishes.get(identity)) is None:
            raise ValueError(f"Unfinished master recording: {start.path}")
        path = (session / start.path).resolve()
        if not path.is_relative_to(session) or not path.is_file():
            raise ValueError(f"Missing or invalid master recording: {start.path}")
        count = finish["quantity_count"]
        if not isinstance(count, int):
            raise ValueError(f"Missing master sample count: {start.path}")
        if count == 0:
            continue
        parts = finish.get("audio_spans") or [
            {"start": start.frame_count, "count": count}
        ]
        if not isinstance(parts, list):
            raise ValueError(f"Invalid master audio spans: {start.path}")
        spans.extend(MasterSpan.model_validate({"path": path, **p}) for p in parts)
    if not spans:
        raise ValueError("The master recordings contain no audio")
    return rate, sorted(spans, key=lambda s: s.start)


def encode_mp3(spans: list[MasterSpan], rate: int, bitrate: int, output: Path) -> None:
    """Stream stereo PCM and its silent gaps into a single constant-bitrate encoder."""
    quantity = get_application_registry().Quantity(bitrate, "kilobit/second")
    bits_per_second = int(quantity.to("bit/second").magnitude)
    command = [
        "ffmpeg",
        "-v",
        "error",
        "-f",
        "s16le",
        "-ar",
        str(rate),
        "-ac",
        "2",
        "-i",
        "pipe:0",
        "-ar",
        str(MP3_SAMPLE_RATE),
        "-c:a",
        "libmp3lame",
        "-b:a",
        str(bits_per_second),
        str(output),
    ]
    cursor = spans[0].start
    total_frames = max(s.start + s.count for s in spans) - cursor
    silence = bytes(BLOCK_BYTES)
    with (
        tqdm(
            total=total_frames, desc="Encoding MP3", unit="frame", unit_scale=True
        ) as progress,
        subprocess.Popen(command, stdin=subprocess.PIPE) as encoder,
    ):
        assert encoder.stdin is not None
        with encoder.stdin as stream:
            for span in spans:
                gap = max(0, span.start - cursor) * PCM_FRAME_BYTES
                while gap:
                    chunk = min(gap, BLOCK_BYTES)
                    stream.write(silence[:chunk])
                    progress.update(chunk // PCM_FRAME_BYTES)
                    gap -= chunk
                skip = max(0, cursor - span.start)
                if skip >= span.count:
                    continue
                first = span.asset_start + skip
                end = span.asset_start + span.count
                decode = [
                    "ffmpeg",
                    "-v",
                    "error",
                    "-i",
                    str(span.path),
                    "-map",
                    "0:a:0",
                    "-af",
                    f"atrim=start_sample={first}:end_sample={end}",
                    "-ac",
                    "2",
                    "-f",
                    "s16le",
                    "pipe:1",
                ]
                with subprocess.Popen(decode, stdout=subprocess.PIPE) as decoder:
                    assert decoder.stdout is not None
                    remaining = (end - first) * PCM_FRAME_BYTES
                    try:
                        while block := decoder.stdout.read(BLOCK_BYTES):
                            stream.write(block)
                            remaining -= len(block)
                            progress.update(len(block) // PCM_FRAME_BYTES)
                    finally:
                        decoder.stdout.close()
                    if decoder.wait() or remaining:
                        raise ValueError(
                            f"Could not read the recorded sample span: {span.path}"
                        )
                cursor = span.start + span.count
        if encoder.wait():
            raise subprocess.CalledProcessError(encoder.returncode, command)


def render_waveform(audio: Path, duration: float, output: Path) -> None:
    """Measure peak amplitude in equal time bins and render a compact SVG."""
    samples = max(1, ceil(duration * MP3_SAMPLE_RATE / WAVEFORM_COLUMNS))
    peak_key = "lavfi.astats.Overall.Peak_level"
    filters = (
        f"asetnsamples=n={samples}:p=0,"
        "astats=metadata=1:reset=1:measure_perchannel=none:measure_overall=Peak_level,"
        f"ametadata=mode=print:key={peak_key}:file=-"
    )
    stats = subprocess.run(
        ["ffmpeg", "-v", "error", "-i", str(audio), "-af", filters, "-f", "null", "-"],
        check=True,
        capture_output=True,
        text=True,
    )
    peaks = [
        10 ** (float(line.split("=", 1)[1]) / 20)
        for line in stats.stdout.splitlines()
        if line.startswith(peak_key + "=")
    ]
    if not peaks:
        raise ValueError(f"No waveform peaks were found in {audio}")
    maximum = max(peaks) or 1
    bars = [
        f"M{i + 0.5} {50 - height:.1f}v{2 * height:.1f}"
        for i, p in enumerate(peaks)
        if (height := round(46 * p / maximum, 1)) > 0
    ]
    path = " ".join(bars)
    output.write_text(
        '<svg xmlns="http://www.w3.org/2000/svg" '
        f'viewBox="0 0 {len(peaks)} 100" preserveAspectRatio="none">'
        f'<path d="M0 50H{len(peaks)}" stroke="#d3d9d7" '
        'vector-effect="non-scaling-stroke"/>'
        f'<path d="{path}" stroke="#47635d" stroke-width="1"/></svg>\n',
        encoding="utf-8",
    )


def upload_audio(audio: Path, key: str) -> None:
    """Publish the MP3 and check that unsigned ranged playback can reach it."""
    client = boto3.client(
        "s3",
        endpoint_url=f"https://{ENDPOINT}",
        region_name=REGION,
        config=Config(signature_version="s3v4", s3={"addressing_style": "virtual"}),
    )
    lock = Lock()
    with tqdm(
        total=audio.stat().st_size, desc="Uploading MP3", unit="B", unit_scale=True
    ) as progress:

        def report_bytes(transferred: int) -> None:
            with lock:
                progress.update(transferred)

        client.upload_file(
            str(audio),
            BUCKET,
            key,
            ExtraArgs={"ContentType": "audio/mpeg", "ACL": "public-read"},
            Callback=report_bytes,
        )
    verify_public_audio(key)


def verify_public_audio(key: str) -> None:
    """Verify that the existing MP3 supports direct, unsigned seeking."""
    public = boto3.client(
        "s3",
        endpoint_url=f"https://{ENDPOINT}",
        region_name=REGION,
        config=Config(signature_version=UNSIGNED, s3={"addressing_style": "virtual"}),
    )
    response = public.get_object(Bucket=BUCKET, Key=key, Range="bytes=0-0")
    response["Body"].close()
    if response["ResponseMetadata"]["HTTPStatusCode"] != 206:
        raise ValueError("The uploaded MP3 did not accept a public byte-range request")


if __name__ == "__main__":
    try:
        tyro.cli(PublishMp3).run()
    except (OSError, ValueError, subprocess.CalledProcessError) as error:
        sys.exit(str(error))
