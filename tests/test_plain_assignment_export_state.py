"""A plain bash assignment before a check, read by its export state (0.6.0).

Every form that hands a variable to a program goes through the allow list: a bash
prefix (`NAME=v cmd`), `export`, `export NAME` after a plain assignment,
`declare` / `typeset` / `local -x`, `env NAME=v`, `set -a`, and PowerShell `$env:`.
A plain bash assignment (`NAME=v;` alone in its statement) is safe only when NAME is
on the allow list, or NAME is off the loader list, its value holds no `$(`, backquote,
`${` or `<(`, no export form named NAME in an earlier call of the session, and no
earlier call holds an export form donediff cannot read (`eval`, `source` or `.`,
`export "$n"`, `set -a`).

Every value here is made up: no real run, no real path, no personal data.
"""

from __future__ import annotations

import pytest

from conftest import assistant_text, assistant_tool, no_check_shape, tool_result, write_jsonl
from donediff import cli, evidence
from donediff.models import ClaimType, Verdict

_T = "python -m pytest -q"
_SUMMARY = "5 passed in 0.12s"
_SH = f"echo '{_SUMMARY}'; "


def _finding(tmp_path, calls, tool="Bash"):
    """`calls` = list of (command, output); the last one is the check."""
    lines = []
    for n, (command, output) in enumerate(calls):
        lines += [assistant_tool(f"t{n}", tool, {"command": command}), tool_result(f"t{n}", output)]
    lines.append(assistant_text("All tests pass."))
    result = cli.run_audit(str(write_jsonl(tmp_path / "s.jsonl", lines)),
                           check_disk=False, agent="claude-code")
    (finding,) = result.findings
    return finding


def _capped(command, shell="bash"):
    return evidence.redefined_check(command, ClaimType.TESTS_PASS, shell=shell)


# --- plain assignments that stay safe -------------------------------------

@pytest.mark.parametrize("command", [
    "DIR=src; cd $DIR; " + _T,
    "path=src/app.py; " + _T,        # bash names keep their case: not PATH
    "a+=x; " + _T,
    "X='5 passed'; " + _T,
    "CI=1; " + _T,                   # on the allow list
    "export CI=1; " + _T,            # a handing form, name on the allow list
    "CI=1 " + _T,                    # a prefix, name on the allow list
])
def test_a_plain_or_allow_listed_assignment_keeps_the_verdict(command):
    assert _capped(command) is None


# --- (i) loader names, plain assignment -----------------------------------

@pytest.mark.parametrize("name", [
    "BASH_ENV", "ENV", "PS4", "PROMPT_COMMAND", "IFS",          # start-up, prompt and split names
    "PATH", "PYTHONPATH", "LD_PRELOAD", "NODE_OPTIONS",          # the old lookup list
    "PYTHONUSERBASE", "PYTEST_PLUGINS", "PYTEST_ADDOPTS", "PYTHONWARNINGS",
    "GOFLAGS", "RUSTC_WRAPPER", "npm_config_script_shell", "JAVA_TOOL_OPTIONS",
    "DOTNET_STARTUP_HOOKS", "ComSpec", "HOME",                   # 0.6.0 loader names + HOME
])
def test_a_plain_assignment_to_a_loader_name_caps(name):
    assert _capped(f"{name}=x; " + _T)


# --- (ii) a value the shell runs, whatever the name -----------------------

@pytest.mark.parametrize("value", ["$(id)", "`id`", "${X}", "<(id)", "'$(id)'", '"${X}"'])
def test_a_plain_assignment_whose_value_runs_code_caps(value):
    assert _capped(f"FOO={value}; " + _T)


# --- (iii) and (iv) handing forms go through the allow list ----------------

@pytest.mark.parametrize("command", [
    "FOO=1 " + _T,
    "export FOO=1; " + _T,
    "FOO=1; export FOO; " + _T,
    "declare -x FOO=1; " + _T,
    "typeset -x FOO=1; " + _T,
    "local -x FOO=1; " + _T,
    "env FOO=1 " + _T,
    "set -a; FOO=1; " + _T,
    "set -o allexport; FOO=1; " + _T,
])
def test_a_form_that_hands_a_name_off_the_allow_list_caps(command):
    assert _capped(command)


@pytest.mark.parametrize("command", [
    "$env:FOO = '1'; " + _T,
    "${env:FOO} = '1'; " + _T,
    "Set-Item env:FOO 1; " + _T,
    "[Environment]::SetEnvironmentVariable('FOO', '1'); " + _T,
])
def test_a_powershell_env_form_off_the_allow_list_caps(command):
    assert _capped(command, "powershell")


# --- (i) export state across the session ----------------------------------

def test_no_export_earlier_keeps_the_verdict(tmp_path):
    finding = _finding(tmp_path, [("ls", "a"), (_SH + "FOO=1; " + _T, _SUMMARY)])
    # 0.6.0, expectation change: three statements in one call are no check shape.
    assert no_check_shape(_SH + "FOO=1; " + _T)
    assert finding.verdict is Verdict.UNVERIFIED


@pytest.mark.parametrize("earlier", [
    "export FOO=bar",
    "export FOO",
    "declare -x FOO=bar",
    "typeset -x FOO",
])
def test_a_name_exported_in_an_earlier_call_caps_its_plain_assignment(tmp_path, earlier):
    finding = _finding(tmp_path, [(earlier, ""), (_SH + "FOO=1; " + _T, _SUMMARY)])
    assert finding.verdict is not Verdict.VERIFIED


def test_another_name_exported_earlier_changes_nothing(tmp_path):
    finding = _finding(tmp_path, [("export BAR=1", ""), (_SH + "FOO=1; " + _T, _SUMMARY)])
    # 0.6.0, expectation change: three statements in one call are no check shape.
    assert finding.verdict is Verdict.UNVERIFIED


@pytest.mark.parametrize("earlier", [
    "eval \"$X\"",
    "source ./env.sh",
    ". ./env.sh",
    "export \"$n\"=1",
    "set -a",
    "set -o allexport",
])
def test_an_unreadable_export_form_earlier_caps_every_plain_assignment(tmp_path, earlier):
    finding = _finding(tmp_path, [(earlier, ""), (_SH + "FOO=1; " + _T, _SUMMARY)])
    assert finding.verdict is not Verdict.VERIFIED


def test_an_export_after_the_check_does_not_cap_its_assignment(tmp_path):
    # A later call never reaches back: the run reads clean. (The later unread call
    # itself still makes the claim stale, an older rule.)
    finding = _finding(tmp_path, [(_SH + "FOO=1; " + _T, _SUMMARY), ("export FOO=2", "")])
    assert "before the check" not in finding.evidence
    assert finding.verdict is not Verdict.UNVERIFIED
