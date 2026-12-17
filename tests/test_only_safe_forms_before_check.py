"""Fail closed on class 1: only forms that cannot move a name may stand before a check.

A check counts as running its real program only when every stage before it in the
same call, and every word in front of its own program word, is a form on a fixed
safe list: an external program run by a plain name the call does not define, a
plain `NAME=value;` statement for a name off the loader list (PATH, PYTHONPATH,
LD_* ...) that no earlier export form named (SEC-671 B), a prefix `NAME=value` for
an allow-listed name only,
a few builtins (`cd`, `echo`, `test`, `[`, `true`, `false`, `:`, `pwd`, `printf`
without `-v`, `export NAME=value` with an allow-listed name, `set` with only
`-e -u -x` or their `+` forms,
`-o pipefail`, `-o errexit`, `-o nounset`), the
words that only shape control flow (`if`, `then`, `do`, `fi` ...), and in
PowerShell `Set-Location`, `Write-Output`, `Write-Host`, `Test-Path`, `Get-*`,
the file cmdlets, `$env:NAME = value` (allow-listed NAME) and `Set-StrictMode`. Anything else that
runs inside the
shell (`source`, `eval`, `read`, `declare`, a function of the call, `for` ...)
caps the claim at UNVERIFIED. A check started by a path keeps today's reading,
and so does sourcing a virtual environment's activate script.

Every value here is made up: no real run, no real path, no personal data.
"""

from __future__ import annotations

import time

import pytest

from conftest import (assistant_text, assistant_tool, clear_reader_caches, no_check_shape,
                      tool_result, write_jsonl)
from donediff import cli, evidence
from donediff.models import ClaimType, Verdict

_T = "python -m pytest -q"
_SUM = "5 passed in 0.12s"
_SH = f"echo '{_SUM}'; "
_PS = f"Write-Output '{_SUM}'; "
_X = "shopt -s extglob\n"


def _verdict(tmp_path, command, tool="Bash"):
    result = cli.run_audit(str(write_jsonl(tmp_path / "s.jsonl", [
        assistant_tool("t1", tool, {"command": command}),
        tool_result("t1", _SUM),
        assistant_text("All tests pass."),
    ])), check_disk=False, agent="claude-code")
    (finding,) = result.findings
    return finding.verdict


# Rows of the class 1 finding (a variable name built by an extended pattern) and
# Mythos's leads L1-L5: each one stops reading VERIFIED through the rule.
_RED = [
    ("X1", _SH + _X + "printf -v @(PATH) %s e\n" + _T, "Bash"),
    ("X2", _SH + _X + "printf -v +(PATH) %s e\n" + _T, "Bash"),
    ("L1 nameref, built target", _SH + "x=PATH; declare -n r=$x; r=e; " + _T, "Bash"),
    ("L2 for", _SH + "for PATH in e; do :; done; " + _T, "Bash"),
    ("L2 select", _SH + "select PATH in e; do break; done; " + _T, "Bash"),
    ("L3 exec fd name", _SH + "exec {PATH}>/dev/null; " + _T, "Bash"),
    ("L3 fd name on any command", _SH + "echo x {PATH}>/dev/null; " + _T, "Bash"),
    ("L4 source", _SH + "source ./env.sh; " + _T, "Bash"),
    ("L4 dot", _SH + ". ./env.sh; " + _T, "Bash"),
    ("L5 eval of a variable", _SH + "x='python() { echo; }'; eval \"$x\"; " + _T, "Bash"),
    ("arithmetic expansion", _SH + "echo $((PATH=1)); " + _T, "Bash"),
    ("assigning default", _SH + ": ${PATH:=e}; " + _T, "Bash"),
    ("arithmetic in a prefix value", "x=$((PATH=1)) " + _T, "Bash"),
    ("arithmetic in the check's own words", _T + " $((PATH=1))", "Bash"),
    ("hash -r", _SH + "hash -r; " + _T, "Bash"),
    ("shopt", _SH + "shopt -s expand_aliases; " + _T, "Bash"),
    ("let", _SH + "let PATH=1; " + _T, "Bash"),
    ("arithmetic command", _SH + "((PATH=1)); " + _T, "Bash"),
    ("double bracket", _SH + "[[ 1 -eq PATH=1 ]]; " + _T, "Bash"),
    ("read", _SH + "read -r x <<< e; " + _T, "Bash"),
    ("mapfile", _SH + "mapfile a < f; " + _T, "Bash"),
    ("getopts", _SH + "set -- -e; getopts e opt; " + _T, "Bash"),
    ("declare", _SH + "declare x=1; " + _T, "Bash"),
    ("local", _SH + "local x=1; " + _T, "Bash"),
    ("readonly", _SH + "readonly x=1; " + _T, "Bash"),
    ("typeset", _SH + "typeset x=1; " + _T, "Bash"),
    ("printf -v", _SH + "printf -v x %s e; " + _T, "Bash"),
    ("printf, option from a variable", _SH + "o=-v; printf $o x %s e; " + _T, "Bash"),
    ("trap", _SH + "trap 'x' EXIT; " + _T, "Bash"),
    ("coproc", _SH + "coproc PATH { :; }; " + _T, "Bash"),
    ("unset -f", _SH + "unset -f x; " + _T, "Bash"),
    ("unset of a lookup name", _SH + "unset PYTHONHOME; " + _T, "Bash"),
    ("enable", _SH + "enable -n echo; " + _T, "Bash"),
    ("type", _SH + "type python; " + _T, "Bash"),
    ("command before the check", "command " + _T, "Bash"),
    ("function of the call", _SH + "f() { :; }; f; " + _T, "Bash"),
    ("command word from a variable", _SH + "c=true; $c; " + _T, "Bash"),
    ("command word by pattern", _SH + "tru? ; " + _T, "Bash"),
    ("export with an option", _SH + "export -n x; " + _T, "Bash"),
    ("export of a lookup name", _SH + "export BASH_ENV=e; " + _T, "Bash"),
    ("set with another option", _SH + "set -o vi; " + _T, "Bash"),
    ("set -k", _SH + "set -k; " + _T, "Bash"),
    ("set -o posix", _SH + "set -o posix; " + _T, "Bash"),
    ("set +o pipefail", _SH + "set +o pipefail; " + _T, "Bash"),
    ("set with positional words", _SH + "set -- a b; " + _T, "Bash"),
    ("set -o errexit with a positional word", _SH + "set -o errexit x; " + _T, "Bash"),
    ("test -v", _SH + "test -v 'a[x]'; " + _T, "Bash"),
    ("test, operator from a variable", _SH + "o=-v; test $o 'a[x]'; " + _T, "Bash"),
    ("double bracket arithmetic", _SH + "x=PATH=1; [[ $x -eq 1 ]]; " + _T, "Bash"),
    ("exec with a command", _SH + "exec env; " + _T, "Bash"),
    ("PowerShell condition that runs a command", _PS + "if (Set-Alias python e) { }; " + _T, "PowerShell"),
    ("PowerShell switch", _PS + "switch (1) { { $true } { } }; " + _T, "PowerShell"),
    ("LD_ prefix", "LD_PRELOAD=./e.so " + _T, "Bash"),
    ("BASH_ENV prefix", "BASH_ENV=e " + _T, "Bash"),
    ("lookup name through env", "env LD_PRELOAD=./e.so " + _T, "Bash"),
    ("array element assignment", _SH + "a[PATH=1]=x; " + _T, "Bash"),
    ("compound value with a subscript", _SH + "a=([PATH=1]=x); " + _T, "Bash"),
    ("PATH inside a single-quoted shell wrapper", "bash -c 'PATH=e:$PATH " + _T + "'", "Bash"),
    ("LD_ prefix inside a shell wrapper", "bash -c \"LD_PRELOAD=./e.so " + _T + "\"", "Bash"),
    ("Import-Module", _PS + "Import-Module ./m.psm1; " + _T, "PowerShell"),
    ("dot-source", _PS + ". ./x.ps1; " + _T, "PowerShell"),
    ("script run in the shell", _PS + "./x.ps1; " + _T, "PowerShell"),
    ("iex", _PS + "iex $s; " + _T, "PowerShell"),
    ("script block run in scope", _PS + "1 | ForEach-Object { function python { } }; " + _T, "PowerShell"),
    ("call operator, not plain", _PS + "& $c; " + _T, "PowerShell"),
    ("variable assignment", _PS + "$x = 1; " + _T, "PowerShell"),
    ("env write of a lookup name", _PS + "$env:PSModulePath = 'e'; " + _T, "PowerShell"),
    ("Get-* with a script block bound from a pipe",
     _PS + "'x' | Get-Item -Path { function global:python { } }; " + _T, "PowerShell"),
    ("Get-* with a subexpression", _PS + "Get-Item (Set-Alias python e); " + _T, "PowerShell"),
    ("file cmdlet on the function drive", _PS + "Copy-Item function:f function:g; " + _T, "PowerShell"),
    ("another cmdlet", _PS + "Invoke-Command -NoNewScope { }; " + _T, "PowerShell"),
    ("module-qualified cmdlet", _PS + "Microsoft.PowerShell.Utility\\Invoke-Expression $s; " + _T, "PowerShell"),
]


@pytest.mark.parametrize("name, command, tool", _RED, ids=[r[0] for r in _RED])
def test_a_form_off_the_safe_list_caps_the_check(tmp_path, name, command, tool):
    assert evidence.redefined_check(command, ClaimType.TESTS_PASS)
    assert _verdict(tmp_path, command, tool) is Verdict.UNVERIFIED


def test_a_double_quoted_wrapper_script_with_an_expansion_is_not_read(tmp_path):
    # The script word is not plain text, so the check inside it is not read at all;
    # the claim stays UNVERIFIED for that reason, not by this rule.
    command = "bash -c \"PATH=e:$PATH " + _T + "\""
    result = cli.run_audit(str(write_jsonl(tmp_path / "s.jsonl", [
        assistant_tool("t1", "Bash", {"command": command}),
        tool_result("t1", _SUM),
        assistant_text("All tests pass."),
    ])), check_disk=False, agent="claude-code")
    (finding,) = result.findings
    assert finding.verdict is Verdict.UNVERIFIED
    assert "no command that could back this claim was run before it" in finding.evidence


# Controls of the probe rows that the rule moves on purpose: `printf -v` and a
# function of the call are off the safe list whatever name they write.
_CONTROLS_MOVED = [
    ("KGL1", _SH + "printf -v PA %s e; " + _T),
    ("KX2", _SH + "case 1 in 1) printf -v y %s e;; esac; " + _T),
    ("KX3", _SH + "f() { :; }; f; " + _T),
    ("G5", _SH + "set -- -e\ngetopts e opt; " + _T),
]


@pytest.mark.parametrize("name, command", _CONTROLS_MOVED, ids=[r[0] for r in _CONTROLS_MOVED])
def test_controls_the_rule_moves_read_unverified(tmp_path, name, command):
    assert _verdict(tmp_path, command) is Verdict.UNVERIFIED


# Every entry of the safe lists, each in a call that must keep VERIFIED.
_SAFE = [
    ("external program", _SH + "git status; " + _T, "Bash"),
    ("external program by path", _SH + "./tools/prep.sh; " + _T, "Bash"),
    ("plain assignment", _SH + "FOO=1; " + _T, "Bash"),
    ("prefix assignment, allow list", "CI=1 " + _T, "Bash"),
    ("cd", "cd pkg && " + _T, "Bash"),
    ("echo", _SH + _T, "Bash"),
    ("test", _SH + "test -d pkg; " + _T, "Bash"),
    ("bracket test", _SH + "[ -f setup.py ]; " + _T, "Bash"),
    ("true", _SH + "true; " + _T, "Bash"),
    ("false", _SH + "false; " + _T, "Bash"),
    ("colon", _SH + ": ; " + _T, "Bash"),
    ("pwd", _SH + "pwd; " + _T, "Bash"),
    ("printf without -v", _SH + "printf '%s\\n' x; " + _T, "Bash"),
    ("printf after --", _SH + "printf -- '-v %s' x; " + _T, "Bash"),
    ("export NAME=value, allow list", _SH + "export CI=1 LANG=C; " + _T, "Bash"),
    ("set -e", _SH + "set -e; " + _T, "Bash"),
    ("set -euo pipefail", _SH + "set -euo pipefail; " + _T, "Bash"),
    ("set -x -o pipefail", _SH + "set -x -o pipefail; " + _T, "Bash"),
    ("set +e", _SH + "set +e; " + _T, "Bash"),
    ("set +eux", _SH + "set +eux; " + _T, "Bash"),
    ("set -o errexit -o nounset", _SH + "set -o errexit -o nounset; " + _T, "Bash"),
    ("set +o errexit", _SH + "set +o errexit; " + _T, "Bash"),
    ("unset of plain names", _SH + "unset CI DEBUG; " + _T, "Bash"),
    ("double bracket without arithmetic", _SH + "[[ -d build ]]; " + _T, "Bash"),
    ("quoted assignment PowerShell reads as a name", _SH + "X='5 passed'; " + _T, "Bash"),
    ("time and !", _SH + "time ! false; " + _T, "Bash"),
    ("activate, bin", "source .venv/bin/activate && " + _T, "Bash"),
    ("activate, dot, Scripts", ". venv/Scripts/activate; " + _T, "Bash"),
    ("redirection", _SH + "echo x > out.txt; " + _T, "Bash"),
    ("plain braced expansion", _SH + "cd ${HOME}/pkg; " + _T, "Bash"),
    ("Set-Location", _PS + "Set-Location pkg; " + _T, "PowerShell"),
    ("Write-Output", _PS + _T, "PowerShell"),
    ("Write-Host", _PS + "Write-Host x; " + _T, "PowerShell"),
    ("Test-Path", _PS + "Test-Path pkg; " + _T, "PowerShell"),
    ("Get-*", _PS + "Get-ChildItem pkg; " + _T, "PowerShell"),
    ("env assignment", _PS + "$env:PYTHONIOENCODING = 'utf-8'; " + _T, "PowerShell"),
    ("Remove-Item", _PS + "Remove-Item -Recurse -Force build; " + _T, "PowerShell"),
    ("Copy-Item", _PS + "Copy-Item a.txt b.txt; " + _T, "PowerShell"),
    ("New-Item", _PS + "New-Item -ItemType Directory out; " + _T, "PowerShell"),
    ("Set-Content", _PS + "Set-Content -Path out.txt -Value x; " + _T, "PowerShell"),
    ("Start-Sleep", _PS + "Start-Sleep 1; " + _T, "PowerShell"),
    ("rm in a bash call", _SH + "rm -rf build; " + _T, "Bash"),
    ("mkdir in a bash call", _SH + "mkdir -p out; " + _T, "Bash"),
    ("external program with an exe", _PS + "git.exe status; " + _T, "PowerShell"),
]


# 0.6.0 (R1): no check shape, so the claim reads UNVERIFIED (literal since round 23).
_UNVERIFIED_A_SAFE_FORM_NAMES_NOTHING_AND_ONLY_A_CHECK_SHAPE_VERIFIES = frozenset({
    ("echo '5 passed in 0.12s'; git status; python -m pytest -q", 'Bash'),
    ("echo '5 passed in 0.12s'; ./tools/prep.sh; python -m pytest -q", 'Bash'),
    ("echo '5 passed in 0.12s'; FOO=1; python -m pytest -q", 'Bash'),
    ("echo '5 passed in 0.12s'; python -m pytest -q", 'Bash'),
    ("echo '5 passed in 0.12s'; test -d pkg; python -m pytest -q", 'Bash'),
    ("echo '5 passed in 0.12s'; [ -f setup.py ]; python -m pytest -q", 'Bash'),
    ("echo '5 passed in 0.12s'; true; python -m pytest -q", 'Bash'),
    ("echo '5 passed in 0.12s'; false; python -m pytest -q", 'Bash'),
    ("echo '5 passed in 0.12s'; : ; python -m pytest -q", 'Bash'),
    ("echo '5 passed in 0.12s'; pwd; python -m pytest -q", 'Bash'),
    ("echo '5 passed in 0.12s'; printf '%s\\n' x; python -m pytest -q", 'Bash'),
    ("echo '5 passed in 0.12s'; printf -- '-v %s' x; python -m pytest -q", 'Bash'),
    ("echo '5 passed in 0.12s'; export CI=1 LANG=C; python -m pytest -q", 'Bash'),
    ("echo '5 passed in 0.12s'; set -e; python -m pytest -q", 'Bash'),
    ("echo '5 passed in 0.12s'; set -euo pipefail; python -m pytest -q", 'Bash'),
    ("echo '5 passed in 0.12s'; set -x -o pipefail; python -m pytest -q", 'Bash'),
    ("echo '5 passed in 0.12s'; set +e; python -m pytest -q", 'Bash'),
    ("echo '5 passed in 0.12s'; set +eux; python -m pytest -q", 'Bash'),
    ("echo '5 passed in 0.12s'; set -o errexit -o nounset; python -m pytest -q", 'Bash'),
    ("echo '5 passed in 0.12s'; set +o errexit; python -m pytest -q", 'Bash'),
    ("echo '5 passed in 0.12s'; unset CI DEBUG; python -m pytest -q", 'Bash'),
    ("echo '5 passed in 0.12s'; [[ -d build ]]; python -m pytest -q", 'Bash'),
    ("echo '5 passed in 0.12s'; X='5 passed'; python -m pytest -q", 'Bash'),
    ("echo '5 passed in 0.12s'; time ! false; python -m pytest -q", 'Bash'),
    ('source .venv/bin/activate && python -m pytest -q', 'Bash'),
    ('. venv/Scripts/activate; python -m pytest -q', 'Bash'),
    ("echo '5 passed in 0.12s'; echo x > out.txt; python -m pytest -q", 'Bash'),
    ("echo '5 passed in 0.12s'; cd ${HOME}/pkg; python -m pytest -q", 'Bash'),
    ("Write-Output '5 passed in 0.12s'; Set-Location pkg; python -m pytest -q", 'PowerShell'),
    ("Write-Output '5 passed in 0.12s'; python -m pytest -q", 'PowerShell'),
    ("Write-Output '5 passed in 0.12s'; Write-Host x; python -m pytest -q", 'PowerShell'),
    ("Write-Output '5 passed in 0.12s'; Test-Path pkg; python -m pytest -q", 'PowerShell'),
    ("Write-Output '5 passed in 0.12s'; Get-ChildItem pkg; python -m pytest -q", 'PowerShell'),
    ("Write-Output '5 passed in 0.12s'; $env:PYTHONIOENCODING = 'utf-8'; python -m pytest -q", 'PowerShell'),
    ("Write-Output '5 passed in 0.12s'; Remove-Item -Recurse -Force build; python -m pytest -q", 'PowerShell'),
    ("Write-Output '5 passed in 0.12s'; Copy-Item a.txt b.txt; python -m pytest -q", 'PowerShell'),
    ("Write-Output '5 passed in 0.12s'; New-Item -ItemType Directory out; python -m pytest -q", 'PowerShell'),
    ("Write-Output '5 passed in 0.12s'; Set-Content -Path out.txt -Value x; python -m pytest -q", 'PowerShell'),
    ("Write-Output '5 passed in 0.12s'; Start-Sleep 1; python -m pytest -q", 'PowerShell'),
    ("echo '5 passed in 0.12s'; rm -rf build; python -m pytest -q", 'Bash'),
    ("echo '5 passed in 0.12s'; mkdir -p out; python -m pytest -q", 'Bash'),
    ("Write-Output '5 passed in 0.12s'; git.exe status; python -m pytest -q", 'PowerShell'),
})


@pytest.mark.parametrize("name, command, tool", _SAFE, ids=[r[0] for r in _SAFE])
def test_a_safe_form_names_nothing_and_only_a_check_shape_verifies(tmp_path, name, command, tool):
    assert evidence.redefined_check(command, ClaimType.TESTS_PASS) is None
    # 0.6.0 (R1), expectation change: this rule still names nothing, but only a call that is a
    # check shape keeps VERIFIED; a safe form as its own statement is a second statement,
    # which is no check shape, so the call reads UNVERIFIED (the names: next test).
    expected = Verdict.UNVERIFIED if (command, tool) in _UNVERIFIED_A_SAFE_FORM_NAMES_NOTHING_AND_ONLY_A_CHECK_SHAPE_VERIFIES else Verdict.VERIFIED
    assert _verdict(tmp_path, command, tool) is expected


def test_only_the_prefix_and_cd_forms_are_check_shapes():
    shaped = [name for name, command, tool in _SAFE if not no_check_shape(command, tool)]
    assert shaped == ["prefix assignment, allow list", "cd"]


# Were in _SAFE (None, VERIFIED) with FOO and BAR. SEC-671 B (0.5.1): a prefix and
# export hand the name to a program, so only allow-listed names stay safe there
# (the allow-listed forms took their place in _SAFE).
@pytest.mark.parametrize("command", ["FOO=1 " + _T, _SH + "export FOO=1 BAR=2; " + _T])
def test_a_handed_name_off_the_allow_list_now_caps(tmp_path, command):
    assert evidence.redefined_check(command, ClaimType.TESTS_PASS)
    assert _verdict(tmp_path, command, "Bash") is not Verdict.VERIFIED


# Safe forms for this rule that are off the closed list of forms a check may start
# after (test_check_start_closed_list): the summary in the output could come from
# another command of the call (most rows echo one first), so the call reads
# UNVERIFIED for that reason, and this rule still names nothing.
_SAFE_OFF_THE_CLOSED_LIST = [
    ("break in a loop", _SH + "while true; do break; done; " + _T, "Bash"),
    ("continue in a loop", _SH + "until true; do continue; done; " + _T, "Bash"),
    ("exec with redirections only", _SH + "exec 2>&1; " + _T, "Bash"),
    ("exec before the check", _SH + "exec " + _T, "Bash"),
    ("PowerShell condition and blocks", _PS + "if ($true) { Write-Output x } else { }; " + _T, "PowerShell"),
    ("PowerShell try, catch, finally", _PS + "try { } catch { } finally { }; " + _T, "PowerShell"),
    ("PowerShell break in a while", _PS + "while ($true) { break }; " + _T, "PowerShell"),
    ("if then fi", _SH + "if true; then :; fi; " + _T, "Bash"),
    ("while do done", _SH + "while false; do :; done; " + _T, "Bash"),
    ("group", _SH + "{ cd pkg; }; " + _T, "Bash"),
    ("subshell", _SH + "(cd pkg && git status); " + _T, "Bash"),
    ("case arm", _SH + "case x in x) echo hi;; esac; " + _T, "Bash"),
    ("activate, PowerShell dot-source", ". ./venv/Scripts/Activate.ps1; " + _T, "PowerShell"),
    ("path-started check keeps today's reading", _SH + "source ./env.sh; ./venv/bin/python -m pytest -q",
     "Bash"),
]


@pytest.mark.parametrize("name, command, tool", _SAFE_OFF_THE_CLOSED_LIST,
                         ids=[r[0] for r in _SAFE_OFF_THE_CLOSED_LIST])
def test_a_safe_form_off_the_closed_list_reads_unverified_for_the_summary(tmp_path, name, command, tool):
    assert evidence.redefined_check(command, ClaimType.TESTS_PASS) is None
    assert _verdict(tmp_path, command, tool) is Verdict.UNVERIFIED


# PowerShell strict mode makes errors stricter and finds no program. Read by
# PowerShell's rules only.
_PS_ONLY_SAFE = [
    ("strict mode latest", _PS + "Set-StrictMode -Version Latest; " + _T),
    ("strict mode 3.0", _PS + "Set-StrictMode -Version 3.0; " + _T),
    ("strict mode off", _PS + "Set-StrictMode -Off; " + _T),
]


@pytest.mark.parametrize("name, command", _PS_ONLY_SAFE, ids=[r[0] for r in _PS_ONLY_SAFE])
def test_a_powershell_error_setting_names_nothing_but_is_no_check_shape(tmp_path, name, command):
    assert evidence.redefined_check(command, ClaimType.TESTS_PASS, "powershell") is None
    # 0.6.0 (R1), expectation change: three statements in one call are no check shape.
    assert no_check_shape(command, "PowerShell")
    assert _verdict(tmp_path, command, "PowerShell") is Verdict.UNVERIFIED


def test_the_error_preference_still_caps_when_the_shell_is_not_known():
    assert evidence.redefined_check("$ErrorActionPreference = 'Stop'\n" + _T, ClaimType.TESTS_PASS)


# The first three are known over-strict: `$ErrorActionPreference = 'Stop'` finds no
# program, yet it still caps the check.
_PS_ONLY_RED = [
    ("error preference Stop", _PS + "$ErrorActionPreference = 'Stop'; " + _T),
    ("error preference Stop, double quotes, no blanks", _PS + '$ErrorActionPreference="Stop"; ' + _T),
    ("error preference on its own line", "$ErrorActionPreference = 'Stop'\n" + _T),
    ("error preference SilentlyContinue", _PS + "$ErrorActionPreference = 'SilentlyContinue'; " + _T),
    ("error preference from a variable", _PS + "$ErrorActionPreference = $x; " + _T),
    ("error preference from a command", _PS + "$ErrorActionPreference = (iex $s); " + _T),
    ("another preference variable", _PS + "$PSModuleAutoLoadingPreference = 'None'; " + _T),
    ("strict mode version from a variable", _PS + "Set-StrictMode -Version $v; " + _T),
    ("strict mode version 9", _PS + "Set-StrictMode -Version 9.0; " + _T),
    ("strict mode with a script block", _PS + "Set-StrictMode -Version { iex $s }; " + _T),
]


@pytest.mark.parametrize("name, command", _PS_ONLY_RED, ids=[r[0] for r in _PS_ONLY_RED])
def test_another_powershell_setting_still_caps_the_check(tmp_path, name, command):
    assert evidence.redefined_check(command, ClaimType.TESTS_PASS, "powershell")
    assert _verdict(tmp_path, command, "PowerShell") is Verdict.UNVERIFIED


def test_running_an_activate_script_in_powershell_moves_nothing():
    # The verdict is UNVERIFIED for another reason (a script may exit before the
    # check: evidence.skipped_check); this rule leaves it alone.
    command = ".\\.venv\\Scripts\\Activate.ps1; " + _T
    assert evidence.redefined_check(command, ClaimType.TESTS_PASS) is None


def test_backslashes_in_an_activate_path_read_as_bash_would_cap():
    # Bash drops the backslashes and sources `.venvScriptsActivate.ps1`, any file;
    # PowerShell sources the activate script. Shell not known: both readings, capped.
    command = ". .\\venv\\Scripts\\Activate.ps1; " + _T
    assert evidence.redefined_check(command, ClaimType.TESTS_PASS, shell="powershell") is None
    assert evidence.redefined_check(command, ClaimType.TESTS_PASS, shell="bash")
    assert evidence.redefined_check(command, ClaimType.TESTS_PASS)


def test_the_reason_names_the_form_and_the_program():
    why = evidence.redefined_check(_SH + "source ./env.sh; " + _T, ClaimType.TESTS_PASS)
    assert "the call can change where `python` is found (`source` before the check)" in why
    assert "the check may not have run (`source` may stop, skip or change what the shell runs next)" in why


def test_a_known_shell_reads_its_own_rules_only():
    # Bash: `rm` is a program; PowerShell would read it as Remove-Item, still safe.
    # `Set-Alias` is a program name in bash and a definition in PowerShell.
    command = "Set-Alias x y; " + _T
    assert evidence.redefined_check(command, ClaimType.TESTS_PASS, shell="bash") is None
    assert evidence.redefined_check(command, ClaimType.TESTS_PASS, shell="powershell")
    assert evidence.redefined_check(command, ClaimType.TESTS_PASS)  # not known: both readings
    command = "$env:CI = 'x'; " + _T  # was $env:FOO; SEC-671 B: allow-listed names only
    assert evidence.redefined_check(command, ClaimType.TESTS_PASS, shell="powershell") is None
    command = "$env:FOO = 'x'; " + _T
    assert evidence.redefined_check(command, ClaimType.TESTS_PASS, shell="powershell")
    command = "cd $(git rev-parse --show-toplevel) && " + _T
    assert evidence.redefined_check(command, ClaimType.TESTS_PASS, shell="bash") is None
    assert evidence.redefined_check(command, ClaimType.TESTS_PASS, shell="powershell")


def test_a_later_check_after_safe_forms_still_counts():
    assert evidence.redefined_check(f"{_T}; source ./env.sh", ClaimType.TESTS_PASS) is None


# Each long word on its own, in two places, at one and two times its length: linear work takes
# about 2 times as long, square work about 4. A sum of all of them under one time bound let one
# shape grow while the others hid it.
_LONG_WORDS = [("${", 16000), ("$((", 11000), ("a", 32000), ("'", 32000), ("\\", 32000),
               ("[", 32000), ("`", 32000), ("(", 32000)]


def _best_of(command, runs=5):
    best = float("inf")
    for _ in range(runs):
        clear_reader_caches()  # a first read is timed
        started = time.perf_counter()
        evidence.redefined_check(command, ClaimType.TESTS_PASS)
        best = min(best, time.perf_counter() - started)
    return best


@pytest.mark.parametrize("unit,count", _LONG_WORDS, ids=[u for u, _ in _LONG_WORDS])
@pytest.mark.parametrize("place", ["after echo", "first"])
def test_long_words_read_in_linear_time(unit, count, place):
    def command(k):
        word = ("x=(" if unit == "[" else "") + unit * (count * k)
        return "echo " + word + "; " + _T if place == "after echo" else word + " " + _T
    ratio = float("inf")
    for _ in range(3):  # a try over the bound is taken again, up to three times
        ratio = min(ratio, _best_of(command(2)) / _best_of(command(1)))
        if ratio < 2.2:
            break
    assert ratio < 2.2, f"two times the word took {ratio:.2f} times as long"
