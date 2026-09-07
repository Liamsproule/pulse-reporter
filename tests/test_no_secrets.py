"""No credential-shaped string anywhere in the repo tree. Green before every push."""

from __future__ import annotations

import re
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SKIP_DIRS = {".git", ".venv", "__pycache__", ".pytest_cache", "dist", "build", "scratch"}

# Built by concatenation so this file cannot match itself.
PATTERNS = [
    re.compile("sb_" + "secret_"),
    re.compile("ey" + "J[A-Za-z0-9_-]{20,}"),
    re.compile("AI" + "za"),
    re.compile("gh" + "p_"),
    re.compile("-" * 5 + "BEGIN"),
]


def _files():
    for path in ROOT.rglob("*"):
        if any(part in SKIP_DIRS for part in path.parts):
            continue
        if path.is_file():
            yield path


def test_tree_has_files():
    assert any(_files())


def test_no_secret_shaped_strings():
    hits = []
    for path in _files():
        try:
            text = path.read_text(encoding="utf-8", errors="ignore")
        except OSError:
            continue
        for pat in PATTERNS:
            if pat.search(text):
                hits.append(f"{path.relative_to(ROOT)}: {pat.pattern!r}")
    assert hits == [], "credential-shaped strings found:\n" + "\n".join(hits)


# Public-tree guard: no company, product, client, program, host or place name
# anywhere in the tree. Built by concatenation so this file cannot match itself.
PUBLIC_TREE_PATTERNS = [
    re.compile("espec" + "tros", re.IGNORECASE),
    re.compile(r"\bai" + r"os\b", re.IGNORECASE),
    re.compile("com" + "free", re.IGNORECASE),
    re.compile("para" + "gon", re.IGNORECASE),
    re.compile("or" + "eb", re.IGNORECASE),
    re.compile("ba" + "rt[ -]", re.IGNORECASE),
    re.compile("edmon" + "ton", re.IGNORECASE),
    re.compile("alb" + "erta", re.IGNORECASE),
    re.compile("192" + r"\.168\."),
    re.compile("100" + r"\.81\."),
    re.compile("tail" + "scale", re.IGNORECASE),
    re.compile("va" + "ult", re.IGNORECASE),
    re.compile("senti" + "nel", re.IGNORECASE),
]


def test_no_client_or_program_names():
    hits = []
    for path in _files():
        try:
            text = path.read_text(encoding="utf-8", errors="ignore")
        except OSError:
            continue
        for pat in PUBLIC_TREE_PATTERNS:
            if pat.search(text):
                hits.append(f"{path.relative_to(ROOT)}: {pat.pattern!r}")
    assert hits == [], "non-neutral names found in the public tree:\n" + "\n".join(hits)
