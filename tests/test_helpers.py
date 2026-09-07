"""helpers: now_tz / iso / write_json_atomic / git_commit / disk_free_gb."""

from __future__ import annotations

import json
import re
from datetime import datetime, timezone

from pulse_reporter import disk_free_gb, git_commit, iso, now_tz, write_json_atomic

SHA = "0123456789abcdef0123456789abcdef01234567"
SHA2 = "fedcba9876543210fedcba9876543210fedcba98"


def test_now_tz_is_aware_and_in_zone():
    dt = now_tz("Europe/Berlin")
    assert dt.tzinfo is not None
    assert dt.utcoffset() is not None
    assert str(dt.tzinfo) == "Europe/Berlin"


def test_now_tz_unknown_zone_falls_back_to_local_aware_time():
    dt = now_tz("Not/AZone")
    assert dt.tzinfo is not None
    assert dt.utcoffset() is not None


def test_iso_has_offset_and_seconds_only():
    dt = datetime(2026, 9, 6, 20, 20, 0, 123456, tzinfo=timezone.utc)
    s = iso(dt)
    assert s == "2026-09-06T20:20:00+00:00"
    assert re.fullmatch(r"\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}[+-]\d{2}:\d{2}", s)


def test_write_json_atomic_creates_parents_and_leaves_no_tmp(tmp_path):
    target = tmp_path / "deep" / "er" / "file.json"
    write_json_atomic(str(target), {"a": 1, "b": [1, 2]})
    assert json.loads(target.read_text(encoding="utf-8")) == {"a": 1, "b": [1, 2]}
    leftovers = [p for p in target.parent.iterdir() if p.name != "file.json"]
    assert leftovers == []


def test_write_json_atomic_replaces_existing(tmp_path):
    target = tmp_path / "file.json"
    write_json_atomic(str(target), {"v": 1})
    write_json_atomic(str(target), {"v": 2})
    assert json.loads(target.read_text(encoding="utf-8")) == {"v": 2}


def test_git_commit_reads_loose_ref(tmp_path):
    git = tmp_path / ".git"
    (git / "refs" / "heads").mkdir(parents=True)
    (git / "HEAD").write_text("ref: refs/heads/main\n", encoding="utf-8")
    (git / "refs" / "heads" / "main").write_text(SHA + "\n", encoding="utf-8")
    assert git_commit(str(tmp_path)) == SHA


def test_git_commit_falls_back_to_packed_refs(tmp_path):
    git = tmp_path / ".git"
    git.mkdir()
    (git / "HEAD").write_text("ref: refs/heads/main\n", encoding="utf-8")
    (git / "packed-refs").write_text(
        "# pack-refs with: peeled fully-peeled sorted \n"
        f"{SHA2} refs/heads/other\n"
        f"{SHA} refs/heads/main\n"
        f"^{SHA2}\n",
        encoding="utf-8",
    )
    assert git_commit(str(tmp_path)) == SHA


def test_git_commit_detached_head(tmp_path):
    git = tmp_path / ".git"
    git.mkdir()
    (git / "HEAD").write_text(SHA + "\n", encoding="utf-8")
    assert git_commit(str(tmp_path)) == SHA


def test_git_commit_none_without_git(tmp_path):
    assert git_commit(str(tmp_path)) is None
    assert git_commit(str(tmp_path / "missing")) is None


def test_git_commit_none_when_ref_missing(tmp_path):
    git = tmp_path / ".git"
    git.mkdir()
    (git / "HEAD").write_text("ref: refs/heads/main\n", encoding="utf-8")
    assert git_commit(str(tmp_path)) is None


def test_disk_free_gb_is_positive_float(tmp_path):
    free = disk_free_gb(str(tmp_path))
    assert isinstance(free, float)
    assert free > 0


def test_disk_free_gb_bad_path_returns_zero(tmp_path):
    assert disk_free_gb(str(tmp_path / "nope" / "nope")) == 0.0
