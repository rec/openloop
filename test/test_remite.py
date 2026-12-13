import json
import os
import sys
from contextlib import redirect_stdout
from datetime import datetime, timedelta
from importlib.util import module_from_spec, spec_from_file_location
from io import BytesIO, StringIO, TextIOWrapper
from pathlib import Path
from types import ModuleType
from typing import Protocol, cast
from unittest.mock import Mock, patch

import pytest


class Remite(Protocol):
    boto3: ModuleType

    def presigned_url(self, config: ModuleType, key: str) -> str: ...

    def main(self) -> None: ...


def load_remite() -> Remite:
    path = Path("auth/remite.ax.to/remite.py")
    spec = spec_from_file_location("remite", path)
    assert spec is not None
    assert spec.loader is not None
    module = module_from_spec(spec)
    with patch.object(sys, "path", [str(path.parent), *sys.path]):
        spec.loader.exec_module(module)
    return cast(Remite, module)


def test_presigned_url_uses_hetzner_s3v4_endpoint() -> None:
    remite = load_remite()
    config = ModuleType("config")
    config.__dict__.update(
        {
            "S3_ENDPOINT": "fsn1.your-objectstorage.com",
            "S3_REGION": "fsn1",
            "S3_BUCKET": "tapes",
            "ACCESS_KEY_ID": "access-key",
            "SECRET_ACCESS_KEY": "secret-key",
        }
    )
    client = Mock()
    client.generate_presigned_url.return_value = "https://download.example/tape.mp4"

    with patch.object(remite.boto3, "client", return_value=client) as create_client:
        url = remite.presigned_url(config, "totm/tape.mp4")

    assert url == "https://download.example/tape.mp4"
    create_client.assert_called_once_with(
        "s3",
        endpoint_url="https://fsn1.your-objectstorage.com",
        region_name="fsn1",
        aws_access_key_id="access-key",
        aws_secret_access_key="secret-key",
        config=create_client.call_args.kwargs["config"],
    )
    client.generate_presigned_url.assert_called_once_with(
        "get_object",
        Params={"Bucket": "tapes", "Key": "totm/tape.mp4"},
        ExpiresIn=300,
    )


def test_directory_index_lists_only_the_authenticated_group() -> None:
    remite = load_remite()
    config = ModuleType("config")
    config.__dict__.update(
        {
            "S3_ENDPOINT": "nbg1.your-objectstorage.com",
            "S3_REGION": "nbg1",
            "S3_BUCKET": "axto-private",
            "ACCESS_KEY_ID": "access-key",
            "SECRET_ACCESS_KEY": "secret-key",
            "PREFIXES": {"totm": "totm/", "oderg-in-duo": "oderg-in-duo/"},
        }
    )
    client = Mock()
    client.get_paginator.return_value.paginate.return_value = [
        {
            "CommonPrefixes": [{"Prefix": "totm/live/"}],
            "Contents": [
                {"Key": "totm/"},
                {"Key": "totm/notes & plans.pdf"},
            ],
        }
    ]
    output = StringIO()

    with (
        patch.object(remite, "load_config", return_value=config),
        patch.object(remite.boto3, "client", return_value=client),
        patch.dict(os.environ, {"REMOTE_USER": "totm", "REQUEST_URI": "/"}),
        redirect_stdout(output),
    ):
        remite.main()

    page = output.getvalue()
    assert "Status: 200 OK" in page
    assert "Content-Type: text/html; charset=utf-8" in page
    assert '<a href="/totm/live/">live/</a>' in page
    assert '<a href="/totm/notes%20%26%20plans.pdf">notes &amp; plans.pdf</a>' in page
    assert "oderg-in-duo" not in page
    client.get_paginator.return_value.paginate.assert_called_once_with(
        Bucket="axto-private", Prefix="totm/", Delimiter="/"
    )


def test_other_group_directory_is_forbidden() -> None:
    remite = load_remite()
    config = ModuleType("config")
    config.__dict__["PREFIXES"] = {"totm": "totm/", "oderg-in-duo": "oderg-in-duo/"}
    output = StringIO()

    with (
        patch.object(remite, "load_config", return_value=config),
        patch.object(remite.boto3, "client") as create_client,
        patch.dict(
            os.environ,
            {"REMOTE_USER": "totm", "REQUEST_URI": "/oderg-in-duo/"},
        ),
        redirect_stdout(output),
    ):
        remite.main()

    assert "Status: 403 Forbidden" in output.getvalue()
    create_client.assert_not_called()


def test_nested_directory_links_back_to_parent() -> None:
    remite = load_remite()
    config = ModuleType("config")
    config.__dict__.update(
        {
            "S3_ENDPOINT": "nbg1.your-objectstorage.com",
            "S3_REGION": "nbg1",
            "S3_BUCKET": "axto-private",
            "ACCESS_KEY_ID": "access-key",
            "SECRET_ACCESS_KEY": "secret-key",
            "PREFIXES": {"totm": "totm/"},
        }
    )
    client = Mock()
    client.get_paginator.return_value.paginate.return_value = [
        {"Contents": [{"Key": "totm/live/show.mp4"}]}
    ]
    output = StringIO()

    with (
        patch.object(remite, "load_config", return_value=config),
        patch.object(remite.boto3, "client", return_value=client),
        patch.dict(os.environ, {"REMOTE_USER": "totm", "REQUEST_URI": "/totm/live/"}),
        redirect_stdout(output),
    ):
        remite.main()

    page = output.getvalue()
    assert '<a href="/totm/">Parent directory</a>' in page
    assert '<a href="/totm/live/show.mp4">show.mp4</a>' in page
    client.get_paginator.return_value.paginate.assert_called_once_with(
        Bucket="axto-private", Prefix="totm/live/", Delimiter="/"
    )


@pytest.mark.parametrize("query", ["play", "play=&t=1:23:45"])
def test_mp3_player_uses_a_session_length_direct_hetzner_url(query: str) -> None:
    remite = load_remite()
    config = ModuleType("config")
    config.__dict__.update({"PREFIXES": {"totm": "totm/"}, "S3_BUCKET": "tapes"})
    client = Mock()
    client.generate_presigned_url.return_value = "https://s3.example/show.mp3?a=1&b=2"
    output = StringIO()
    with (
        patch.object(remite, "load_config", return_value=config),
        patch.object(remite, "s3_client", return_value=client),
        patch.dict(
            os.environ,
            {
                "REMOTE_USER": "totm",
                "REQUEST_URI": f"/totm/show.mp3?{query}",
                "QUERY_STRING": query,
            },
        ),
        redirect_stdout(output),
    ):
        remite.main()

    page = output.getvalue()
    assert "Status: 200 OK" in page
    assert 'src="https://s3.example/show.mp3?a=1&amp;b=2"' in page
    assert all(f'id="{a}"' in page for a in ("like", "dislike", "skip"))
    client.generate_presigned_url.assert_called_once_with(
        "get_object",
        Params={"Bucket": "tapes", "Key": "totm/show.mp3"},
        ExpiresIn=43200,
    )


@pytest.mark.parametrize(
    ("logging_excluded", "body", "status"),
    [
        ("1", b'{"action":"like","position_seconds":123}', "200 OK"),
        ("1", b'{"action":"dislike","position_seconds":123}', "200 OK"),
        ("1", b'{"action":"skip","position_seconds":123}', "200 OK"),
        ("1", b'{"action":"play","position_seconds":123}', "200 OK"),
        ("1", b'{"action":"checkpoint","played_seconds":10.25}', "200 OK"),
        (
            "1",
            b'{"action":"checkpoint","played_seconds":10,"position_seconds":123}',
            "400 Bad Request",
        ),
        (
            "1",
            b'{"action":"stop","position_seconds":123,"played_seconds":10,"played_delta_seconds":11}',
            "400 Bad Request",
        ),
        (
            "1",
            b'{"action":"like","position_seconds":123,"receipt":"not-a-stop"}',
            "400 Bad Request",
        ),
        (
            "1",
            b'{"action":"play","position_seconds":123,"timestamp":"supplied"}',
            "400 Bad Request",
        ),
        (
            "1",
            b'{"action":"stop","position_seconds":145,"played_seconds":22.5}',
            "200 OK",
        ),
        (
            "1",
            b'{"action":"stop","position_seconds":145,"played_seconds":22,"id":"x"}',
            "400 Bad Request",
        ),
        (
            "1",
            b'{"action":"skip","position_seconds":123,"user":"totm"}',
            "400 Bad Request",
        ),
        ("0", b'{"action":"skip","position_seconds":123}', "503 Service Unavailable"),
    ],
)
def test_feedback_stores_only_anonymous_events_when_access_logging_is_excluded(
    tmp_path: Path, logging_excluded: str, body: bytes, status: str
) -> None:
    remite = load_remite()
    config = ModuleType("config")
    config.__dict__["PREFIXES"] = {"totm": "totm/"}
    feedback = tmp_path / "feedback.jsonl"
    output = StringIO()
    with (
        patch.object(remite, "load_config", return_value=config),
        patch.object(remite, "FEEDBACK_PATH", feedback),
        patch.dict(
            os.environ,
            {
                "REMOTE_USER": "totm",
                "REQUEST_URI": "/feedback",
                "REQUEST_METHOD": "POST",
                "CONTENT_LENGTH": str(len(body)),
                "HTTP_ORIGIN": "https://remite.ax.to",
                "REMOTE_ADDR": "203.0.113.10",
                "REMITE_FEEDBACK_NO_ACCESS_LOG": logging_excluded,
            },
        ),
        patch("sys.stdin", TextIOWrapper(BytesIO(body))),
        redirect_stdout(output),
    ):
        remite.main()

    assert f"Status: {status}" in output.getvalue()
    if status == "200 OK":
        event = json.loads(feedback.read_text())
        timestamp = datetime.fromisoformat(event.pop("timestamp"))
        assert timestamp.utcoffset() == timedelta(0)
        assert event == json.loads(body)
        if os.name == "posix":
            assert feedback.stat().st_mode & 0o777 == 0o600
    else:
        assert not feedback.exists()


@pytest.mark.skipif(os.name != "posix", reason="The CGI host uses POSIX file locks")
@pytest.mark.parametrize("action", ["stop", "checkpoint"])
def test_retried_playback_event_is_saved_only_once(tmp_path: Path, action: str) -> None:
    load_remite()
    feedback = sys.modules["playback_feedback"]
    path = tmp_path / "test-show.jsonl"
    event: dict[str, str | float] = {
        "action": action,
        "played_seconds": 22.5,
        "receipt": "d6aa1289-2f4d-40c3-804b-97704c56186a",
    }
    if action == "stop":
        event.update(
            position_seconds=145, played_delta_seconds=2.5, completed_pass=True
        )

    def submit(payload: dict[str, str | float]) -> str:
        body = json.dumps(payload).encode()
        output = StringIO()
        with (
            patch.object(feedback, "PUBLIC_FEEDBACK_DIRECTORY", tmp_path),
            patch.dict(
                os.environ,
                {
                    "REQUEST_URI": "/loop/test-show/feedback.cgi",
                    "REQUEST_METHOD": "POST",
                    "CONTENT_LENGTH": str(len(body)),
                    "HTTP_ORIGIN": "https://ax.to",
                    "REDIRECT_STATUS": "AX_FEEDBACK_NO_ACCESS_LOG",
                },
                clear=True,
            ),
            patch("sys.stdin", TextIOWrapper(BytesIO(body))),
            redirect_stdout(output),
        ):
            feedback.main()
        return output.getvalue()

    assert "Status: 200 OK" in submit(event)
    first_write = path.read_bytes()
    assert "Status: 200 OK" in submit(event)
    assert path.read_bytes() == first_write
    other = {**event, "receipt": "1d71e54b-ca71-4f4f-8938-c3bbac1a9607"}
    assert "Status: 200 OK" in submit(other)
    rows = [json.loads(line) for line in path.read_text().splitlines()]
    assert [r["receipt"] for r in rows] == [event["receipt"], other["receipt"]]
    for row in rows:
        assert row["action"] == action
        if action == "stop":
            assert row["completed_pass"] is True
            assert row["played_delta_seconds"] == 2.5


@pytest.mark.parametrize("has_votes", [False, True])
def test_public_feedback_returns_only_the_requested_shows_thumb_votes(
    tmp_path: Path, has_votes: bool
) -> None:
    load_remite()
    feedback = sys.modules["playback_feedback"]
    like = {"action": "like", "position_seconds": 108}
    dislike = {
        "action": "dislike",
        "position_seconds": 503,
        "timestamp": "2026-12-06T14:00:00.123+00:00",
    }
    (tmp_path / "other-show.jsonl").write_text(json.dumps(like) + "\n")
    if has_votes:
        rows = [
            like,
            {"action": "skip", "position_seconds": 230},
            {"action": "play", "position_seconds": 500},
            {"action": "stop", "position_seconds": 503, "played_seconds": 3},
            dislike,
        ]
        (tmp_path / "test-show.jsonl").write_text(
            "\n".join(json.dumps(r) for r in rows) + '\n{"action":'
        )
    output = StringIO()
    with (
        patch.object(feedback, "PUBLIC_FEEDBACK_DIRECTORY", tmp_path),
        patch.dict(
            os.environ,
            {"REQUEST_URI": "/loop/test-show/feedback.cgi", "REQUEST_METHOD": "GET"},
            clear=True,
        ),
        redirect_stdout(output),
    ):
        feedback.main()

    headers, body = output.getvalue().split("\n\n", 1)
    assert "Status: 200 OK" in headers
    assert "Content-Type: application/json" in headers
    assert json.loads(body) == ([like, dislike] if has_votes else [])
