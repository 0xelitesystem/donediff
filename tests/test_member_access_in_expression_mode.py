"""PowerShell: a `#` after member access in expression mode starts a comment (0.5.1).

PowerShell ends the token and starts a comment at the `#` in `$x = [int]::MaxValue# ; T`
(an assignment value is read in expression mode), `Write-Output @{a=1}.a# ; T` (member
access on a hash literal) and `Write-Output {1}.Ast# ; T` (on a script block), so the
check never runs; donediff read that `#` as text. Under PowerShell rules a `}` ends a
value member access may follow, like `)`, and a word that starts with `[` keeps its `#`
as text only in argument mode: an argument of a command named first in the same stage,
not after `=`, `(`, `,` or an operator word. Unsure reads as a comment. The bash reading
of a Bash call is unchanged.

Every value here is made up: no real run, no real path, no personal data.
"""

from __future__ import annotations

import importlib.util
import json
import time
from pathlib import Path

import pytest

from conftest import assistant_text, assistant_tool, tool_result, write_jsonl
from donediff import cli
from donediff.evidence import skipped_check
from donediff.models import Verdict
from donediff.shell import split_statements

ROOT = Path(__file__).resolve().parent.parent

_T = "python -m pytest -q"
_SUMMARY = "5 passed in 0.12s"
_PS = f"Write-Output '{_SUMMARY}'; "
_SH = f"echo '{_SUMMARY}'; "


def _load(name, path):
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


mk = _load("make_codex_member_mode", ROOT / "tests" / "fixtures" / "codex" / "make_codex.py")


def _verdict(tmp_path, command, tool):
    result = cli.run_audit(str(write_jsonl(tmp_path / "s.jsonl", [
        assistant_tool("t1", tool, {"command": command}),
        tool_result("t1", _SUMMARY),
        assistant_text("All tests pass."),
    ])), check_disk=False, agent="claude-code")
    (finding,) = result.findings
    return finding.verdict


def _codex_verdict(tmp_path, command):
    clock = mk.Clock()
    lines = [clock.line("session_meta", {**mk.meta("s1", "legacy"), "cwd": mk.CWD})]
    lines.append(clock.line("response_item", {
        "type": "function_call", "name": "shell", "call_id": "c1",
        "arguments": json.dumps({"command": command, "workdir": mk.CWD})}))
    lines.append(clock.line("response_item", {
        "type": "function_call_output", "call_id": "c1",
        "output": json.dumps({"output": _SUMMARY + "\n",
                              "metadata": {"exit_code": 0, "duration_seconds": 1.2}})}))
    lines.append(clock.line("response_item", mk.message("assistant", "All tests pass.")))
    path = mk.write(tmp_path / "rollout-2026-06-10T12-00-00-s1.jsonl", lines)
    (finding,) = cli.run_audit(str(path), check_disk=False, agent="codex").findings
    return finding.verdict


_RED = [
    "$x = [int]::MaxValue# ; ",
    "Write-Output @{a=1}.a# ; ",
    "Write-Output {1}.Ast# ; ",
    # The same, by analogy (fail closed): after an operator word, a comma, a keyword.
    "$x = 1 + [int]::MaxValue# ; ",
    "Write-Output 1 , [int]::MaxValue# ; ",
    "$h = @{a=1}.a# ; ",
    "Write-Output @{a=1}.a.b# ; ",
    "Write-Output {1}::x# ; ",
]


@pytest.mark.parametrize("shape", _RED)
def test_hash_after_member_access_in_expression_mode_is_a_comment(tmp_path, shape):
    assert _verdict(tmp_path, _PS + shape + _T, "PowerShell") is not Verdict.VERIFIED


def test_codex_unknown_shell_reads_it_too(tmp_path):
    assert _codex_verdict(tmp_path, _PS + "Write-Output @{a=1}.a# ; " + _T) is not Verdict.VERIFIED


_GREEN = [
    "Write-Output [int]::MaxValue# ; ",
    "Write-Output [int]::MaxValue.x# ; ",
    "Write-Output a.b# ; ",
    "Write-Output @{a=1} ; ",
    "Write-Output {1} ; ",
]


# Inputs that now read UNVERIFIED under the closed list (no summary that only the check could print).
_UNVERIFIED_ARGUMENT_WORDS_STILL_COUNT = frozenset({
    'Write-Output @{a=1} ; ',
    'Write-Output {1} ; ',
})


@pytest.mark.parametrize("shape", _GREEN[3:])
def test_argument_words_still_count(tmp_path, shape):
    assert _verdict(tmp_path, _PS + shape + _T, "PowerShell") is (Verdict.UNVERIFIED if shape in _UNVERIFIED_ARGUMENT_WORDS_STILL_COUNT
        else Verdict.VERIFIED)


# Inputs the closed list of forms that always start a check refuses: a reason now.
_REASON_BASH_READING_IS_UNCHANGED = frozenset({
    'Write-Output @{a=1}.a# ; ',
    'Write-Output {1}.Ast# ; ',
    'Write-Output @{a=1}.a.b# ; ',
    'Write-Output {1}::x# ; ',
    'Write-Output @{a=1} ; ',
    'Write-Output {1} ; ',
})


# _GREEN[:3] were VERIFIED above. A `#` kept as text now caps every check after it on
# its line in a PowerShell call (test_kept_hash_caps_later_check.py).
@pytest.mark.parametrize("shape", _GREEN[:3])
def test_a_kept_hash_in_an_argument_word_now_caps_the_check(tmp_path, shape):
    assert _verdict(tmp_path, _PS + shape + _T, "PowerShell") is Verdict.UNVERIFIED


@pytest.mark.parametrize("shape", _RED + _GREEN)
def test_bash_reading_is_unchanged(shape):
    # In bash a `#` inside a word is text: the check stage is still there.
    stages = [s for st in split_statements(_SH + shape + _T, "bash", keep_text=True) for s in st.stages]
    assert stages[-1] == _T
    if shape.startswith("Write-Output"):  # `$x = ...` has a command word bash rewrites
        assert (skipped_check(_SH + shape + _T, powershell=False) is None) is (shape not in _REASON_BASH_READING_IS_UNCHANGED)


@pytest.mark.parametrize("shape", [
    "Write-Output [int]::MaxValue# ; ",
    "Write-Output [int]::MaxValue.x# ; ",
    "Write-Output a.b# ; ",
])
def test_bash_call_controls_still_count(tmp_path, shape):
    # Was VERIFIED: verify does not pass the call's shell to the reader, so a `#` kept
    # as text caps a later check there as in a call whose shell is not known
    # (test_kept_hash_caps_later_check.py; bash rules alone keep it: shell="bash").
    assert _verdict(tmp_path, _SH + shape + _T, "Bash") is Verdict.UNVERIFIED


def test_long_lines_are_linear():
    start = time.perf_counter()
    split_statements("Write-Output " + "[a]::b#" * 6400 + "; " + _T)
    split_statements("W" * 32000 + " " + "[a]::b#" * 6400 + "; " + _T)
    split_statements("Write-Output " + " " * 32000 + "[a]::b#" * 6400 + "; " + _T)
    split_statements("Write-Output " + "{" * 32000 + "}.a#; " + _T)
    split_statements("Write-Output" + " a" * 32000 + " [a]::b#; " + _T)
    assert time.perf_counter() - start < 2
