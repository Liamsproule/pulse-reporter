"""Shared fixtures for the reporter's tests."""

from __future__ import annotations

from datetime import datetime
from zoneinfo import ZoneInfo

import pytest

from pulse_reporter.testing import FakeRelay

FIXED = datetime(2026, 9, 6, 20, 20, 0, tzinfo=ZoneInfo("Europe/Berlin"))


@pytest.fixture
def relay():
    with FakeRelay() as fake:
        yield fake


@pytest.fixture
def log_lines():
    return []


@pytest.fixture
def fixed_clock():
    return lambda: FIXED
