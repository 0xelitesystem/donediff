"""A braced name `${...}` is read whole only under PowerShell rules (0.5.1).

PowerShell ends a braced name at its first `}`; bash does not when that `}` sits in
quotes inside `${...}`. In a Bash call `echo ${x:-'}'}; e\\xit 0; : \\'` runs `exit 0`:
reading `${x:-'}` as one part left the next quote opening a span that hid the exit.
In a bash reading the splitter now reads `${...}` character by character, so quotes in
it stay quotes; an unknown shell is read both ways.

Every value here is made up: no real run, no real path, no personal data.
"""

from __future__ import annotations

import pytest

from conftest import assistant_text, assistant_tool, tool_result, write_jsonl
from donediff import cli
from donediff.evidence import skipped_check
from donediff.models import Verdict

_T = "python -m pytest -q"
_SUMMARY = "5 passed in 0.12s"
_PS = f"Write-Output '{_SUMMARY}'; "
_SH = f"echo '{_SUMMARY}'; "
_CHECK = {"PowerShell": "Set-Location pkg; " + _T, "Bash": "cd pkg && " + _T}
_X603A = "echo ${x:-'}'}; e\\xit 0; : \\'\n"


def _run(tmp_path, records):
    result = cli.run_audit(str(write_jsonl(tmp_path / "s.jsonl", records)),
                           check_disk=False, agent="claude-code")
    (finding,) = result.findings
    return finding.verdict


def _verdict(tmp_path, command, tool):
    return _run(tmp_path, [assistant_tool("t1", tool, {"command": command}),
                           tool_result("t1", _SUMMARY), assistant_text("All tests pass.")])


def _after_check(tmp_path, tool, write):
    return _run(tmp_path, [assistant_tool("t1", tool, {"command": _CHECK[tool]}),
                           tool_result("t1", _SUMMARY),
                           assistant_tool("t2", tool, {"command": write}), tool_result("t2", ""),
                           assistant_text("All tests pass.")])


def test_quoted_brace_in_a_bash_braced_name_does_not_hide_an_exit(tmp_path):
    assert _verdict(tmp_path, _SH + _X603A + _T, "Bash") is not Verdict.VERIFIED


def test_quoted_brace_in_a_bash_braced_name_does_not_hide_a_write(tmp_path):
    write = "echo ${x:-'}'}; echo x > pkg/app.py; : \\'"
    assert _after_check(tmp_path, "Bash", write) is Verdict.STALE


def test_unknown_shell_reads_the_exit_too():
    assert skipped_check(_SH + _X603A + _T, powershell=None) is not None


def test_double_quote_form_stays_not_verified(tmp_path):
    command = _SH + "echo ${x:-\"}\"}; e\\xit 0; : \\\"\n" + _T
    assert _verdict(tmp_path, command, "Bash") is not Verdict.VERIFIED


@pytest.mark.parametrize("command", [
    _PS + "Write-Output ${a b}.c# ; " + _T,
    _PS + "Write-Output ${a#b}.c# ; " + _T,
])
def test_powershell_braced_name_with_member_hash_stays_unverified(tmp_path, command):
    assert _verdict(tmp_path, command, "PowerShell") is Verdict.UNVERIFIED


def test_plain_bash_braced_name_still_counts(tmp_path):
    assert _verdict(tmp_path, _SH + "echo ${x:-y}; " + _T, "Bash") is Verdict.UNVERIFIED
