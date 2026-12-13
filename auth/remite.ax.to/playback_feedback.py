#!/usr/bin/env python3
"""Store timestamped anonymous playback events."""

import json
import os
import re
import sys
from datetime import datetime, timezone
from pathlib import Path

PUBLIC_FEEDBACK_DIRECTORY = Path("/home/ax/playback-feedback")


def reply(status: str, body: str, content_type: str = "text/plain") -> None:
    """Return a CGI response."""
    print(f"Status: {status}")
    print(f"Content-Type: {content_type}; charset=utf-8")
    print("Cache-Control: no-store")
    print("Referrer-Policy: no-referrer")
    print()
    print(body)


def record_feedback(path: Path, origin: str, logging_excluded: bool) -> None:
    """Accept an anonymous playback event only on a log-excluded route."""
    if os.environ.get("REQUEST_METHOD") != "POST":
        reply("405 Method Not Allowed", "POST required")
        return
    if not logging_excluded:
        reply("503 Service Unavailable", "Feedback logging is disabled")
        return
    if os.environ.get("HTTP_ORIGIN") != origin:
        reply("403 Forbidden", "Forbidden")
        return
    size = os.environ.get("CONTENT_LENGTH", "")
    if len(size) > 3 or not size.isascii() or not size.isdecimal():
        reply("400 Bad Request", "Invalid feedback")
        return
    try:
        event = json.loads(sys.stdin.buffer.read(int(size)))
    except (ValueError, RecursionError):
        reply("400 Bad Request", "Invalid feedback")
        return
    if not valid_event(event):
        reply("400 Bad Request", "Invalid feedback")
        return
    event["timestamp"] = datetime.now(timezone.utc).isoformat(timespec="milliseconds")
    line = (json.dumps(event, separators=(",", ":")) + "\n").encode()
    receipt = event.get("receipt")
    if receipt is None:
        fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_APPEND, 0o600)
        with os.fdopen(fd, "wb", buffering=0) as stream:
            stream.write(line)
    elif not append_event_once(path, receipt, line):
        reply("200 OK", "Already recorded")
        return
    reply("200 OK", "Recorded")


def append_event_once(path: Path, receipt: str, line: bytes) -> bool:
    """Keep the receipt check and append under one lock on the Unix CGI host."""
    from fcntl import LOCK_EX, flock

    fd = os.open(path, os.O_RDWR | os.O_CREAT | os.O_APPEND, 0o600)
    with os.fdopen(fd, "a+b", buffering=0) as stream:
        flock(stream, LOCK_EX)
        needle = f'"receipt":"{receipt}"'.encode()
        stream.seek(0)
        if any(needle in row for row in stream):
            return False
        stream.write(line)
    return True


def valid_event(event: object) -> bool:
    """Allow only the documented anonymous event fields."""
    if not isinstance(event, dict):
        return False
    action = event.get("action")
    if action != "checkpoint":
        position = event.get("position_seconds")
        if type(position) is not int or not 0 <= position <= 2**31 - 1:
            return False
    if action in ("stop", "checkpoint"):
        played = event.get("played_seconds")
        if not (type(played) is int or type(played) is float):
            return False
        if not 0 <= played <= 2**31 - 1:
            return False
        fields = {"action", "played_seconds"}
        if action == "stop":
            fields.add("position_seconds")
            if "played_delta_seconds" in event:
                delta = event["played_delta_seconds"]
                if not (type(delta) is int or type(delta) is float):
                    return False
                if not 0 <= delta <= played:
                    return False
                fields.add("played_delta_seconds")
        if "completed_pass" in event:
            if action != "stop" or event["completed_pass"] is not True:
                return False
            fields.add("completed_pass")
        if "receipt" in event:
            receipt = event["receipt"]
            if not isinstance(receipt, str) or not re.fullmatch(
                r"[0-9a-f]{8}-[0-9a-f]{4}-4[0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}",
                receipt,
            ):
                return False
            fields.add("receipt")
        return event.keys() == fields
    return event.keys() == {"action", "position_seconds"} and event.get("action") in (
        "like",
        "dislike",
        "skip",
        "play",
    )


def read_votes(path: Path) -> list[dict[str, str | int]]:
    """Read the public thumbs votes for one recording."""
    votes: list[dict[str, str | int]] = []
    try:
        stream = path.open()
    except FileNotFoundError:
        return votes
    with stream:
        for line in stream:
            try:
                event = json.loads(line)
            except json.JSONDecodeError:
                continue
            if not isinstance(event, dict):
                continue
            timestamp = event.pop("timestamp", None)
            if valid_event(event) and event["action"] in ("like", "dislike"):
                if isinstance(timestamp, str):
                    event["timestamp"] = timestamp
                votes.append(event)
    return votes


def main() -> None:
    """Read or record feedback at the public project's exact CGI URL."""
    match = re.fullmatch(
        r"/loop/([a-z0-9]+(?:-[a-z0-9]+)*)/feedback\.cgi",
        os.environ.get("REQUEST_URI", ""),
    )
    if match is None:
        reply("404 Not Found", "Not found")
        return
    path = PUBLIC_FEEDBACK_DIRECTORY / (match[1] + ".jsonl")
    if os.environ.get("REQUEST_METHOD") == "GET":
        reply("200 OK", json.dumps(read_votes(path)), "application/json")
        return
    # suEXEC preserves REDIRECT_STATUS and removes custom environment names.
    logging_excluded = os.environ.get("REDIRECT_STATUS") == "AX_FEEDBACK_NO_ACCESS_LOG"
    record_feedback(path, "https://ax.to", logging_excluded)


if __name__ == "__main__":
    main()
