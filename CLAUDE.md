# pulse-reporter

## Session start (always)
Read STATE.md, then the tail of LOG.md. That is the full orientation.

## Purpose
A public, standard-library-only Python package (`pulse_reporter`) an unattended program installs to report health: `heartbeat` / `event` / `report`, local file first, then a push to a monitoring relay. Full spec: docs/PRD.md.

## Rules
- **Nothing in `Reporter` ever raises.** Every failure becomes one log line and `last_push_error`. A change that lets an exception escape is a bug, whatever else it fixes.
- **Zero runtime dependencies**, Python >= 3.11. A build backend is fine; `dependencies` in pyproject stays `[]`.
- **This repo is PUBLIC and GENERIC.** No secrets, no data, no internal paths, and no name of any company, product, client, program, person, host or place anywhere in the tree: neutral examples only (`my-bot` / `other-bot`). `tests/test_no_secrets.py` guards both and must be green before every push.
- The relay request/response shapes (`POST/GET /rest/v1/events`) are shared with the monitor that reads the relay: change both together, and bump the tag.
- Releases are git tags (`vX.Y.Z`); programs pin the tag in their install line. Never move a tag.
- Test command: `uv run pytest -q`.

## Pointers
Current state: STATE.md · Log: LOG.md · Spec: docs/PRD.md
