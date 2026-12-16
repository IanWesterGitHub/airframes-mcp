"""Reports why the live tests failed; live.yml reads the "live-check-cause:" line."""

from __future__ import annotations

import pytest

from .patient import run

_gave_up_before = pytest.StashKey[int]()


def pytest_runtest_setup(item):
    item.stash[_gave_up_before] = len(run.gave_up)


@pytest.hookimpl(wrapper=True)
def pytest_runtest_makereport(item, call):
    report = yield
    if report.failed:
        run.record_failure(item.name, len(run.gave_up) > item.stash.get(_gave_up_before, 0))
    return report


def pytest_terminal_summary(terminalreporter):
    if run.recovered:
        terminalreporter.write_line(f"Timed out, then worked on a retry: {', '.join(run.recovered)}")
    if run.gave_up:
        terminalreporter.write_line(f"Kept timing out: {', '.join(run.gave_up)}")
    if run.cause:
        terminalreporter.write_line(f"live-check-cause: {run.cause}")
