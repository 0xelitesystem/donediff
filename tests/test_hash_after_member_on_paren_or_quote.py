"""PowerShell: a `#` after member access on a `)` or a closing quote starts a comment (0.5.1).

PowerShell ends the token and starts a comment at the `#` in `Write-Output $(1).c# ; T`,
`(1).c# ; T`, `@(1).Count# ; T`, `'x'.Length# ; T`, `"x".Length# ; T` and `x(1).c# ; T`,
so the check never runs; donediff read that `#` as text. Under PowerShell rules, when the
walk back over member parts (`.name`, `?.name`, `::name`) ends at a `)` or a closing quote
the `#` starts a comment; a walk that ends at `]` fails closed the same way, unless the
word starts with that bracket (`[int]::MaxValue#` stays text). The bash reading of a Bash
call is unchanged; finding the check, which does not know the shell, fails closed.

Every value here is made up: no real run, no real path, no personal data.
"""

from __future__ import annotations

import pytest

from conftest import assistant_text, assistant_tool, no_check_shape, tool_result, write_jsonl
from donediff import cli
from donediff.evidence import skipped_check
from donediff.models import Verdict

_T = "python -m pytest -q"
_SUMMARY = "5 passed in 0.12s"
_PS = f"Write-Output '{_SUMMARY}'; "
_SH = f"echo '{_SUMMARY}'; "

_SHAPES = [
    "Write-Output $(1).c# ; ",
    "(1).c# ; ",
    "Write-Output (1).c# ; ",
    "Write-Output @(1).Count# ; ",
    "Write-Output 'x'.Length# ; ",
    "Write-Output \"x\".Length# ; ",
    "Write-Output x(1).c# ; ",
    "Write-Output $(1)?.c# ; ",
    "Write-Output (1)::c# ; ",
    "Write-Output $a[0].b# ; ",
]


def _verdict(tmp_path, command, tool):
    result = cli.run_audit(str(write_jsonl(tmp_path / "s.jsonl", [
        assistant_tool("t1", tool, {"command": command}),
        tool_result("t1", _SUMMARY),
        assistant_text("All tests pass."),
    ])), check_disk=False, agent="claude-code")
    (finding,) = result.findings
    return finding.verdict


@pytest.mark.parametrize("shape", _SHAPES)
def test_hash_after_member_access_on_paren_or_quote_is_a_comment(tmp_path, shape):
    assert _verdict(tmp_path, _PS + shape + _T, "PowerShell") is not Verdict.VERIFIED


_GREEN = [
    "python -m pytest -q -k a#b",                                  # K11
]


@pytest.mark.parametrize("command", _GREEN)
def test_text_hashes_are_no_check_shape(tmp_path, command):
    # 0.6.0 (R1), expectation change: a `#` outside quotes is no check shape: UNVERIFIED.
    assert no_check_shape(command, "PowerShell")
    assert _verdict(tmp_path, command, "PowerShell") is Verdict.UNVERIFIED


# Inputs the closed list of forms that always start a check refuses: a reason now.
_REASON_BASH_READING_IS_UNCHANGED = frozenset({
    'Write-Output $(1).c# ; ',
    '(1).c# ; ',
    'Write-Output (1).c# ; ',
    'Write-Output @(1).Count# ; ',
    'Write-Output x(1).c# ; ',
    'Write-Output $(1)?.c# ; ',
    'Write-Output (1)::c# ; ',
})


# Were in _GREEN (VERIFIED). A `#` kept as text now caps every check after it on its
# line in a PowerShell call (test_kept_hash_caps_later_check.py).
_CAPPED = [
    _PS + "Write-Output a.b# ; " + _T,
    _PS + "Write-Output [int]::MaxValue# ; " + _T,
    _PS + "Write-Output 'S' $?#; " + _T,                          # K10
    _PS + "Write-Output 5passed#; " + _T,                         # K12
]


@pytest.mark.parametrize("command", _CAPPED)
def test_text_hashes_before_the_check_now_cap_it(tmp_path, command):
    assert _verdict(tmp_path, command, "PowerShell") is Verdict.UNVERIFIED


@pytest.mark.parametrize("shape", _SHAPES)
def test_bash_reading_is_unchanged(shape):
    # The bash reading (exit words, rewritten words, loops) still reads the `#` as text,
    # so it sees the check run plainly.
    assert (skipped_check(_SH + shape + _T, powershell=False) is None) is (shape not in _REASON_BASH_READING_IS_UNCHANGED)


@pytest.mark.parametrize("shape", _SHAPES)
def test_bash_call_fails_closed_on_finding_the_check(tmp_path, shape):
    # Finding the check does not know the call's shell and reads PowerShell's comment
    # starts (fail closed), so in a Bash call these shapes read UNVERIFIED (before this
    # change all but `(1).c#` read VERIFIED): the safe direction.
    assert _verdict(tmp_path, _SH + shape + _T, "Bash") is Verdict.UNVERIFIED
