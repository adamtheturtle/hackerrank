"""Fixtures for retries tests."""

from dataclasses import dataclass

import pytest


@dataclass
class SleepRecorder:
    """Record requested delays without waiting."""

    delays: list[float]

    def sync(self, delay: float) -> None:
        """Record a synchronous delay."""
        self.delays.append(delay)

    async def async_(self, delay: float) -> None:
        """Record an asynchronous delay."""
        self.sync(delay=delay)


@pytest.fixture(name="sleeps")
def fixture_sleeps() -> SleepRecorder:
    """Return a recorder scoped to the current test."""
    return SleepRecorder(delays=[])
