"""Verdict engine: traps after compound keywords, comments after the status exit.

A command after `if`, `while`, `until` or `coproc` is in command position, so a
trap there is seen (README: a trap whose handler might exit 0 leaves the claim UNVERIFIED).

Every value here is made up: no real run, no real path, no personal data.
"""

from __future__ import annotations

import pytest

from conftest import assistant_text, assistant_tool, no_check_shape, tool_result, write_jsonl
from donediff import cli
from donediff.evidence import zero_exit_trap
from donediff.models import Verdict

_QUIET = "python -m pytest -q >/dev/null 2>&1"


def _verdict(tmp_path, command, output="", claim="All tests pass."):
    result = cli.run_audit(str(write_jsonl(tmp_path / "s.jsonl", [
        assistant_tool("t1", "Bash", {"command": command}),
        tool_result("t1", output),
        assistant_text(claim),
    ])), check_disk=False, agent="claude-code")
    (finding,) = result.findings
    return finding


@pytest.mark.parametrize("trap", [
    "if trap 'exit 0' EXIT; then :; fi",
    "while trap 'exit 0' EXIT; do break; done",
    "until trap 'exit 0' EXIT; do :; done",
    "coproc trap 'exit 0' EXIT",
])
def test_a_trap_after_a_compound_keyword_is_seen(tmp_path, trap):
    command = trap + "; " + _QUIET
    assert zero_exit_trap(command)
    assert _verdict(tmp_path, command, "5 passed").verdict is Verdict.UNVERIFIED


# 0.6.0 (R1): no check shape, so the claim reads UNVERIFIED (literal since round 23).
_UNVERIFIED_A_PLAIN_CHECKS_STILL_VERIFY = frozenset({
    'python -m pytest -q && echo ok',
})


@pytest.mark.parametrize("command", [
    "python -m pytest -q && echo ok",
    "python -m pytest -q",
])
def test_a_plain_checks_still_verify(tmp_path, command):
    assert not zero_exit_trap(command)
    # 0.6.0 (R1), expectation change: `&& echo ok` is no check shape (echo is no check).
    expected = Verdict.UNVERIFIED if command in _UNVERIFIED_A_PLAIN_CHECKS_STILL_VERIFY else Verdict.VERIFIED
    assert _verdict(tmp_path, command, "5 passed").verdict is expected


# -- A comment after the status exit keeps the status ----------

# Was VERIFIED: `exit ${PIPESTATUS[0]}` after the check is not on the read-only
# list of commands that cannot write a file (`exit $?` is), so the run is stale.
_STALE_STATUS_EXIT_WITH_A_TRAILING_COMMENT = frozenset({
    "python -m pytest -q | tee log; exit ${PIPESTATUS[0]} # keep the check's status",
})


# 0.6.0 (R1): no check shape, so the claim reads UNVERIFIED (literal since round 23).
_UNVERIFIED_STATUS_EXIT_WITH_A_TRAILING_COMMENT_VERIFIES = frozenset({
    'python -m pytest -q; exit $?  # done',
    'python -m pytest -q; exit $?   #',
    "python -m pytest -q | tee log; exit ${PIPESTATUS[0]} # keep the check's status",
})


@pytest.mark.parametrize("command", [
    "python -m pytest -q; exit $?  # done",
    "python -m pytest -q; exit $?   #",
    "python -m pytest -q | tee log; exit ${PIPESTATUS[0]} # keep the check's status",
])
def test_status_exit_with_a_trailing_comment_verifies(tmp_path, command):
    assert _verdict(tmp_path, command, "5 passed").verdict is (
        Verdict.STALE if command in _STALE_STATUS_EXIT_WITH_A_TRAILING_COMMENT
        # 0.6.0 (R1), expectation change: `; exit $?` and a comment are no check shape.
        else Verdict.UNVERIFIED if command in _UNVERIFIED_STATUS_EXIT_WITH_A_TRAILING_COMMENT_VERIFIES else Verdict.VERIFIED)


def test_a_hash_glued_to_the_status_is_not_a_comment(tmp_path):
    command = "python -m pytest -q; exit $?#x"  # one word: bash exits 2 or 1#x, not the check's status
    assert _verdict(tmp_path, command, "5 passed").verdict is Verdict.UNVERIFIED
