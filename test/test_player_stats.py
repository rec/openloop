import gzip
import json
from pathlib import Path

from scripts.player_report import page_loads, playback_events


def test_player_stats_count_html_requests_in_current_and_rotated_logs(
    tmp_path: Path,
) -> None:
    log = tmp_path / "access_log"
    prefix = '192.0.2.1 - - [05/Dec/2026:12:00:00 +0100] "'
    log.write_text(
        "".join(
            prefix + request + "\n"
            for request in (
                'GET /loop/test-show/?t=1:23:45 HTTP/2.0" 200 15',
                'GET /loop/test-show/feedback.cgi HTTP/2.0" 200 15',
                'GET /loop/test-show/ HTTP/2.0" 404 15',
                'GET /loop/other-show/ HTTP/2.0" 200 15',
                'GET /loop/test-show?t=1:23:45 HTTP/2.0" 301 15',
            )
        )
    )
    with gzip.open(tmp_path / "access_log.1.gz", "wt") as rotated:
        rotated.write(
            prefix.replace("05/Dec", "04/Dec")
            + 'GET /loop/test-show/index.html HTTP/1.1" 304 0\n'
        )
    assert {d.isoformat()[:10]: c for d, c in page_loads(log, "test-show").items()} == {
        "2026-12-04": 1,
        "2026-12-05": 1,
    }


def test_player_stats_use_recorded_durations_instead_of_position_differences(
    tmp_path: Path,
) -> None:
    log = tmp_path / "test-show.jsonl"
    assert playback_events(log) == (0, [], 0)
    events = [
        {"action": "play", "position_seconds": 2000},
        {"action": "like", "position_seconds": 2002},
        {"action": "stop", "position_seconds": 7800, "played_seconds": 12.5},
        {
            "action": "play",
            "position_seconds": 8000,
            "timestamp": "2026-12-06T14:00:00.000+00:00",
        },
        {"action": "checkpoint", "played_seconds": 10},
        {
            "action": "stop",
            "position_seconds": 8003,
            "played_seconds": 13,
            "played_delta_seconds": 3,
            "completed_pass": True,
            "receipt": "d6aa1289-2f4d-40c3-804b-97704c56186a",
            "timestamp": "2026-12-06T14:00:03.000+00:00",
        },
        {"action": "checkpoint", "played_seconds": 4},
    ]
    log.write_text("".join(json.dumps(e) + "\n" for e in events) + '{"action":')
    assert playback_events(log) == (2, [12.5, 13], 29.5)
