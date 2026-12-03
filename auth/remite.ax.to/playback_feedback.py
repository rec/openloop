#!/usr/bin/env python3
"""Store only the action and position from an anonymous player request."""

import json
import os
import re
import sys
from pathlib import Path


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
    if (
        not isinstance(event, dict)
        or event.keys() != {"action", "position_seconds"}
        or event["action"] not in ("like", "dislike", "skip")
        or type(event["position_seconds"]) is not int
        or not 0 <= event["position_seconds"] <= 2**31 - 1
    ):
        reply("400 Bad Request", "Invalid feedback")
        return
    line = (json.dumps(event, separators=(",", ":")) + "\n").encode()
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_APPEND, 0o600)
    with os.fdopen(fd, "wb", buffering=0) as stream:
        stream.write(line)
    reply("200 OK", "Recorded")


def main() -> None:
    """Record feedback for the public project's exact CGI URL."""
    match = re.fullmatch(
        r"/loop/([a-z0-9]+(?:-[a-z0-9]+)*)/feedback\.cgi",
        os.environ.get("REQUEST_URI", ""),
    )
    if match is None:
        reply("404 Not Found", "Not found")
        return
    path = Path("/home/ax/playback-feedback") / (match[1] + ".jsonl")
    # suEXEC preserves REDIRECT_STATUS and removes custom environment names.
    logging_excluded = os.environ.get("REDIRECT_STATUS") == "AX_FEEDBACK_NO_ACCESS_LOG"
    record_feedback(path, "https://ax.to", logging_excluded)


if __name__ == "__main__":
    main()
