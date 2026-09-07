# STATE.md — pulse-reporter

## Where things stand (2026-09-07)
- v0.1.0 built and tagged: `Reporter` (heartbeat / event / report), helpers, `testing.FakeRelay`, tests green, secret-scan and public-tree guard green.
- Install line: `pulse-reporter @ git+https://github.com/Liamsproule/pulse-reporter@v0.1.0`.

## Next action
- Nothing in this repo. Programs install the tag; the monitor that reads the relay reuses `FakeRelay` in its tests.

## Watch-outs
- Public, generic repo: the guard tests run over the whole tree; keep them green before every push. Neutral example names only (`my-bot` / `other-bot`).
- A change to the relay request/response shape needs a new tag and a matching change in the monitor.
