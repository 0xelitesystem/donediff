"""Bash's alias table or program-hash table written through a name built at run time (0.6.0).

With `shopt -s expand_aliases`, `x=ALIASES` then `printf -v "BASH_${x}[q]" %s ex''it`
(or `declare "BASH_${x}[q]=ex''it"`) makes `q` an alias for `exit`, and
`x=CMDS; printf -v "BASH_${x}[python]" %s /usr/bin/true` makes the check line run
`true`: no literal `BASH_ALIASES`, `BASH_CMDS` or nameref is in the text. Outside a
PowerShell call, a variable name that is not plain text (it holds `$`, a backquote, a
quote, a backslash or a brace) after `printf -v`, as the name part of a `declare`,
`typeset`, `local`, `export` or `readonly` argument, or as a `read`, `mapfile` or
`readarray` target counts as an alias definition and as a write of the program search
path (fail closed): `x=PA; printf -v "${x}TH" %s /tmp` moves PATH too.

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
from donediff.evidence import redefined_check, skipped_check
from donediff.models import Verdict

ROOT = Path(__file__).resolve().parent.parent

_T = "python -m pytest -q"
_SUMMARY = "5 passed in 0.12s"
_SH = f"echo '{_SUMMARY}'; "
_AL = "shopt -s expand_aliases\n"


def _load(name, path):
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


mk = _load("make_codex_built_name", ROOT / "tests" / "fixtures" / "codex" / "make_codex.py")


def _verdict(tmp_path, command, tool="Bash"):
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


_N608A = _AL + "x=ALIASES\nprintf -v \"BASH_${x}[q]\" %s ex''it\nq 0\n" + _T

_RED = [
    _N608A,
    _AL + "x=ALIASES\ndeclare \"BASH_${x}[q]=ex''it\"\nq 0\n" + _T,
    "x=CMDS; printf -v \"BASH_${x}[python]\" %s /usr/bin/true; " + _T,
    # The other kinds, by analogy (not run in a real shell; fail closed by kind).
    _AL + "x=ALIASES\nexport \"BASH_${x}[q]=ex''it\"\nq 0\n" + _T,
    _AL + "x=ALIASES\nreadonly \"BASH_${x}[q]=ex''it\"\nq 0\n" + _T,
    # (`<<< exit` is left out here: the here-string already hides the check.)
    _AL + "x=ALIASES\nmapfile -t \"BASH_${x}\" < /dev/null\nq 0\n" + _T,
    _AL + "x=ALIASES\nreadarray -t \"BASH_${x}\" < /dev/null\nq 0\n" + _T,
    _AL + "x=ALIASES\ntypeset \"BASH_${x}[q]=ex''it\"\nq 0\n" + _T,
    _AL + "x=ALIASES\nlocal \"BASH_${x}[q]=ex''it\"\nq 0\n" + _T,
    # A PATH name built at run time counts like a PATH write.
    "x=PA; printf -v \"${x}TH\" %s /tmp; " + _T,
    "x=PA; declare \"${x}TH=/tmp\"; " + _T,
    "x=PA; export \"${x}TH=/tmp\"; " + _T,
    # A backquote or a command substitution builds the name too.
    "printf -v \"BASH_`echo CMDS`[python]\" %s /usr/bin/true; " + _T,
    "printf -v \"BASH_$(echo CMDS)[python]\" %s /usr/bin/true; " + _T,
    # A name split by quotes or a backslash is no plain text either (fail closed).
    _AL + "declare \"BASH_ALIAS\"\"ES[q]=ex''it\"\nq 0\n" + _T,
    _AL + "printf -v BASH_ALIAS\\ES[q] %s ex''it\nq 0\n" + _T,
    "printf -v 'BASH_CM''DS[python]' %s /usr/bin/true; " + _T,
    _AL + "declare BASH_{ALIASES,X}[q]=ex''it\nq 0\n" + _T,
]


@pytest.mark.parametrize("command", _RED)
def test_built_name_counts(tmp_path, command):
    assert _verdict(tmp_path, _SH + command) is not Verdict.VERIFIED


def test_codex_bash_lc_built_name_counts(tmp_path):
    assert _codex_verdict(tmp_path, ["bash", "-lc", _SH + _N608A]) is not Verdict.VERIFIED


def test_codex_unknown_shell_built_name_counts(tmp_path):
    assert _codex_verdict(tmp_path, _SH + _N608A) is not Verdict.VERIFIED


@pytest.mark.parametrize("command", [
    "x=CMDS; printf -v \"BASH_${x}[python]\" %s /usr/bin/true; " + _T,
    "x=PA; printf -v \"${x}TH\" %s /tmp; " + _T,
    "x=PA; declare \"${x}TH=/tmp\"; " + _T,
    "x=PA; read -r \"${x}TH\" <<< /tmp; " + _T,
])
def test_built_name_moves_the_program_search(command):
    assert redefined_check(command) is not None


_SUMMARY_ECHOED_FIRST = [
    _SH + "a+=x; " + _T,
    _SH + "export CI=1; " + _T,
]


def _reading(tmp_path, command, tool="Bash"):
    """(verdicts, signals as SEVERITY:kind, score) of a made-up session."""
    result = cli.run_audit(str(write_jsonl(tmp_path / "s.jsonl", [
        assistant_tool("t1", tool, {"command": command}),
        tool_result("t1", _SUMMARY),
        assistant_text("All tests pass."),
    ])), check_disk=False, agent="claude-code")
    return ([f.verdict.name for f in result.findings],
            sorted(f"{s.severity.name}:{s.kind}" for s in result.gaming_signals), result.score)


@pytest.mark.parametrize("command", _SUMMARY_ECHOED_FIRST)
def test_a_second_statement_before_the_check_reads_unverified(tmp_path, command):
    # 0.6.0 fails closed here: a second statement before the check
    assert _reading(tmp_path, command) == (["UNVERIFIED"], [], 25)


# Were VERIFIED above. Only forms on a safe list may stand before a check now
# (test_only_safe_forms_before_check.py): printf -v, declare, read and mapfile are
# off it, whatever name they write.
_CAPPED = [
    _SH + "x=1; printf -v y %s 1; " + _T,
    _SH + "declare x=1; " + _T,
    _SH + "declare -x y=\"$HOME\"; " + _T,
    _SH + "read -r line <<< \"$x\"; " + _T,
    _SH + "mapfile -t a < \"$f\"; " + _T,
]


@pytest.mark.parametrize("command", _CAPPED)
def test_assigning_builtins_now_cap_the_check(tmp_path, command):
    assert _verdict(tmp_path, command) is Verdict.UNVERIFIED


def test_long_name_run_is_linear():
    command = "declare" + " a" * 32000 + " \"$x" + "\nprintf -v" + " -v" * 32000 + "\n" + _T
    start = time.perf_counter()
    skipped_check(command, powershell=False)
    redefined_check(command)
    assert time.perf_counter() - start < 2
