# pulse-reporter

A tiny health reporter for programs that run unattended (bots, sync jobs, watchdogs).
Each call writes a local file first, then pushes the same thing to the monitoring relay.
Standard library only, Python 3.11+, and **nothing in it ever raises**: a failed push is
logged and swallowed, so the program it lives in keeps running.

## Install

```
pulse-reporter @ git+https://github.com/Liamsproule/pulse-reporter@v0.1.0
```

Put that line in the program's `requirements.txt` / `pyproject.toml` dependencies.

## Use

```python
from pulse_reporter import Reporter

rep = Reporter("my-bot")                       # program = its health folder name
rep.heartbeat({"ok": True, "queue": 3})              # health_dir/heartbeat.json, then a push
rep.event("submission_failed", {"id": "abc123"})     # a push only (journal=True adds a local JSONL line)
rep.report("2026-09-06", {"sent": 4, "failed": 0})   # health_dir/reports/2026-09-06.json, then a push
```

Configuration comes from the environment unless passed explicitly:

| Setting | Env var | Meaning |
|---|---|---|
| `health_dir` | `HEALTH_DIR` | Folder for `heartbeat.json`, `reports/<day>.json`, `events/<day>.jsonl`. Unset = no local files. |
| `relay_url` | `MONITOR_RELAY_URL` | The Supabase project URL. Unset = local only (one log line at construction). |
| `relay_key` | `MONITOR_RELAY_KEY` | The anon key, sent as `apikey` + `Authorization: Bearer`. |
| `tz` | | Zone for `written_at` (default `UTC`; any IANA name, e.g. `Europe/Berlin`). |
| `timeout_s` | | Push timeout, default 5 s. |
| `journal` | | `True` = `event()` also appends to `events/<day>.jsonl`. |
| `log` | | A callable taking one string; default = the `pulse_reporter` stdlib logger (warning). |
| `clock` | | Callable returning an aware `datetime`; injectable for tests. |

What the calls do:

- `heartbeat(fields)` adds `schema: 2` and `written_at` (ISO 8601 with offset, seconds) when the
  caller did not, writes `heartbeat.json` atomically (temp file + rename), then pushes `kind=heartbeat`.
- `event(kind, body)` pushes `kind=event` with body `{"event": kind, **body}`.
- `report(day, body)` writes `reports/<day>.json` atomically, then pushes `kind=report` with
  body `{"date": day, **body}`.

Local writes always happen before the push, so a program with no network still has today's files.

Windows note: Windows has no zone database, so a named zone other than `UTC` only resolves there
when the `tzdata` package is installed (`pip install tzdata`). Without it the reporter logs one
line at construction and stamps `written_at` in the machine's local zone instead (still with an offset).

A failed push is logged and swallowed. Bad arguments, a full disk, a dead network, a 4xx from the
relay: every one ends in a single log line shaped `reporter: <what> (<ExceptionClass>): <message>`
and sets `rep.last_push_error`, which the program can copy into its own log. It is reset at the
start of every call, so after a call it holds that call's failure (or `None` when all went well;
`"no relay configured"` when running local-only).

## Helpers

```python
from pulse_reporter import now_tz, iso, write_json_atomic, git_commit, disk_free_gb

now_tz("Europe/Berlin")             # aware datetime in that zone (default "UTC")
iso(dt)                             # "2026-09-06T20:20:00+02:00"
write_json_atomic(path, obj)        # temp file + os.replace; creates parent folders
git_commit(repo_root)               # 40-hex HEAD read from .git (no subprocess), or None
disk_free_gb(path)                  # free GB on that volume as a float (0.0 when unreadable)
```

## Testing your program with `FakeRelay`

```python
from pulse_reporter import Reporter
from pulse_reporter.testing import FakeRelay

with FakeRelay() as fake:
    rep = Reporter("my-bot", relay_url=fake.url, relay_key="anon", health_dir=tmp_dir)
    rep.heartbeat({"ok": True})
    assert fake.rows[0]["kind"] == "heartbeat"
    assert fake.requests[0]["headers"]["apikey"] == "anon"

    fake.fail_next(1, status=500)      # the next request answers 500
    fake.delay_s = 10                  # every response waits (to exercise the timeout)
    fake.add("other-bot", "event", {"event": "started"}, received_at="2026-09-06T10:00:00+00:00")
```

`FakeRelay` is an `http.server` on `127.0.0.1:<ephemeral>` in a thread. It serves
`POST /rest/v1/events` (401 without an `apikey` header, 201 with `Prefer: return=minimal`) and
`GET /rest/v1/events` honouring `received_at=gt.<ts>`, `order=id.asc`, `limit=N` (plus
`program=eq.<x>` / `kind=eq.<x>`), returning a JSON list of `{id, program, kind, written_at, body,
received_at}` rows with `id` counting up from 1. `fake.rows` and `fake.requests` (method, path,
headers, json) are plain lists you can assert on.

## Development

```
uv run pytest -q
```

`tests/test_no_secrets.py` scans the whole tree for credential-shaped strings and for any
non-neutral name (the tree stays generic); it must be green before every push.

MIT licence.
