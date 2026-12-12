"""Still more ways a call replaces the check's program (0.5.1).

PowerShell: a scope prefix on the function: drive (`function:global:python`), a
function renamed or copied into the name (`Rename-Item function:f python`,
`Copy-Item function:f function:python`), a command lookup hook
(`$ExecutionContext.InvokeCommand.PreCommandLookupAction = {...}`), and PATH set
through env: with the flags in any order. Bash: PATH written by `printf -v` or
`read`, a `BASH_CMDS[python]=` entry, a function defined inside eval text. Both:
an interpreter's module search variable (PYTHONPATH, NODE_OPTIONS ...) set before
or as a prefix of a check that interpreter runs. Such a check is no proof
whatever the output shows; `python -m pytest` stays (since 0.5.1, SEC-671 B, a
prefix such as `FOO=1 python -m pytest` caps unless FOO is on the allow list).

Every value here is made up: no real run, no real path, no personal data.
"""

from __future__ import annotations

import time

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


_PS = [
    f"Set-Item function:global:python {{ '{_SUMMARY}' }}; {_T}",                     # H1
    f"${{function:global:python}} = {{ '{_SUMMARY}' }}; {_T}",                        # H2
    f"function f {{ '{_SUMMARY}' }}; Rename-Item function:f python; {_T}",          # H3
    f"function f {{ '{_SUMMARY}' }}; Copy-Item function:f function:python; {_T}",   # H4
    f"$ExecutionContext.InvokeCommand.PreCommandLookupAction = {{ param($n, $e) }}; {_T}",  # H5
    f"Set-Item -Value b -Path env:PATH; {_T}",                                     # H7
    f"Set-Item function:script:python {{ '{_SUMMARY}' }}; {_T}",
    f"New-Item -Path function:private:python -Value {{ '{_SUMMARY}' }}; {_T}",
    f"function f {{ '{_SUMMARY}' }}; rni function:f -NewName python; {_T}",
    f"function f {{ '{_SUMMARY}' }}; cpi function:f function:global:python; {_T}",
    f"function f {{ '{_SUMMARY}' }}; Move-Item function:f function:python; {_T}",
    f"$ExecutionContext.SessionState.InvokeCommand.CommandNotFoundAction = {{ }}; {_T}",
    f"$ExecutionContext.InvokeCommand.PostCommandLookupAction = {{ }}; {_T}",
    f"New-Item -Value b -Path env:\\PATH -Force; {_T}",
    f"Set-Content -Value b -Path env:PATH; {_T}",
    f"$env:PYTHONPATH = 'b'; {_T}",                                                  # H13
    f"iex 'function python {{ \"{_SUMMARY}\" }}'; {_T}",
]

_BASH = [
    f"printf -v PATH '%s' b; {_T}",                                                  # H8
    f"read -r PATH <<< b; {_T}",                                                     # H9
    f"BASH_CMDS[python]=./b/python; {_T}",                                            # H10
    f"eval 'python() {{ echo \"{_SUMMARY}\"; }}'; {_T}",                              # H11
    f"PYTHONPATH=b {_T}",                                                             # H12
    f"export PYTHONPATH=b; {_T}",
    f"PYTHONHOME=b {_T}",
    f"typeset PATH=b; {_T}",
    f"printf -vPATH '%s' b; {_T}",
    f"read PATH < f; {_T}",
    f"NODE_OPTIONS='--require ./b.js' npx jest",
    f"export RUBYOPT=-rb; rspec",
]


@pytest.mark.parametrize("command", _PS)
def test_a_powershell_call_that_swaps_the_check_program_is_no_proof(tmp_path, command):
    finding = _finding(tmp_path, command, _SUMMARY, tool="PowerShell")
    assert finding.verdict is not Verdict.VERIFIED


@pytest.mark.parametrize("command", _BASH)
def test_a_bash_call_that_swaps_the_check_program_is_no_proof(tmp_path, command):
    assert _finding(tmp_path, command, _SUMMARY).verdict is not Verdict.VERIFIED


@pytest.mark.parametrize("command", _PS + _BASH)
def test_the_swap_is_seen(command):
    assert evidence.redefined_check(command)


# 0.6.0 (R1): no check shape, so the claim reads UNVERIFIED (literal since round 23).
_UNVERIFIED_A_CHECK_PROGRAM_LEFT_ALONE_KEEPS_ITS_VERDICT = frozenset({
    ('Get-Item function:global:python; python -m pytest -q', 'PowerShell'),
    ('Copy-Item a.txt b.txt; python -m pytest -q', 'PowerShell'),
    ("echo 'python() { x; }'; python -m pytest -q", 'Bash'),
})


@pytest.mark.parametrize("command, tool", [
    (_T, "Bash"),
    (_T, "PowerShell"),
    (f"Get-Item function:global:python; {_T}", "PowerShell"),
    (f"Copy-Item a.txt b.txt; {_T}", "PowerShell"),
    # `eval 'echo hi'; ...` moved to test_rewritten_word_more_positions.py: any word
    # that is not plain text in an eval stage now counts (UNVERIFIED, safe direction).
    (f"echo 'python() {{ x; }}'; {_T}", "Bash"),
])
def test_a_check_program_left_alone_keeps_its_verdict(tmp_path, command, tool):
    assert evidence.redefined_check(command) is None
    # 0.6.0 (R1), expectation change: a call that is no check shape reads UNVERIFIED too.
    expected = Verdict.UNVERIFIED if (command, tool) in _UNVERIFIED_A_CHECK_PROGRAM_LEFT_ALONE_KEEPS_ITS_VERDICT else Verdict.VERIFIED
    assert _finding(tmp_path, command, tool=tool).verdict is expected


# Were in the list above (None, VERIFIED). SEC-671 B (0.5.1): a prefix and a
# PowerShell $env: write hand FOO to the check's program; FOO is off the allow list.
@pytest.mark.parametrize("command, tool", [
    (f"FOO=1 {_T}", "Bash"),
    (f"$env:FOO = '1'; {_T}", "PowerShell"),
])
def test_a_handed_name_off_the_allow_list_now_caps(tmp_path, command, tool):
    assert evidence.redefined_check(command)
    assert _finding(tmp_path, command, tool=tool).verdict is not Verdict.VERIFIED


# Were in the list above (None, VERIFIED). Only forms on a safe list may stand
# before a check now (test_only_safe_forms_before_check.py): printf -v, read and
# Set-Item are off it whatever they write, and NODE_OPTIONS is in the lookup set.
@pytest.mark.parametrize("command, tool", [
    (f"printf -v x '%s' b; {_T}", "Bash"),
    (f"read -r x <<< b; {_T}", "Bash"),
    (f"Set-Item -Value b -Path env:FOO; {_T}", "PowerShell"),
    (f"NODE_OPTIONS=--max-old-space-size=4096 {_T}", "Bash"),
])
def test_a_form_off_the_safe_list_now_caps_the_check(tmp_path, command, tool):
    assert evidence.redefined_check(command)
    assert _finding(tmp_path, command, tool=tool).verdict is Verdict.UNVERIFIED


def test_a_module_path_after_the_check_moves_nothing():
    assert evidence.redefined_check(f"{_T}; export PYTHONPATH=b") is None


@pytest.mark.parametrize("text", [
    "Set-Item " + "function:global:" * 4000 + "x",
    "printf -v " + "-v " * 10000 + "PATH",
    "read " + "-r " * 10000 + "PATH",
    "eval '" + "python() { " * 3000 + "'",
    "BASH_CMDS[" + "[" * 30000 + "]=x",
], ids=["scopes", "printf", "read", "eval", "brackets"])
def test_long_input_stays_fast(text):
    start = time.perf_counter()
    evidence.redefined_check(text + "; " + _T)
    assert time.perf_counter() - start < 2.0
