import json
import subprocess
import wave
from pathlib import Path
from shutil import which
from struct import unpack

import pytest

from scripts.mp3 import encode_mp3, read_master, read_session_identity, render_waveform


@pytest.mark.skipif(which("ffmpeg") is None, reason="FFmpeg is required to encode MP3")
def test_published_audio_uses_master_and_preserves_a_gap(tmp_path: Path) -> None:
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
    assert read_session_identity(tmp_path) == (
        "size probe arch",
        "2026-11-28T16:45:03.454Z",
    )
    sample_rate, spans = read_master(tmp_path)
    output = tmp_path / "show.mp3"
    encode_mp3(spans, sample_rate, 160, output)

    waveform = tmp_path / "waveform.svg"
    render_waveform(output, 3.0, waveform)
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
