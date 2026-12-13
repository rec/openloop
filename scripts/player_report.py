"""Aggregate the server logs in place using only the Python standard library."""

import gzip
import json
import re
from collections import Counter
from datetime import datetime
from pathlib import Path
from statistics import median

ACCESS_LOG = Path("/var/log/virtualmin/ax.to_access_log")
FEEDBACK_DIRECTORY = Path("/home/ax/playback-feedback")


def report(slug: str) -> None:
    """Print aggregate counts without returning individual access log entries."""
    days = page_loads(ACCESS_LOG, slug)
    starts, durations, total = playback_events(FEEDBACK_DIRECTORY / (slug + ".jsonl"))
    print(f"https://ax.to/loop/{slug}/")
    print(f"Page loads: {sum(days.values())}")
    for day, count in sorted(days.items()):
        print(f"  {day:%Y-%m-%d}: {count}")
    print(f"Play starts: {starts}")
    print(f"Recorded stops: {len(durations)}")
    print(f"Total recorded listening: {format_duration(total)}")
    if durations:
        print(f"Median per stop: {format_duration(median(durations))}")
        print(f"Average per stop: {format_duration(sum(durations) / len(durations))}")
        print(f"Longest: {format_duration(max(durations))}")
        print(f"Stops after at least a minute: {sum(d >= 60 for d in durations)}")
    print("Counts are events, not unique listeners.")


def page_loads(access_log: Path, slug: str) -> Counter[datetime]:
    """Count successful GETs of the player HTML across retained Apache logs."""
    player = re.compile(
        rf'\[([^:\]]+):[^\]]+\] "GET /loop/{re.escape(slug)}/'
        r'(?:index\.html)?(?:\?[^ ]*)? HTTP/[^"]+" (?:200|304) '
    )
    dates: Counter[str] = Counter()
    logs = [access_log, *access_log.parent.glob(access_log.name + ".[0-9]*")]
    for log in logs:
        stream = (
            gzip.open(log, "rt", errors="replace")
            if log.suffix == ".gz"
            else (log.open(errors="replace"))
        )
        with stream:
            for line in stream:
                if match := player.search(line):
                    dates[match[1]] += 1
    return Counter({datetime.strptime(d, "%d/%b/%Y"): c for d, c in dates.items()})


def playback_events(path: Path) -> tuple[int, list[float], float]:
    """Count starts, collect stop durations, and sum newly reported time."""
    starts = 0
    durations: list[float] = []
    total = 0.0
    try:
        stream = path.open()
    except FileNotFoundError:
        return starts, durations, total
    with stream:
        for line in stream:
            # A request may be appending the last line while we read.
            if not line.endswith("\n"):
                break
            event = json.loads(line)
            if event["action"] == "play":
                starts += 1
            elif event["action"] == "stop":
                durations.append(event["played_seconds"])
                total += event.get("played_delta_seconds", event["played_seconds"])
            elif event["action"] == "checkpoint":
                total += event["played_seconds"]
    return starts, durations, total


def format_duration(seconds: float) -> str:
    """Keep subsecond sessions visible and make long durations easy to read."""
    if seconds < 60:
        return f"{seconds:.2f} s"
    minutes, remainder = divmod(round(seconds), 60)
    hours, minutes = divmod(minutes, 60)
    if hours:
        return f"{hours} h {minutes} min {remainder} s"
    return f"{minutes} min {remainder} s"
