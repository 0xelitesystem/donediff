"""On GitHub's shared machines a missed bound on how much longer a larger input takes is listed by name and is not red (conftest.py).
Nothing else is let through."""
from __future__ import annotations

from types import SimpleNamespace

import pytest

from conftest import missed_ratio, pytest_runtest_makereport

MISSED = "two times the input took 2.41 times as long"


@pytest.mark.parametrize("error,missed", [
    (AssertionError(f"{MISSED}\nassert 2.41 < 2.2"), True),
    (AssertionError("1000 names took 2.30 times as long as 500"), True),
    (AssertionError("eight times the words took 14.1 times as long"), True),
    (AssertionError("assert 'STALE' == 'VERIFIED'"), False),
    (AssertionError("the audit took 3.1 s"), False),
    (AssertionError(f"assert 'STALE' == 'VERIFIED'\n{MISSED}"), False),
    (AssertionError(""), False),
    (RecursionError(MISSED), False),
])
def test_only_a_missed_ratio_is_let_through(error, missed):
    assert bool(missed_ratio(error)) is missed


@pytest.mark.parametrize("where,when,error,red", [
    ("true", "call", AssertionError(MISSED), False),
    ("true", "call", AssertionError("assert 1 == 2"), True),
    ("true", "setup", AssertionError(MISSED), True),
    (None, "call", AssertionError(MISSED), True),
])
def test_it_is_red_everywhere_but_on_a_shared_machine(monkeypatch, where, when, error, red):
    monkeypatch.delenv("GITHUB_ACTIONS", raising=False)
    if where:
        monkeypatch.setenv("GITHUB_ACTIONS", where)
    report = SimpleNamespace(when=when, failed=True, outcome="failed")
    hook = pytest_runtest_makereport(None, SimpleNamespace(excinfo=SimpleNamespace(value=error)))
    next(hook)
    with pytest.raises(StopIteration) as end:
        hook.send(report)
    assert end.value.value is report
    assert (report.outcome == "failed") is red
    assert red or report.wasxfail.endswith(MISSED)
