"""FakeRelay: the stand-in for the Supabase relay, shared with the tests of anything that talks to it."""

from __future__ import annotations

import json
import time
import urllib.error
import urllib.request
from datetime import datetime

from pulse_reporter.testing import FakeRelay


def _post(url, payload, *, headers=None):
    body = json.dumps(payload).encode("utf-8")
    req = urllib.request.Request(url + "/rest/v1/events", data=body, method="POST")
    req.add_header("Content-Type", "application/json")
    for k, v in (headers or {}).items():
        req.add_header(k, v)
    with urllib.request.urlopen(req, timeout=5) as resp:
        return resp.status, resp.read()


def _get(url, query, *, headers=None):
    req = urllib.request.Request(url + "/rest/v1/events?" + query, method="GET")
    for k, v in (headers or {}).items():
        req.add_header(k, v)
    with urllib.request.urlopen(req, timeout=5) as resp:
        return resp.status, json.loads(resp.read().decode("utf-8"))


ROW = {
    "program": "my-bot",
    "kind": "heartbeat",
    "written_at": "2026-09-06T20:20:00-06:00",
    "body": {"schema": 2, "ok": True},
}
AUTH = {"apikey": "anon-key", "Authorization": "Bearer anon-key", "Prefer": "return=minimal"}


def test_post_without_apikey_is_401(relay):
    try:
        _post(relay.url, ROW)
    except urllib.error.HTTPError as e:
        assert e.code == 401
    else:
        raise AssertionError("expected 401")
    assert relay.rows == []
    assert len(relay.requests) == 1


def test_post_with_return_minimal_is_201_and_records_row(relay):
    status, raw = _post(relay.url, ROW, headers=AUTH)
    assert status == 201
    assert raw == b""
    assert len(relay.rows) == 1
    row = relay.rows[0]
    assert row["id"] == 1
    assert row["program"] == "my-bot"
    assert row["kind"] == "heartbeat"
    assert row["written_at"] == "2026-09-06T20:20:00-06:00"
    assert row["body"] == {"schema": 2, "ok": True}
    datetime.fromisoformat(row["received_at"])  # parseable, with offset
    assert row["received_at"][-6] in "+-"
    req = relay.requests[0]
    assert req["method"] == "POST"
    assert req["path"] == "/rest/v1/events"
    assert req["headers"]["apikey"] == "anon-key"
    assert req["json"] == ROW


def test_post_rejects_bad_kind_and_bad_json(relay):
    try:
        _post(relay.url, {**ROW, "kind": "nope"}, headers=AUTH)
    except urllib.error.HTTPError as e:
        assert e.code == 400
    else:
        raise AssertionError("expected 400")
    req = urllib.request.Request(relay.url + "/rest/v1/events", data=b"{not json", method="POST")
    for k, v in AUTH.items():
        req.add_header(k, v)
    try:
        urllib.request.urlopen(req, timeout=5)
    except urllib.error.HTTPError as e:
        assert e.code == 400
    else:
        raise AssertionError("expected 400")
    assert relay.rows == []


def test_ids_increase_from_one(relay):
    relay.add("a", "event", {"event": "x"})
    _post(relay.url, ROW, headers=AUTH)
    relay.add("b", "report", {"date": "2026-09-06"})
    assert [r["id"] for r in relay.rows] == [1, 2, 3]


def test_get_honours_cursor_order_and_limit(relay):
    relay.add("p", "heartbeat", {"n": 1}, received_at="2026-09-06T10:00:00+00:00")
    relay.add("p", "heartbeat", {"n": 2}, received_at="2026-09-06T11:00:00+00:00")
    relay.add("p", "heartbeat", {"n": 3}, received_at="2026-09-06T12:00:00+00:00")
    relay.add("p", "heartbeat", {"n": 4}, received_at="2026-09-06T13:00:00+00:00")
    status, rows = _get(
        relay.url,
        "select=id,program,kind,written_at,body,received_at"
        "&received_at=gt.2026-09-06T10:30:00%2B00:00&order=id.asc&limit=2",
        headers={"apikey": "svc", "Authorization": "Bearer svc"},
    )
    assert status == 200
    assert [r["body"]["n"] for r in rows] == [2, 3]
    assert set(rows[0]) == {"id", "program", "kind", "written_at", "body", "received_at"}
    status, rows = _get(relay.url, "order=id.asc&limit=1000", headers={"apikey": "svc"})
    assert [r["id"] for r in rows] == [1, 2, 3, 4]


def test_get_without_apikey_is_401(relay):
    try:
        _get(relay.url, "order=id.asc")
    except urllib.error.HTTPError as e:
        assert e.code == 401
    else:
        raise AssertionError("expected 401")


def test_fail_next_returns_status_then_recovers(relay):
    relay.fail_next(2, status=500)
    for _ in range(2):
        try:
            _post(relay.url, ROW, headers=AUTH)
        except urllib.error.HTTPError as e:
            assert e.code == 500
        else:
            raise AssertionError("expected 500")
    status, _ = _post(relay.url, ROW, headers=AUTH)
    assert status == 201
    assert len(relay.rows) == 1
    assert len(relay.requests) == 3


def test_delay_s_slows_the_response(relay):
    relay.delay_s = 0.4
    t0 = time.monotonic()
    status, _ = _post(relay.url, ROW, headers=AUTH)
    assert status == 201
    assert time.monotonic() - t0 >= 0.35


def test_context_manager_stops_server():
    with FakeRelay() as fake:
        url = fake.url
        _post(url, ROW, headers=AUTH)
    try:
        _post(url, ROW, headers=AUTH)
    except (urllib.error.URLError, ConnectionError, OSError):
        pass
    else:
        raise AssertionError("server should be down after exit")
