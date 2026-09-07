"""Standard-library helpers shared by every program that reports."""

from __future__ import annotations

import json
import os
import re
import shutil
import tempfile
from datetime import datetime, timezone, tzinfo
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

_HEX40 = re.compile(r"^[0-9a-f]{40}$")


def zone(tz: str) -> tzinfo | None:
    """ZoneInfo for `tz`, or None when the zone database has no such key.

    Windows ships no zone database: without the `tzdata` package every name is
    unknown there, and callers fall back to the machine's local zone.
    """
    if tz == "UTC":
        return timezone.utc  # always available, even without a zone database
    try:
        return ZoneInfo(tz)
    except (ZoneInfoNotFoundError, ValueError, TypeError, OSError):
        return None


def now_tz(tz: str = "UTC") -> datetime:
    """The current time, timezone-aware, in the named zone.

    Falls back to the machine's local zone (still aware, still with an offset)
    when the named zone cannot be loaded, so a heartbeat is never blocked on tzdata.
    """
    z = zone(tz)
    return datetime.now(z) if z is not None else datetime.now().astimezone()


def iso(dt: datetime) -> str:
    """ISO 8601 with the UTC offset and whole seconds, e.g. 2026-09-06T20:20:00-06:00."""
    return dt.isoformat(timespec="seconds")


def write_json_atomic(path: str, obj) -> None:
    """Write JSON to a temp file in the same folder, then os.replace it into place.

    Parent folders are created. A reader never sees a half-written file.
    Raises on failure (the Reporter is what swallows).
    """
    path = os.fspath(path)
    folder = os.path.dirname(path) or "."
    os.makedirs(folder, exist_ok=True)
    text = json.dumps(obj, indent=2, ensure_ascii=False, sort_keys=True)
    fd, tmp = tempfile.mkstemp(prefix=".tmp-", suffix=".json", dir=folder)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            fh.write(text)
            fh.write("\n")
            fh.flush()
            os.fsync(fh.fileno())
        os.replace(tmp, path)
    except BaseException:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise


def _git_dir(repo_root: str) -> str | None:
    """Resolve `<root>/.git` (a folder, or a worktree's `gitdir:` pointer file)."""
    dot_git = os.path.join(repo_root, ".git")
    if os.path.isdir(dot_git):
        return dot_git
    if os.path.isfile(dot_git):
        with open(dot_git, encoding="utf-8") as fh:
            line = fh.read().strip()
        if line.startswith("gitdir:"):
            target = line[len("gitdir:"):].strip()
            if not os.path.isabs(target):
                target = os.path.join(repo_root, target)
            return target if os.path.isdir(target) else None
    return None


def _read_ref(git_dir: str, ref: str) -> str | None:
    loose = os.path.join(git_dir, *ref.split("/"))
    if os.path.isfile(loose):
        with open(loose, encoding="utf-8") as fh:
            value = fh.read().strip()
        return value if _HEX40.match(value) else None
    # A worktree's git dir keeps HEAD locally but refs in the common dir.
    common = os.path.join(git_dir, "commondir")
    if os.path.isfile(common):
        with open(common, encoding="utf-8") as fh:
            rel = fh.read().strip()
        common_dir = rel if os.path.isabs(rel) else os.path.join(git_dir, rel)
        if os.path.isdir(common_dir) and os.path.normpath(common_dir) != os.path.normpath(git_dir):
            found = _read_ref(common_dir, ref)
            if found:
                return found
    packed = os.path.join(git_dir, "packed-refs")
    if os.path.isfile(packed):
        with open(packed, encoding="utf-8") as fh:
            for line in fh:
                line = line.strip()
                if not line or line.startswith("#") or line.startswith("^"):
                    continue
                parts = line.split(" ", 1)
                if len(parts) == 2 and parts[1] == ref and _HEX40.match(parts[0]):
                    return parts[0]
    return None


def git_commit(repo_root: str) -> str | None:
    """The 40-hex commit the working tree is at, read from .git without a subprocess.

    Handles a symbolic HEAD (loose ref, then packed-refs), a detached HEAD, and a
    worktree `.git` pointer file. None when there is no .git or nothing resolves.
    """
    try:
        git_dir = _git_dir(os.fspath(repo_root))
        if git_dir is None:
            return None
        head_path = os.path.join(git_dir, "HEAD")
        if not os.path.isfile(head_path):
            return None
        with open(head_path, encoding="utf-8") as fh:
            head = fh.read().strip()
        if head.startswith("ref:"):
            return _read_ref(git_dir, head[len("ref:"):].strip())
        return head if _HEX40.match(head) else None
    except (OSError, UnicodeDecodeError, TypeError, ValueError):
        return None


def disk_free_gb(path: str) -> float:
    """Free space on the volume holding `path`, in GB (1024^3). 0.0 when unreadable."""
    try:
        return round(shutil.disk_usage(os.fspath(path)).free / (1024 ** 3), 2)
    except (OSError, TypeError, ValueError):
        return 0.0
