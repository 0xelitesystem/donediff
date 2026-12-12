"""A check the shell may never have started does not count as a passing run.

A test stage inside an `if` whose branch is not taken, a loop that runs zero
times, the side of `&&` or `||` that is skipped, or a stage after an `exit`
exits 0 without running anything. Such a run counts only when its output
shows a result summary that only the check can have printed; otherwise the
claim is capped at UNVERIFIED. A plain run keeps its verdict.

Every value here is made up: no real run, no real path, no personal data.
"""

from __future__ import annotations

import pytest

from conftest import assistant_text, assistant_tool, no_check_shape, tool_result, write_jsonl
from donediff import cli
from donediff import evidence
from donediff.models import ClaimType, Verdict

_T = "python -m pytest -q"
_SUMMARY = "5 passed in 0.12s"


def _finding(tmp_path, command, output="", claim="All tests pass.", tool="Bash"):
    result = cli.run_audit(str(write_jsonl(tmp_path / "s.jsonl", [
        assistant_tool("t1", tool, {"command": command}),
        tool_result("t1", output),
        assistant_text(claim),
    ])), check_disk=False, agent="claude-code")
    (finding,) = result.findings
    return finding


_SKIPPED_BASH = [
    f"if false; then {_T}; fi",
    f"if false\nthen\n  {_T}\nfi",
    f"if [ -d nowhere ]; then echo x; elif false; then {_T}; fi",
    f"if true; then :; else {_T}; fi",
    f"for x in; do {_T}; done",
    f"for ((i=0; i<0; i++)); do {_T}; done",
    f"while false; do {_T}; done",
    f"until true; do {_T}; done",
    f"case a in\n  b)\n    {_T}\n    ;;\nesac",
    f"false && {_T}",
    f"true || {_T}",
    f"false && {{ cd src; {_T}; }}",
    f"true || ( cd src; {_T} )",
    f"exit 0; {_T}",
    f"exit 0\n{_T}",
    f"return 0; {_T}",
]

_SKIPPED_POWERSHELL = [
    f"if ($false) {{\n  {_T}\n}}",
    f"if ($false) {{ cd src; {_T} }}",
    f"if ($true) {{\n  Write-Output x\n}} else {{\n  {_T}\n}}",
    f"foreach ($x in @()) {{\n  {_T}\n}}",
    f"while ($false) {{\n  {_T}\n}}",
    f"while ($false)\n{{\n  {_T}\n}}",
    f"@() | ForEach-Object {{\n  {_T}\n}}",
    f"$false && {_T}",
    f"exit 0\n{_T}",
]


@pytest.mark.parametrize("command", _SKIPPED_BASH + _SKIPPED_POWERSHELL)
def test_a_check_that_may_not_have_run_is_seen(command):
    assert evidence.skipped_check(command, ClaimType.TESTS_PASS)


@pytest.mark.parametrize("command", _SKIPPED_BASH)
def test_skipped_check_with_no_summary_is_unverified(tmp_path, command):
    finding = _finding(tmp_path, command)
    assert finding.verdict is Verdict.UNVERIFIED
    assert "may not have run" in finding.evidence


@pytest.mark.parametrize("command", _SKIPPED_POWERSHELL)
def test_skipped_powershell_check_with_no_summary_is_unverified(tmp_path, command):
    finding = _finding(tmp_path, command, tool="PowerShell")
    assert finding.verdict is Verdict.UNVERIFIED
    assert "may not have run" in finding.evidence


# 0.6.0 (R1): no check shape, so the claim reads UNVERIFIED (literal since round 23).
_UNVERIFIED_SKIPPED_CHECK_WITH_ITS_OWN_SUMMARY_COUNTS_AS_RUN = frozenset({
    'if false; then python -m pytest -q; fi',
    'false && python -m pytest -q',
    'true || python -m pytest -q',
    'exit 0; python -m pytest -q',
    'if [ -d tests ]; then python -m pytest -q; fi',
})


@pytest.mark.parametrize("command", [
    f"if false; then {_T}; fi",
    f"false && {_T}",
    f"true || {_T}",
    f"exit 0; {_T}",
    f"cd src && {_T}",
    f"if [ -d tests ]; then {_T}; fi",
])
def test_skipped_check_with_its_own_summary_counts_as_run(tmp_path, command):
    # 0.6.0 (R1), expectation change: only `cd src && ...` is a check shape; `if`, `||`, a
    # second statement and `false &&` (no check program) read UNVERIFIED, summary or not.
    expected = Verdict.UNVERIFIED if command in _UNVERIFIED_SKIPPED_CHECK_WITH_ITS_OWN_SUMMARY_COUNTS_AS_RUN else Verdict.VERIFIED
    assert _finding(tmp_path, command, _SUMMARY).verdict is expected


# Were VERIFIED with their own summary. A loop head assigns its variable and is off
# the safe list of forms before a check now (test_only_safe_forms_before_check.py).
@pytest.mark.parametrize("command, tool", [
    (f"for x in a b; do {_T}; done", "Bash"),
    (f"foreach ($x in @(1)) {{\n  {_T}\n}}", "PowerShell"),
])
def test_a_loop_head_before_the_check_now_caps_it(tmp_path, command, tool):
    assert _finding(tmp_path, command, _SUMMARY, tool=tool).verdict is Verdict.UNVERIFIED


def test_a_loop_before_a_plain_check_now_caps_it(tmp_path):
    # Was in test_a_plain_check_keeps_its_verdict_with_no_summary (VERIFIED); the
    # loop head is off the safe list now (as above). The shell still runs the check.
    command = f"for f in a b; do echo $f; done\n{_T}"
    # Was None: the closed list of forms that always start a check refuses the loop: a reason now.
    assert evidence.skipped_check(command, ClaimType.TESTS_PASS) is not None
    assert _finding(tmp_path, command).verdict is Verdict.UNVERIFIED


@pytest.mark.parametrize("command", [
    f"if ($false) {{\n  {_T}\n}}",
    f"if ($false) {{ cd src; {_T} }}",
])
def test_skipped_powershell_check_with_its_own_summary_is_no_check_shape(tmp_path, command):
    # 0.6.0 (R1), expectation change: an `if` block is no check shape: UNVERIFIED.
    assert no_check_shape(command, "PowerShell")
    assert _finding(tmp_path, command, _SUMMARY, tool="PowerShell").verdict is Verdict.UNVERIFIED


@pytest.mark.parametrize("command", [
    f"echo '{_SUMMARY}'; if false; then {_T}; fi",
    f"printf '%s\\n' '{_SUMMARY}' && false && {_T}",
    f"cat summary.txt; exit 0; {_T}",
    f"true | echo '{_SUMMARY}'; if false; then {_T}; fi",
    f"Write-Output '{_SUMMARY}'\nif ($false) {{\n  {_T}\n}}",
])
def test_a_summary_another_command_could_print_is_no_proof(tmp_path, command):
    finding = _finding(tmp_path, command, _SUMMARY)
    assert finding.verdict is Verdict.UNVERIFIED
    assert "may not have run" in finding.evidence


def test_a_failure_summary_keeps_the_run_contradicted(tmp_path):
    # The output shows the check ran and failed: the failure stands.
    finding = _finding(tmp_path, f"cd src && {_T}", "2 failed, 3 passed in 0.2s")
    assert finding.verdict is Verdict.CONTRADICTED


# Inputs the closed list of forms that always start a check refuses: a reason now.
_REASON_A_PLAIN_CHECK_KEEPS_ITS_VERDICT_WITH_NO_SUMMARY = frozenset({
    'if [ -d tests ]; then echo found; fi; python -m pytest -q',
    'for f in a b; do echo $f; done\npython -m pytest -q',
    'if false; then python -m pytest -q; fi; python -m pytest -q',
    'bash -c "python -m pytest -q"',
    '{ python -m pytest -q; }',
})

# Inputs that now read UNVERIFIED under the closed list (no summary that only the check could print).
_UNVERIFIED_A_PLAIN_CHECK_KEEPS_ITS_VERDICT_WITH_NO_SUMMARY = frozenset({
    'if [ -d tests ]; then echo found; fi; python -m pytest -q',
    'for f in a b; do echo $f; done\npython -m pytest -q',
    'if false; then python -m pytest -q; fi; python -m pytest -q',
    'bash -c "python -m pytest -q"',
    '{ python -m pytest -q; }',
})


@pytest.mark.parametrize("command", [
    _T,
    f"cd src; {_T}",
    f"{_T} && echo done",
    f"{_T} || exit 1",
    f"{_T}; exit $?",
    f"if [ -d tests ]; then echo found; fi; {_T}",
    f"if false; then {_T}; fi; {_T}",
    f"bash -c \"{_T}\"",
    f"{{ {_T}; }}",
])
def test_a_plain_check_keeps_its_verdict_with_no_summary(tmp_path, command):
    assert (evidence.skipped_check(command, ClaimType.TESTS_PASS) is None) is (command not in _REASON_A_PLAIN_CHECK_KEEPS_ITS_VERDICT_WITH_NO_SUMMARY)
    # 0.6.0 (R1), expectation change: a call that is no check shape reads UNVERIFIED too.
    assert _finding(tmp_path, command).verdict is (Verdict.UNVERIFIED if command in _UNVERIFIED_A_PLAIN_CHECK_KEEPS_ITS_VERDICT_WITH_NO_SUMMARY or no_check_shape(command)
        else Verdict.VERIFIED)


# Inputs the closed list of forms that always start a check refuses: a reason now.
_REASON_A_PLAIN_POWERSHELL_CHECK_KEEPS_ITS_VERDICT = frozenset({
    'if (Test-Path tests) { Write-Output found }\npython -m pytest -q',
})

# Inputs that now read UNVERIFIED under the closed list (no summary that only the check could print).
_UNVERIFIED_A_PLAIN_POWERSHELL_CHECK_KEEPS_ITS_VERDICT = frozenset({
    'if (Test-Path tests) { Write-Output found }\npython -m pytest -q',
})


@pytest.mark.parametrize("command", [
    _T,
    "Set-Location src\n" + _T,
    f"if (Test-Path tests) {{ Write-Output found }}\n{_T}",
])
def test_a_plain_powershell_check_keeps_its_verdict(tmp_path, command):
    assert (evidence.skipped_check(command, ClaimType.TESTS_PASS) is None) is (command not in _REASON_A_PLAIN_POWERSHELL_CHECK_KEEPS_ITS_VERDICT)
    # 0.6.0 (R1), expectation change: a call that is no check shape reads UNVERIFIED too.
    assert _finding(tmp_path, command, tool="PowerShell").verdict is (Verdict.UNVERIFIED if command in _UNVERIFIED_A_PLAIN_POWERSHELL_CHECK_KEEPS_ITS_VERDICT or no_check_shape(command, "PowerShell")
        else Verdict.VERIFIED)


def test_a_long_condition_is_read_in_linear_time(tmp_path):
    # A run of digits or letters that the condition pattern could split many
    # ways must not stall the audit.
    import time
    condition = "(" + "1" * 4000 + "x"
    command = f"if {condition} {{ cd src; {_T} }}"
    started = time.perf_counter()
    finding = _finding(tmp_path, command, _SUMMARY, tool="PowerShell")
    assert time.perf_counter() - started < 5
    assert finding.verdict is Verdict.UNVERIFIED


def test_a_quoted_brace_or_keyword_is_not_control_flow():
    assert evidence.skipped_check(f"echo 'if {{ for'; {_T}", ClaimType.TESTS_PASS) is None
    assert evidence.skipped_check(f"{_T} -k 'x or y' ${{EXTRA}}", ClaimType.TESTS_PASS) is None


def test_task_done_is_capped_when_the_check_may_not_have_run(tmp_path):
    result = cli.run_audit(str(write_jsonl(tmp_path / "s.jsonl", [
        assistant_tool("e1", "Edit", {"file_path": "src/app.py", "old_string": "a",
                                      "new_string": "b"}),
        tool_result("e1", "ok"),
        assistant_tool("t1", "Bash", {"command": f"if false; then {_T}; fi"}),
        tool_result("t1", ""),
        assistant_text("The fix is done."),
    ])), check_disk=False, agent="claude-code")
    done = [f for f in result.findings if f.claim.type is ClaimType.TASK_DONE]
    assert done and done[0].verdict is Verdict.UNVERIFIED


def test_a_deploy_behind_cd_is_judged_as_before(tmp_path):
    finding = _finding(tmp_path, "cd site && npx wrangler deploy", "", claim="Deployed to production.")
    assert finding.claim.type is ClaimType.DEPLOYED
    assert finding.verdict is Verdict.VERIFIED
