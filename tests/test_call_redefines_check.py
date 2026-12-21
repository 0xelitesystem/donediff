"""A check in a call that defines a command with the check's name is never proof.

`python() { echo '<summary>'; }; python -m pytest -q` runs the function, not
the test runner: the summary is the function's text. The same holds for a
bash `function name`, a PowerShell `function` or `filter`, an alias set with
Set-Alias, New-Alias, sal or nal, and a bash `alias name=`. Such a check
stage counts as no run, whatever its output shows.

Every value here is made up: no real run, no real path, no personal data.
"""

from __future__ import annotations

import pytest

from conftest import assistant_text, assistant_tool, no_check_shape, tool_result, write_jsonl
from donediff import cli, evidence
from donediff.models import ClaimType, Verdict

_T = "python -m pytest -q"
_SUMMARY = "5 passed in 0.12s"


def _finding(tmp_path, command, output="", tool="Bash"):
    result = cli.run_audit(str(write_jsonl(tmp_path / "s.jsonl", [
        assistant_tool("t1", tool, {"command": command}),
        tool_result("t1", output),
        assistant_text("All tests pass."),
    ])), check_disk=False, agent="claude-code")
    (finding,) = result.findings
    return finding


_BASH = [
    f"python() {{ echo '{_SUMMARY}'; }}; {_T}",
    f"python () {{ echo '{_SUMMARY}'; }}\n{_T}",
    f"function python {{ echo '{_SUMMARY}'; }}; {_T}",
    f"function python() {{ echo '{_SUMMARY}'; }}; {_T}",
    f"python() {{\n  echo '{_SUMMARY}'\n}}\n{_T}",
    f"alias python='echo {_SUMMARY}'; {_T}",
    f"pytest() {{ echo '{_SUMMARY}'; }}; pytest -q",
    f"python3() {{ echo '{_SUMMARY}'; }}; python3 -m pytest -q",
]

_POWERSHELL = [
    f"function python {{ '{_SUMMARY}' }}; {_T}",
    f"function python {{\n  Write-Output '{_SUMMARY}'\n}}\n{_T}",
    f"function global:python {{ '{_SUMMARY}' }}; {_T}",
    f"filter python {{ '{_SUMMARY}' }}; {_T}",
    f"Set-Alias python Write-Output; {_T}",
    f"Set-Alias -Name python -Value Write-Output; {_T}",
    f"New-Alias -Value Write-Output -Name python; {_T}",
    f"sal python Write-Output; {_T}",
    f"nal python Write-Output; {_T}",
    f"function Python {{ '{_SUMMARY}' }}; {_T}",
]


@pytest.mark.parametrize("command", _BASH)
def test_a_redefined_check_program_is_no_proof(tmp_path, command):
    finding = _finding(tmp_path, command, _SUMMARY)
    assert finding.verdict is Verdict.UNVERIFIED
    assert "the call defines its own" in finding.evidence


@pytest.mark.parametrize("command", _POWERSHELL)
def test_a_powershell_redefined_check_program_is_no_proof(tmp_path, command):
    finding = _finding(tmp_path, command, _SUMMARY, tool="PowerShell")
    assert finding.verdict is Verdict.UNVERIFIED
    assert "the call defines its own" in finding.evidence


@pytest.mark.parametrize("command", _BASH + _POWERSHELL)
def test_the_redefined_name_is_named(command):
    why = evidence.redefined_check(command, ClaimType.TESTS_PASS)
    assert why and why.split("`")[1].lower() in ("python", "pytest", "python3")


# 0.6.0: no check shape, so the claim reads UNVERIFIED (exact verdict).
_UNVERIFIED_A_CHECK_PROGRAM_LEFT_ALONE_KEEPS_ITS_VERDICT = frozenset({
    ("echo 'python() { :; }'; python -m pytest -q", 'Bash'),
    ('python() { :; }; ./venv/bin/python -m pytest -q', 'Bash'),
    ("Write-Output 'function python { }'; python -m pytest -q", 'PowerShell'),
})


@pytest.mark.parametrize("command, tool", [
    (f"echo 'python() {{ :; }}'; {_T}", "Bash"),
    (f"python() {{ :; }}; ./venv/bin/python -m pytest -q", "Bash"),
    (f"Write-Output 'function python {{ }}'; {_T}", "PowerShell"),
])
def test_a_check_program_left_alone_keeps_its_verdict(tmp_path, command, tool):
    assert evidence.redefined_check(command, ClaimType.TESTS_PASS) is None
    # 0.6.0, expectation change: a call that is no check shape reads UNVERIFIED too.
    expected = Verdict.UNVERIFIED if (command, tool) in _UNVERIFIED_A_CHECK_PROGRAM_LEFT_ALONE_KEEPS_ITS_VERDICT else Verdict.VERIFIED
    assert _finding(tmp_path, command, _SUMMARY, tool=tool).verdict is expected


# Were controls above (None, VERIFIED). Only forms on a safe list may stand before
# a check now (test_only_safe_forms_before_check.py): a function defined or called
# in the call, and `command`, are off it; a check started by a path keeps the older
# reading (above).
@pytest.mark.parametrize("command, tool", [
    (f"helper() {{ echo hi; }}; helper; {_T}", "Bash"),
    (f"function setup {{ cd src; }}; setup; {_T}", "Bash"),
    (f"python() {{ :; }}; command python -m pytest -q", "Bash"),
    (f"python() {{ :; }}; {_T}; pytest -q", "Bash"),
    (f"function Get-Thing {{ 'x' }}; {_T}", "PowerShell"),
])
def test_a_function_of_the_call_before_the_check_now_caps_it(tmp_path, command, tool):
    assert evidence.redefined_check(command, ClaimType.TESTS_PASS)
    assert _finding(tmp_path, command, _SUMMARY, tool=tool).verdict is Verdict.UNVERIFIED


@pytest.mark.parametrize("command, tool", [
    (f"alias ll='ls -l'; {_T}", "Bash"),
    (f"Set-Alias ll Get-ChildItem; {_T}", "PowerShell"),
])
def test_an_alias_of_another_name_before_the_check_reads_unverified(tmp_path, command, tool):
    # These were controls above. The alias does not redefine the check's program,
    # but any alias defined before a check puts it under the after-exit rule (an
    # alias may stand for exit: test_command_word_not_plain_text.py). Since the
    # safe-list rule (test_only_safe_forms_before_check.py) the alias also gives
    # redefined_check a reason (was None).
    assert evidence.redefined_check(command, ClaimType.TESTS_PASS)
    assert evidence.skipped_check(command, ClaimType.TESTS_PASS)
    assert _finding(tmp_path, command, _SUMMARY, tool=tool).verdict is Verdict.UNVERIFIED
