"""Reporter: heartbeat / event / report, and the never-raise rule."""

from __future__ import annotations

import json
import logging
import os
import stat
import sys

import pytest

from pulse_reporter import Reporter

KEY = "anon-key"


def make(relay, tmp_path, log_lines, fixed_clock, **kw):
    kw.setdefault("relay_url", relay.url if relay else None)
    kw.setdefault("relay_key", KEY)
    kw.setdefault("health_dir", str(tmp_path))
    kw.setdefault("log", log_lines.append)
    kw.setdefault("clock", fixed_clock)
    return Reporter("my-bot", **kw)


# --- heartbeat -------------------------------------------------------------


def test_heartbeat_writes_atomically_and_pushes_once(relay, tmp_path, log_lines, fixed_clock):
    r = make(relay, tmp_path, log_lines, fixed_clock)
    assert r.heartbeat({"ok": True, "queue": 3}) is None
    path = tmp_path / "heartbeat.json"
    body = json.loads(path.read_text(encoding="utf-8"))
    assert body["schema"] == 2
    assert body["written_at"] == "2026-09-06T20:20:00+02:00"
    assert body["ok"] is True and body["queue"] == 3
    assert [p.name for p in tmp_path.iterdir()] == ["heartbeat.json"]  # no tmp left
    assert len(relay.rows) == 1
    row = relay.rows[0]
    assert row["kind"] == "heartbeat"
    assert row["program"] == "my-bot"
    assert row["written_at"] == "2026-09-06T20:20:00+02:00"
    assert row["body"] == body
    req = relay.requests[0]
    assert req["method"] == "POST" and req["path"] == "/rest/v1/events"
    assert req["headers"]["apikey"] == KEY
    assert req["headers"]["Authorization"] == "Bearer " + KEY
    assert req["headers"]["Content-Type"] == "application/json"
    assert req["headers"]["Prefer"] == "return=minimal"
    assert log_lines == []
    assert r.last_push_error is None


def test_heartbeat_keeps_caller_schema_and_written_at(relay, tmp_path, log_lines, fixed_clock):
    r = make(relay, tmp_path, log_lines, fixed_clock)
    r.heartbeat({"schema": 3, "written_at": "2026-01-01T00:00:00+00:00"})
    body = json.loads((tmp_path / "heartbeat.json").read_text(encoding="utf-8"))
    assert body["schema"] == 3
    assert body["written_at"] == "2026-01-01T00:00:00+00:00"
    assert relay.rows[0]["written_at"] == "2026-01-01T00:00:00+00:00"


def test_heartbeat_does_not_mutate_caller_dict(relay, tmp_path, log_lines, fixed_clock):
    r = make(relay, tmp_path, log_lines, fixed_clock)
    fields = {"ok": True}
    r.heartbeat(fields)
    assert fields == {"ok": True}


# --- report ----------------------------------------------------------------


def test_report_writes_day_file_and_pushes_with_date(relay, tmp_path, log_lines, fixed_clock):
    r = make(relay, tmp_path, log_lines, fixed_clock)
    assert r.report("2026-09-06", {"sent": 4, "failed": 0}) is None
    path = tmp_path / "reports" / "2026-09-06.json"
    body = json.loads(path.read_text(encoding="utf-8"))
    assert body == {"date": "2026-09-06", "sent": 4, "failed": 0}
    assert len(relay.rows) == 1
    assert relay.rows[0]["kind"] == "report"
    assert relay.rows[0]["body"] == body
    assert relay.rows[0]["written_at"] == "2026-09-06T20:20:00+02:00"
    assert log_lines == []


# --- event -----------------------------------------------------------------


def test_event_pushes_and_writes_nothing_locally(relay, tmp_path, log_lines, fixed_clock):
    r = make(relay, tmp_path, log_lines, fixed_clock)
    assert r.event("submission_failed", {"id": "abc"}) is None
    assert len(relay.rows) == 1
    assert relay.rows[0]["kind"] == "event"
    assert relay.rows[0]["body"] == {"event": "submission_failed", "id": "abc"}
    assert list(tmp_path.iterdir()) == []
    assert log_lines == []


def test_event_journal_writes_one_jsonl_line(relay, tmp_path, log_lines, fixed_clock):
    r = make(relay, tmp_path, log_lines, fixed_clock, journal=True)
    r.event("started", {"pid": 1})
    r.event("stopped", {"pid": 1})
    path = tmp_path / "events" / "2026-09-06.jsonl"
    lines = path.read_text(encoding="utf-8").splitlines()
    assert len(lines) == 2
    assert json.loads(lines[0]) == {"event": "started", "pid": 1}
    assert json.loads(lines[1]) == {"event": "stopped", "pid": 1}
    assert len(relay.rows) == 2


# --- the never-raise rule --------------------------------------------------


def test_relay_down_is_swallowed_and_local_file_still_written(relay, tmp_path, log_lines, fixed_clock):
    relay.fail_next(1, status=500)
    r = make(relay, tmp_path, log_lines, fixed_clock)
    assert r.heartbeat({"ok": True}) is None
    assert (tmp_path / "heartbeat.json").exists()
    assert relay.rows == []
    assert r.last_push_error is not None and "500" in r.last_push_error
    assert len(log_lines) == 1
    assert log_lines[0].startswith("reporter:")
    # the next call recovers and clears the error
    r.heartbeat({"ok": True})
    assert len(relay.rows) == 1
    assert r.last_push_error is None


def test_relay_401_is_swallowed(relay, tmp_path, log_lines, fixed_clock):
    r = make(relay, tmp_path, log_lines, fixed_clock, relay_key=None)
    r.report("2026-09-06", {"x": 1})
    assert (tmp_path / "reports" / "2026-09-06.json").exists()
    assert relay.rows == []
    assert r.last_push_error is not None and "401" in r.last_push_error
    assert len(log_lines) == 1


def test_relay_slow_times_out_and_is_swallowed(relay, tmp_path, log_lines, fixed_clock):
    relay.delay_s = 1.5
    r = make(relay, tmp_path, log_lines, fixed_clock, timeout_s=0.3)
    assert r.heartbeat({"ok": True}) is None
    assert (tmp_path / "heartbeat.json").exists()
    assert r.last_push_error is not None
    assert len(log_lines) == 1
    assert "reporter:" in log_lines[0]


def test_relay_unset_is_local_only_with_one_construction_log(tmp_path, log_lines, fixed_clock, monkeypatch):
    monkeypatch.delenv("MONITOR_RELAY_URL", raising=False)
    monkeypatch.delenv("MONITOR_RELAY_KEY", raising=False)
    r = make(None, tmp_path, log_lines, fixed_clock, relay_url=None, relay_key=None)
    assert len(log_lines) == 1
    assert "relay" in log_lines[0]
    assert r.last_push_error is not None
    assert r.heartbeat({"ok": True}) is None
    assert r.event("x", {}) is None
    assert r.report("2026-09-06", {}) is None
    assert (tmp_path / "heartbeat.json").exists()
    assert (tmp_path / "reports" / "2026-09-06.json").exists()
    assert len(log_lines) == 1  # nothing more per call


def test_health_dir_unwritable_is_swallowed_and_push_still_happens(relay, tmp_path, log_lines, fixed_clock):
    # a FILE where the health dir should be: mkdir/open fails on every OS
    blocker = tmp_path / "blocker"
    blocker.write_text("x", encoding="utf-8")
    r = make(relay, tmp_path, log_lines, fixed_clock, health_dir=str(blocker))
    assert r.heartbeat({"ok": True}) is None
    assert len(log_lines) == 1
    assert r.last_push_error is not None
    assert len(relay.rows) == 1  # the push went ahead anyway
    assert r.report("2026-09-06", {}) is None
    assert len(log_lines) == 2
    assert len(relay.rows) == 2


def test_health_dir_unset_is_push_only(relay, tmp_path, log_lines, fixed_clock, monkeypatch):
    monkeypatch.delenv("HEALTH_DIR", raising=False)
    r = make(relay, tmp_path, log_lines, fixed_clock, health_dir=None)
    assert len(log_lines) == 1  # one line at construction
    r.heartbeat({"ok": True})
    assert len(relay.rows) == 1
    assert len(log_lines) == 1


def test_unserialisable_fields_are_swallowed_once(relay, tmp_path, log_lines, fixed_clock):
    r = make(relay, tmp_path, log_lines, fixed_clock)
    assert r.heartbeat({"bad": object()}) is None
    assert not (tmp_path / "heartbeat.json").exists()
    assert relay.rows == []
    assert r.last_push_error is not None
    assert len(log_lines) == 1
    assert "TypeError" in log_lines[0]


def test_bad_arguments_never_raise(relay, tmp_path, log_lines, fixed_clock):
    r = make(relay, tmp_path, log_lines, fixed_clock)
    assert r.heartbeat(None) is None
    assert r.heartbeat("not a dict") is None
    assert r.event(None, None) is None
    assert r.report(None, None) is None
    assert r.report("2026-09-06", "nope") is None
    assert r.last_push_error is not None
    assert len(log_lines) >= 1
    # a broken log callable is not allowed to raise either
    r2 = Reporter("p", health_dir=str(tmp_path), relay_url=relay.url, relay_key=KEY,
                  log=lambda s: 1 / 0, clock=fixed_clock)
    relay.fail_next(1)
    assert r2.heartbeat({"ok": True}) is None
    # a broken clock, a bad tz, a bad timeout
    r3 = Reporter("p", health_dir=str(tmp_path), relay_url=relay.url, relay_key=KEY,
                  tz="Not/AZone", timeout_s="soon", log=log_lines.append, clock=lambda: 1 / 0)
    assert r3.heartbeat({"ok": True}) is None
    body = json.loads((tmp_path / "heartbeat.json").read_text(encoding="utf-8"))
    assert body["schema"] == 2 and body["written_at"][-6] in "+-"


def test_constructor_never_raises_even_with_garbage(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)  # health_dir=123 becomes a relative folder "123"
    r = Reporter(None, health_dir=123, relay_url=object(), relay_key=5, tz=None,
                 timeout_s=None, journal="yes", log="not callable", clock="nope")
    assert r.heartbeat({"ok": True}) is None
    assert r.event("x", {}) is None
    assert r.report("d", {}) is None


# --- defaults from the environment ----------------------------------------


def test_env_defaults(relay, tmp_path, fixed_clock, monkeypatch, caplog):
    monkeypatch.setenv("MONITOR_RELAY_URL", relay.url)
    monkeypatch.setenv("MONITOR_RELAY_KEY", KEY)
    monkeypatch.setenv("HEALTH_DIR", str(tmp_path))
    r = Reporter("my-bot", clock=fixed_clock)
    with caplog.at_level(logging.WARNING, logger="pulse_reporter"):
        r.heartbeat({"ok": True})
    assert (tmp_path / "heartbeat.json").exists()
    assert len(relay.rows) == 1
    assert relay.requests[0]["headers"]["apikey"] == KEY
    assert caplog.records == []


def test_default_log_is_stdlib_logger(relay, tmp_path, fixed_clock, monkeypatch, caplog):
    monkeypatch.delenv("MONITOR_RELAY_URL", raising=False)
    monkeypatch.delenv("MONITOR_RELAY_KEY", raising=False)
    with caplog.at_level(logging.INFO, logger="pulse_reporter"):
        Reporter("my-bot", health_dir=str(tmp_path), clock=fixed_clock)
    assert any("relay" in rec.getMessage() for rec in caplog.records)


def test_default_clock_writes_offset_timestamp(relay, tmp_path, log_lines):
    r = Reporter("p", health_dir=str(tmp_path), relay_url=relay.url, relay_key=KEY,
                 log=log_lines.append)
    r.heartbeat({})
    body = json.loads((tmp_path / "heartbeat.json").read_text(encoding="utf-8"))
    assert body["written_at"][-6] in "+-"
    assert len(body["written_at"]) == len("2026-09-06T20:20:00+02:00")
    assert log_lines == []
