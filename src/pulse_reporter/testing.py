"""FakeRelay: an in-process stand-in for the Supabase relay (`/rest/v1/events`).

Shared by this package's tests and by the tests of any program or monitor that talks to the relay. Standard library only.

    with FakeRelay() as fake:
        Reporter("my-bot", relay_url=fake.url, relay_key="anon", health_dir=tmp).heartbeat({})
        assert fake.rows[0]["kind"] == "heartbeat"

Serves:
- POST /rest/v1/events   401 without an `apikey` header; 400 on bad JSON / bad kind;
                         201 (empty body with `Prefer: return=minimal`, else the row as a list).
- GET  /rest/v1/events   honours `received_at=gt.<ts>`, `program=eq.<x>`, `kind=eq.<x>`,
                         `order=id.asc|desc`, `limit=N`; returns a JSON list of row dicts.
"""

from __future__ import annotations

import json
import threading
import time
from datetime import datetime, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qsl, urlsplit

KINDS = ("heartbeat", "event", "report")


def _utc_iso() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


class Headers(dict):
    """Case-insensitive header dict (urllib sends `Apikey`, Supabase reads `apikey`)."""

    def __init__(self, items=()):
        super().__init__()
        for k, v in dict(items).items():
            self[k] = v

    def __setitem__(self, key, value):
        super().__setitem__(str(key).lower(), value)

    def __getitem__(self, key):
        return super().__getitem__(str(key).lower())

    def __contains__(self, key):
        return super().__contains__(str(key).lower())

    def get(self, key, default=None):
        return super().get(str(key).lower(), default)


def _parse_ts(value: str) -> datetime:
    dt = datetime.fromisoformat(value.strip().replace("Z", "+00:00"))
    return dt if dt.tzinfo is not None else dt.replace(tzinfo=timezone.utc)


class FakeRelay:
    def __init__(self, host: str = "127.0.0.1"):
        self._host = host
        self._lock = threading.Lock()
        self._next_id = 1
        self._fail_queue: list[int] = []
        self.delay_s: float = 0.0
        self.rows: list[dict] = []
        self.requests: list[dict] = []
        self._server: ThreadingHTTPServer | None = None
        self._thread: threading.Thread | None = None
        self.url: str = ""

    # --- lifecycle ---------------------------------------------------------

    def start(self) -> "FakeRelay":
        relay = self

        class Handler(BaseHTTPRequestHandler):
            protocol_version = "HTTP/1.1"

            def log_message(self, *_args):  # silence the default stderr chatter
                pass

            def do_POST(self):
                relay._handle(self, "POST")

            def do_GET(self):
                relay._handle(self, "GET")

        self._server = ThreadingHTTPServer((self._host, 0), Handler)
        self._server.daemon_threads = True
        host, port = self._server.server_address[:2]
        self.url = f"http://{host}:{port}"
        self._thread = threading.Thread(target=self._server.serve_forever, daemon=True)
        self._thread.start()
        return self

    def stop(self) -> None:
        if self._server is not None:
            self._server.shutdown()
            self._server.server_close()
            self._server = None
        if self._thread is not None:
            self._thread.join(timeout=5)
            self._thread = None

    def __enter__(self) -> "FakeRelay":
        return self.start()

    def __exit__(self, *_exc) -> None:
        self.stop()

    # --- test controls -----------------------------------------------------

    def add(self, program: str, kind: str, body: dict, *, written_at: str | None = None,
            received_at: str | None = None) -> dict:
        """Seed a row directly (as if a program had pushed it)."""
        with self._lock:
            row = {
                "id": self._next_id,
                "program": program,
                "kind": kind,
                "written_at": written_at or _utc_iso(),
                "body": body,
                "received_at": received_at or _utc_iso(),
            }
            self._next_id += 1
            self.rows.append(row)
            return row

    def fail_next(self, n: int = 1, status: int = 500) -> None:
        """The next `n` requests answer `status` with a JSON error body."""
        with self._lock:
            self._fail_queue.extend([int(status)] * int(n))

    # --- serving -----------------------------------------------------------

    def _handle(self, h: BaseHTTPRequestHandler, method: str) -> None:
        length = int(h.headers.get("Content-Length") or 0)
        raw = h.rfile.read(length) if length else b""
        try:
            parsed = json.loads(raw.decode("utf-8")) if raw else None
        except (ValueError, UnicodeDecodeError):
            parsed = None
        headers = Headers(h.headers.items())
        with self._lock:
            self.requests.append({"method": method, "path": h.path, "headers": headers, "json": parsed})
            forced = self._fail_queue.pop(0) if self._fail_queue else None
            delay = self.delay_s
        if delay:
            time.sleep(delay)
        if forced is not None:
            return self._send(h, forced, {"message": f"forced failure {forced}"})
        split = urlsplit(h.path)
        if split.path != "/rest/v1/events":
            return self._send(h, 404, {"message": "not found"})
        if not headers.get("apikey"):
            return self._send(h, 401, {"message": "No API key found in request"})
        if method == "POST":
            return self._post(h, raw, parsed, headers)
        return self._get(h, split.query)

    def _post(self, h, raw: bytes, parsed, headers: dict) -> None:
        if raw and parsed is None:
            return self._send(h, 400, {"message": "invalid JSON"})
        items = parsed if isinstance(parsed, list) else [parsed]
        rows = []
        for item in items:
            if not isinstance(item, dict) or item.get("kind") not in KINDS \
                    or not isinstance(item.get("program"), str) or "body" not in item:
                return self._send(h, 400, {"message": "bad row: program, kind in "
                                                      f"{list(KINDS)} and body are required"})
            try:
                if len(json.dumps(item["body"])) > 65536:
                    return self._send(h, 400, {"message": "body over 65536 bytes"})
            except (TypeError, ValueError):
                return self._send(h, 400, {"message": "body not JSON"})
            written_at = item.get("written_at")
            if written_at is not None:
                try:
                    _parse_ts(str(written_at))
                except ValueError:
                    return self._send(h, 400, {"message": "written_at is not a timestamp"})
            rows.append(self.add(item["program"], item["kind"], item["body"],
                                 written_at=str(written_at) if written_at is not None else None))
        if "return=minimal" in (headers.get("Prefer") or ""):
            return self._send(h, 201, None)
        return self._send(h, 201, rows)

    def _get(self, h, query: str) -> None:
        params = parse_qsl(query, keep_blank_values=True)
        with self._lock:
            rows = [dict(r) for r in self.rows]
        order_desc = False
        limit = None
        for key, value in params:
            if key == "received_at" and value.startswith("gt."):
                cursor = _parse_ts(value[3:])
                rows = [r for r in rows if _parse_ts(r["received_at"]) > cursor]
            elif key == "received_at" and value.startswith("gte."):
                cursor = _parse_ts(value[4:])
                rows = [r for r in rows if _parse_ts(r["received_at"]) >= cursor]
            elif key in ("program", "kind") and value.startswith("eq."):
                rows = [r for r in rows if r[key] == value[3:]]
            elif key == "id" and value.startswith("gt."):
                rows = [r for r in rows if r["id"] > int(value[3:])]
            elif key == "order":
                order_desc = value.endswith(".desc")
            elif key == "limit":
                limit = int(value)
        rows.sort(key=lambda r: r["id"], reverse=order_desc)
        if limit is not None:
            rows = rows[:limit]
        return self._send(h, 200, rows)

    @staticmethod
    def _send(h: BaseHTTPRequestHandler, status: int, payload) -> None:
        data = b"" if payload is None else json.dumps(payload).encode("utf-8")
        h.send_response(status)
        h.send_header("Content-Type", "application/json")
        h.send_header("Content-Length", str(len(data)))
        h.end_headers()
        if data:
            h.wfile.write(data)
