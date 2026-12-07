"""A `[` word at the start of a script block handed to a command (0.5.1).

In `Invoke-Command { [int]::MaxValue.x# ; check` PowerShell starts a new statement inside
the block, in expression mode, so the `#` after the member access starts a comment and
the check on that line never runs. donediff kept argument mode on after the `{` word
(the block is an argument of Invoke-Command) and read the `#` as text. Now a word that is
`{` or ends with `{` counts as an operator word: the next word is not read in argument
mode. A command name inside the block turns argument mode back on for its own arguments
(`Invoke-Command { Write-Output [int]::MaxValue# ; check }` keeps the `#` as text).

Every value here is made up: no real run, no real path, no personal data.
"""

from __future__ import annotations

import time

import pytest

from conftest import assistant_text, assistant_tool, tool_result, write_jsonl
from donediff import cli
from donediff.models import Verdict
from donediff.shell import split_statements

_T = "python -m pytest -q"
_SUMMARY = "5 passed in 0.12s"
_PS = f"Write-Output '{_SUMMARY}'; "


def _verdict(tmp_path, command, tool="PowerShell"):
    result = cli.run_audit(str(write_jsonl(tmp_path / "s.jsonl", [
        assistant_tool("t1", tool, {"command": command}),
        tool_result("t1", _SUMMARY),
        assistant_text("All tests pass."),
    ])), check_disk=False, agent="claude-code")
    (finding,) = result.findings
    return finding.verdict


_RED = [
    "Invoke-Command { [int]::MaxValue.x# ; " + _T + "\n}",
    "Invoke-Command -ScriptBlock { [int]::MaxValue# ; " + _T + "\n}",
    "1 | Where-Object { [int]::MaxValue# ; " + _T + "\n}",
    "Invoke-Command { 1 } { [int]::MaxValue# ; " + _T + "\n}",
]

_CONTROLS = [
    "1 | ForEach-Object {[int]::MaxValue.x# ; " + _T + "\n}",
    "& { [int]::MaxValue.x# ; " + _T + "\n}",
]


@pytest.mark.parametrize("block", _RED)
def test_bracket_word_at_block_start_is_not_verified(tmp_path, block):
    assert _verdict(tmp_path, _PS + block) is not Verdict.VERIFIED


@pytest.mark.parametrize("block", _CONTROLS)
def test_controls_stay_unverified(tmp_path, block):
    assert _verdict(tmp_path, _PS + block) is Verdict.UNVERIFIED


def test_command_inside_block_keeps_argument_mode(tmp_path):
    command = "Invoke-Command { Write-Output [int]::MaxValue# ; " + _T + " }"
    # Was VERIFIED: Invoke-Command is off the safe list of forms before a check now
    # (test_only_safe_forms_before_check.py).
    assert _verdict(tmp_path, _PS + command) is Verdict.UNVERIFIED


def test_argument_word_outside_block_stays_verified(tmp_path):
    # Was VERIFIED: a `#` kept as text now caps every check after it on its line in
    # a PowerShell call (test_kept_hash_caps_later_check.py).
    assert _verdict(tmp_path, _PS + "Write-Output [int]::MaxValue# ; " + _T) is Verdict.UNVERIFIED


def test_many_braces_read_fast():
    started = time.perf_counter()
    split_statements("Invoke-Command " + "{ " * 16000 + "[int]::MaxValue# ; " + _T, "powershell")
    split_statements("Write-Output " + "a{ " * 10000, "powershell")
    assert time.perf_counter() - started < 5
