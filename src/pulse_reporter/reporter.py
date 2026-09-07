"""The Reporter: local health files first, then a push to the monitoring relay.

Nothing in this class ever raises. Every failure (bad arguments, a full disk,
a dead network, a 4xx from the relay) ends in one log line shaped
`reporter: <what> (<ExceptionClass>): <message>` and `last_push_error` set.
"""

from __future__ import annotations

import json
import logging
import os
import urllib.error
import urllib.request
from datetime import datetime, timezone

from .helpers import iso, now_tz, write_json_atomic, zone

HEARTBEAT_SCHEMA = 2
_DEFAULT_TZ = "UTC"
_DEFAULT_TIMEOUT = 5.0
_NO_RELAY = "no relay configured"


def _default_log(msg: str) -> None:
    logging.getLogger("pulse_reporter").warning(msg)


class Reporter:
    """heartbeat / event / report for one program. `program` is the health folder name."""

    def __init__(self, program: str, *, health_dir: str | None = None,
                 relay_url: str | None = None, relay_key: str | None = None,
                 tz: str = _DEFAULT_TZ, timeout_s: float = _DEFAULT_TIMEOUT,
                 journal: bool = False, log=None, clock=None):
        self.last_push_error: str | None = None
        # Every attribute gets a safe value before anything that could fail.
        self._log = log if callable(log) else _default_log
        self.program = str(program) if program is not None else "unknown"
        self.journal = bool(journal)
        self.tz = _DEFAULT_TZ
        self.timeout_s = _DEFAULT_TIMEOUT
        self.health_dir: str | None = None
        self.relay_url: str | None = None
        self.relay_key: str | None = None
        self._clock = None
        try:
            self._configure(health_dir, relay_url, relay_key, tz, timeout_s, clock)
        except Exception as e:  # noqa: BLE001 - the never-raise rule
            self._swallow("constructing", e)

    # --- setup ------------------------------------------------------------

    def _configure(self, health_dir, relay_url, relay_key, tz, timeout_s, clock) -> None:
        if isinstance(tz, str) and tz:
            self.tz = tz
        if zone(self.tz) is None:
            self._logline(f"reporter: timezone {self.tz!r} is not available on this machine "
                          "(no tzdata); timestamps use the machine's local zone")
        try:
            t = float(timeout_s)
            self.timeout_s = t if t > 0 else _DEFAULT_TIMEOUT
        except (TypeError, ValueError) as e:
            self._swallow(f"bad timeout_s {timeout_s!r}, using {_DEFAULT_TIMEOUT}", e)
        self._clock = clock if callable(clock) else None

        hd = health_dir if health_dir is not None else os.environ.get("HEALTH_DIR")
        self.health_dir = str(hd) if hd not in (None, "") else None
        if self.health_dir is None:
            self._logline("reporter: no health dir configured (HEALTH_DIR unset); local files are off")

        url = relay_url if relay_url is not None else os.environ.get("MONITOR_RELAY_URL")
        key = relay_key if relay_key is not None else os.environ.get("MONITOR_RELAY_KEY")
        self.relay_url = str(url).rstrip("/") if isinstance(url, str) and url else None
        self.relay_key = str(key) if key not in (None, "") else None
        if self.relay_url is None:
            self.last_push_error = _NO_RELAY
            self._logline("reporter: no relay configured (MONITOR_RELAY_URL unset); local only")

    # --- the three calls ---------------------------------------------------

    def heartbeat(self, fields: dict) -> None:
        """Write `<health_dir>/heartbeat.json` atomically, then push kind=heartbeat."""
        self.last_push_error = None
        try:
            body = self._as_dict(fields, "heartbeat fields")
            if body is None:
                return None
            body.setdefault("schema", HEARTBEAT_SCHEMA)
            if not isinstance(body.get("written_at"), str) or not body["written_at"]:
                body["written_at"] = self._now_iso()
            if not self._serialisable(body, "heartbeat"):
                return None
            self._write_local("heartbeat.json", body, "heartbeat")
            self._push("heartbeat", body["written_at"], body)
        except Exception as e:  # noqa: BLE001
            self._swallow("heartbeat", e)
        return None

    def event(self, kind: str, body: dict) -> None:
        """Push kind=event with body {"event": kind, **body}; journal locally only when asked."""
        self.last_push_error = None
        try:
            extra = self._as_dict(body, "event body")
            if extra is None:
                return None
            if not isinstance(kind, str) or not kind:
                self._swallow("event kind must be a non-empty string", TypeError(repr(kind)))
                return None
            payload = {"event": kind, **extra}
            if not self._serialisable(payload, "event"):
                return None
            written_at = self._now_iso()
            if self.journal:
                self._append_journal(payload, written_at)
            self._push("event", written_at, payload)
        except Exception as e:  # noqa: BLE001
            self._swallow("event", e)
        return None

    def report(self, day: str, body: dict) -> None:
        """Write `<health_dir>/reports/<day>.json` atomically, then push kind=report."""
        self.last_push_error = None
        try:
            extra = self._as_dict(body, "report body")
            if extra is None:
                return None
            if not isinstance(day, str) or not day or "/" in day or "\\" in day or ".." in day:
                self._swallow("report day must be a plain YYYY-MM-DD string", TypeError(repr(day)))
                return None
            payload = {"date": day, **extra}
            if not self._serialisable(payload, "report"):
                return None
            self._write_local(os.path.join("reports", f"{day}.json"), payload, "report")
            self._push("report", self._now_iso(), payload)
        except Exception as e:  # noqa: BLE001
            self._swallow("report", e)
        return None

    # --- internals ---------------------------------------------------------

    def _now(self) -> datetime:
        if self._clock is not None:
            try:
                dt = self._clock()
                if isinstance(dt, datetime):
                    if dt.tzinfo is not None:
                        return dt
                    z = zone(self.tz)
                    return dt.replace(tzinfo=z) if z is not None else dt.astimezone()
                raise TypeError(f"clock returned {type(dt).__name__}, not datetime")
            except Exception as e:  # noqa: BLE001
                self._swallow("clock failed, using the system clock", e)
        try:
            return now_tz(self.tz)
        except Exception:  # noqa: BLE001
            return datetime.now(timezone.utc)

    def _now_iso(self) -> str:
        return iso(self._now())

    def _as_dict(self, value, what: str) -> dict | None:
        if isinstance(value, dict):
            return dict(value)
        self._swallow(f"{what} must be a dict", TypeError(f"got {type(value).__name__}"))
        return None

    def _serialisable(self, obj, what: str) -> bool:
        try:
            json.dumps(obj)
            return True
        except (TypeError, ValueError) as e:
            self._swallow(f"{what} is not JSON-serialisable", e)
            return False

    def _write_local(self, rel: str, obj, what: str) -> None:
        if self.health_dir is None:
            return
        try:
            write_json_atomic(os.path.join(self.health_dir, rel), obj)
        except Exception as e:  # noqa: BLE001
            self._swallow(f"could not write {what} file {rel}", e)

    def _append_journal(self, payload: dict, written_at: str) -> None:
        if self.health_dir is None:
            return
        try:
            day = written_at[:10]
            folder = os.path.join(self.health_dir, "events")
            os.makedirs(folder, exist_ok=True)
            with open(os.path.join(folder, f"{day}.jsonl"), "a", encoding="utf-8") as fh:
                fh.write(json.dumps(payload, ensure_ascii=False) + "\n")
        except Exception as e:  # noqa: BLE001
            self._swallow("could not append to the event journal", e)

    def _push(self, kind: str, written_at: str, body: dict) -> None:
        if self.relay_url is None:
            self.last_push_error = _NO_RELAY
            return
        try:
            data = json.dumps({
                "program": self.program,
                "kind": kind,
                "written_at": written_at,
                "body": body,
            }).encode("utf-8")
            req = urllib.request.Request(self.relay_url + "/rest/v1/events", data=data, method="POST")
            req.add_header("Content-Type", "application/json")
            req.add_header("Prefer", "return=minimal")
            if self.relay_key is not None:
                req.add_header("apikey", self.relay_key)
                req.add_header("Authorization", "Bearer " + self.relay_key)
            with urllib.request.urlopen(req, timeout=self.timeout_s) as resp:
                status = getattr(resp, "status", 200)
                if not 200 <= int(status) < 300:
                    raise RuntimeError(f"relay answered HTTP {status}")
        except urllib.error.HTTPError as e:
            self._swallow(f"push {kind} rejected by the relay (HTTP {e.code})", e)
        except Exception as e:  # noqa: BLE001
            self._swallow(f"push {kind} failed", e)

    def _swallow(self, what: str, exc: BaseException) -> None:
        msg = f"reporter: {what} ({type(exc).__name__}): {exc}"
        self.last_push_error = msg
        self._logline(msg)

    def _logline(self, msg: str) -> None:
        try:
            self._log(msg)
        except Exception:  # noqa: BLE001 - a broken logger is not allowed to raise either
            try:
                _default_log(msg)
            except Exception:  # noqa: BLE001
                pass
