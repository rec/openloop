import json
import subprocess
import wave
from pathlib import Path
from shutil import which
from struct import unpack

import pytest
import tyro

from scripts import mp3


@pytest.mark.skipif(which("ffmpeg") is None, reason="FFmpeg is required to encode MP3")
def test_build_only_caches_master_audio_and_preserves_a_gap(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    rate = 48000
    records: list[dict[str, object]] = [
        {"type": "header", "started_at": "2026-11-28T16:45:03.454Z"}
    ]
    for path, stream, channels, start, level in (
        ("other.wav", "other", [1, 2], 0, 0),
        ("first.wav", "master", [17, 18], 1000, 12000),
        ("second.wav", "master", [17, 18], 97000, -12000),
    ):
        with wave.open(str(tmp_path / path), "wb") as audio:
            audio.setparams((2, 2, rate, 0, "NONE", "not compressed"))
            audio.writeframes(level.to_bytes(2, "little", signed=True) * (rate * 2))
        shared = {"path": path, "stream_id": stream, "clock_id": "clock"}
        records.extend(
            [
                {
                    **shared,
                    "type": "file_started",
                    "sample_rate": rate,
                    "frame_count": start,
                    "source_channels": channels,
                },
                {**shared, "type": "file_finished", "quantity_count": rate},
            ]
        )
    (tmp_path / "session-record.jsonl").write_text(
        "".join(json.dumps(r) + "\n" for r in records)
    )
    assert mp3.read_session_identity(tmp_path) == (
        "size probe arch",
        "2026-11-28T16:45:03.454Z",
    )
    monkeypatch.setattr(mp3, "ROOT", tmp_path)
    monkeypatch.setattr(mp3, "PLAYER", tmp_path)
    publish = tyro.cli(mp3.PublishMp3, args=[str(tmp_path), "--no-upload"])
    publish.run()
    first = capsys.readouterr()
    output = Path(first.out.strip())
    assert output.parent == tmp_path / ".mp3-cache" / "size-probe-arch"
    assert output.suffix == ".mp3"
    assert "Encoding" in first.err

    publish.run()
    cached = capsys.readouterr()
    assert cached.out == first.out
    assert cached.err == ""

    mp3.PublishMp3(session_directory=tmp_path, bitrate=128, no_upload=True).run()
    alternate = Path(capsys.readouterr().out.strip())
    assert set(output.parent.glob("*.mp3")) == {output, alternate}
    assert alternate != output

    waveform = tmp_path / "waveform.svg"
    mp3.render_waveform(output, 3.0, waveform)
    svg = waveform.read_text()
    assert 'viewBox="0 0 1000 100"' in svg
    assert "M166.5 " in svg and "M833.5 " in svg
    assert "M500.5 " not in svg

    decoded = tmp_path / "decoded.wav"
    subprocess.run(
        ["ffmpeg", "-v", "error", "-i", str(output), str(decoded)], check=True
    )
    with wave.open(str(decoded)) as audio:
        assert audio.getframerate() == rate
        assert audio.getnchannels() == 2
        assert audio.getnframes() == 3 * rate
        for frame, expected in (
            (rate // 2, 12000),
            (3 * rate // 2, 0),
            (5 * rate // 2, -12000),
        ):
            audio.setpos(frame)
            samples = unpack("<2048h", audio.readframes(1024))
            assert sum(samples) / len(samples) == pytest.approx(expected, abs=1800)
