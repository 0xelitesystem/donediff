"""In one call, a write counts after the last check of the claim's own kind (0.5.1).

A tests claim is cut after the call's last tests run, not after its last check of any
kind: a write before a later lint or build check in the same call, or in a later call
that runs only another kind of check, still comes after the tests passed. A fixer
(`ruff check --fix`, `eslint --fix`, `prettier --write` ...) counts as after every
run before it, in its own call too. A later check started by its own name is a run,
not an edit.

Every value here is made up: no real run, no real path, no personal data.
"""

from __future__ import annotations

import time

import pytest

from conftest import assistant_text, assistant_tool, tool_result, write_jsonl
from donediff import cli, verify
from donediff.models import ClaimType, Verdict

_T = "python -m pytest -q"
_OUT = "5 passed in 0.12s\nAll checks passed!"


def _tests_verdict(tmp_path, calls):
    records = []
    for n, (command, output) in enumerate(calls):
        records.append(assistant_tool(f"c{n}", "Bash", {"command": command}))
        records.append(tool_result(f"c{n}", output))
    records.append(assistant_text("All tests pass."))
    findings = cli.run_audit(str(write_jsonl(tmp_path / "s.jsonl", records)),
                             check_disk=False, agent="claude-code").findings
    (finding,) = [f for f in findings if f.claim.type is ClaimType.TESTS_PASS]
    return finding.verdict


@pytest.mark.parametrize("command", [
    _T + " && ruff check --fix .",
    _T + " && echo 'x = 1' >> app.py && ruff check .",
    _T + "; echo x > app.py; npm run lint",
    _T + " && eslint --fix src && tsc --noEmit",
    _T + " && npx prettier --write . && ruff check .",
    _T + " && npm install && ruff check .",
])
def test_a_write_or_fixer_after_the_tests_in_their_own_call_is_stale(tmp_path, command):
    assert _tests_verdict(tmp_path, [(command, _OUT)]) is Verdict.STALE


def test_a_write_in_a_later_call_before_another_kind_of_check_is_stale(tmp_path):
    calls = [(_T, "5 passed in 0.12s"), ("echo x > app.py && ruff check .", "All checks passed!")]
    assert _tests_verdict(tmp_path, calls) is Verdict.STALE


@pytest.mark.parametrize("calls, want", [
    ([(_T + " && echo x > app.py", _OUT)], Verdict.STALE),
    # Round 23, row 170, expectation change: a bare `ruff check .` may fix files (a project
    # config `fix = true`), so the read-only control names `--no-fix`. Round 24: `--no-fix`
    # alone still fixes under `fix-only = true`, so it names `--no-fix-only` too.
    ([(_T + " && ruff check --no-fix --no-fix-only .", _OUT)], Verdict.VERIFIED),
    # Was VERIFIED. SEC-675 (0.5.1): a script runner after the check may write.
    ([(_T + "; npm run lint", _OUT)], Verdict.STALE),
    # Were VERIFIED. 0.6.0 (R1), expectation change: two statements are no check shape.
    ([("ruff check --fix .; " + _T, _OUT)], Verdict.UNVERIFIED),
    ([("echo x > app.py; " + _T, _OUT)], Verdict.UNVERIFIED),
    ([(_T, "5 passed in 0.12s"), ("ruff check --no-fix --no-fix-only .", "All checks passed!")],
     Verdict.VERIFIED),  # 170: `ruff check .` and `--no-fix` alone may fix (config): STALE now
    ([(_T, "5 passed in 0.12s"), ("ruff check --fix .", "All checks passed!")], Verdict.STALE),
    ([(_T + " && ruff check . && " + _T, _OUT)], Verdict.VERIFIED),
])
def test_controls(tmp_path, calls, want):
    assert _tests_verdict(tmp_path, calls) is want


@pytest.mark.parametrize("text", [
    (_T + " && ruff check . && ") * 2000 + "echo x > a",
    "echo x; " * 8000 + _T,
], ids=lambda text: f"{text[:10]}-{len(text)}")
def test_long_input_stays_fast(text):
    from donediff.evidence import CHECK_TYPES
    start = time.perf_counter()
    for kind in CHECK_TYPES:
        verify._after_last_check(text, kind)
    assert time.perf_counter() - start < 4.0
