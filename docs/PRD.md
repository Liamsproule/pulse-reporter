# pulse-reporter — PRD

## What it is
One small package an unattended program (a bot, a sync job, a watchdog) installs to say "I am alive and this is what happened". It writes the program's health files locally and pushes the same rows to a monitoring relay (a Supabase table) so a monitor on another machine can watch it without any path into it. Standard library only, Python 3.11+, MIT, public on GitHub, pinned by tag.

## The three calls
`Reporter(program, *, health_dir, relay_url, relay_key, tz, timeout_s, journal, log, clock)` — `program` is the health folder name; defaults come from `HEALTH_DIR`, `MONITOR_RELAY_URL`, `MONITOR_RELAY_KEY`.

| Call | Local (before the push) | Push (`POST {relay}/rest/v1/events`) |
|---|---|---|
| `heartbeat(fields)` | `heartbeat.json`, atomic; adds `schema: 2` and `written_at` (ISO 8601 with offset, seconds) when missing | `kind=heartbeat`, body = the same dict |
| `event(kind, body)` | nothing, unless `journal=True`: one JSONL line in `events/<day>.jsonl` | `kind=event`, body `{"event": kind, **body}` |
| `report(day, body)` | `reports/<day>.json`, atomic | `kind=report`, body `{"date": day, **body}` |

Push shape: `{"program", "kind", "written_at", "body"}` with headers `apikey`, `Authorization: Bearer`, `Content-Type: application/json`, `Prefer: return=minimal`; 5 s timeout. No relay configured = local only, one log line at construction.

## The never-raise rule
Nothing in the class ever raises. Bad arguments, a full disk, a dead network, a non-2xx from the relay: each ends in exactly one log line shaped `reporter: <what> (<ExceptionClass>): <message>` and sets `last_push_error` (cleared by the next successful push). Local writes happen before the push so a program with no network still has today's files. A program must never fall over because its monitoring did.

## Also shipped
Helpers `now_tz`, `iso`, `write_json_atomic`, `git_commit` (reads `.git` directly, no subprocess), `disk_free_gb`; and `pulse_reporter.testing.FakeRelay`, an in-process stand-in for the relay's insert and read endpoints, for the tests of any program or monitor that talks to the relay.

## Out of scope
Reading the relay in production (the monitor's job), alerting, retries or queuing of failed pushes (a missed heartbeat is itself the signal).
