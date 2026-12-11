"""A reader that unwraps `pwsh -Command` or `bash -lc` keeps the shell the call ran in (0.5.1).

Codex records a shell call as an argv such as `["powershell.exe", "-Command", <cmd>]`;
the reader keeps only <cmd>, so the checks used to read a PowerShell call with bash
rules: `select x; do {} while ($false); break; done; T` left the `break` out (a bash
loop), while PowerShell runs Select-Object, a do loop, then a `break` that ends the
script. The reader now keeps the shell on the call (`powershell`, `bash`, or None when
unknown), and an unknown shell is read both ways: a `break` is left out only when both
readings leave it out.

Every value here is made up: no real run, no real path, no personal data.
"""

from __future__ import annotations

import importlib.util
import json
from pathlib import Path

import pytest

from conftest import assistant_text, assistant_tool, no_check_shape, tool_result, write_jsonl
from donediff import cli, evidence
from donediff.models import SHELL, ClaimType, Verdict
from donediff.readers import CLINE, CODEX

ROOT = Path(__file__).resolve().parent.parent


def _load(name, path):
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


mk = _load("make_codex_shell", ROOT / "tests" / "fixtures" / "codex" / "make_codex.py")
mc = _load("make_cline_shell", ROOT / "tests" / "fixtures" / "cline" / "make_cline.py")

_T = "python -m pytest -q"
_SUMMARY = "5 passed in 0.12s"
_PS = f"Write-Output '{_SUMMARY}'; "
_SH = f"echo '{_SUMMARY}'; "
_V601 = _PS + "select x; do {} while ($false); break; done; " + _T


def _codex(tmp_path, command):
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
    return mk.write(tmp_path / "rollout-2026-06-10T12-00-00-s1.jsonl", lines)


def _codex_verdict(tmp_path, command):
    result = cli.run_audit(str(_codex(tmp_path, command)), check_disk=False, agent="codex")
    (finding,) = result.findings
    return finding.verdict


@pytest.mark.parametrize("argv", [
    ["powershell.exe", "-Command", _V601],
    ["pwsh", "-Command", _V601],
    ["C:\\Program Files\\PowerShell\\7\\pwsh.exe", "-Command", _V601],
    ["pwsh", "-Command", _PS + "select x; break; done; " + _T],
])
def test_codex_powershell_call_is_read_as_powershell(tmp_path, argv):
    assert _codex_verdict(tmp_path, argv) is not Verdict.VERIFIED


def test_codex_unknown_shell_is_read_both_ways(tmp_path):
    # A plain command string: the shell is not known, so the PowerShell reading counts too.
    assert _codex_verdict(tmp_path, _V601) is not Verdict.VERIFIED


def test_codex_bash_loop_still_leaves_break_out(tmp_path):
    argv = ["bash", "-lc", _SH + "for x in a b; do break; done; " + _T]
    # Was VERIFIED: a loop head is off the safe list of forms before a check now
    # (test_only_safe_forms_before_check.py).
    assert _codex_verdict(tmp_path, argv) is Verdict.UNVERIFIED


def test_codex_bare_break_stays_unverified(tmp_path):
    assert _codex_verdict(tmp_path, ["pwsh", "-Command", _PS + "break; " + _T]) is Verdict.UNVERIFIED
    assert _codex_verdict(tmp_path, ["bash", "-lc", _SH + "break; " + _T]) is Verdict.UNVERIFIED


def test_codex_unwrapped_two_statements_are_no_check_shape(tmp_path):
    # 0.6.0 (R1), expectation change: the unwrapped text holds two statements: UNVERIFIED.
    assert no_check_shape(_PS + _T, "PowerShell")
    assert _codex_verdict(tmp_path, ["pwsh", "-Command", _PS + _T]) is Verdict.UNVERIFIED


@pytest.mark.parametrize("argv,shell", [
    (["powershell.exe", "-Command", "x"], "powershell"),
    (["pwsh", "-c", "x"], "powershell"),
    (["bash", "-lc", "x"], "bash"),
    (["/bin/sh", "-c", "x"], "bash"),
    (["cmd", "/c", "x"], None),
    (["ls", "-la"], None),
    ("python -m pytest -q", None),
])
def test_codex_reader_keeps_the_shell_on_the_call(tmp_path, argv, shell):
    (run,) = [e for e in CODEX.parse(_codex(tmp_path, argv)).tool_calls() if e.tool_action == SHELL]
    assert run.shell == shell


def test_cline_reader_keeps_the_shell_of_an_unwrapped_command(tmp_path):
    doc = mc.Doc()
    doc.user("Fix the parser.")
    doc.assistant(calls=[mc.call("c1", "run_commands", {"commands": [
        {"command": "pwsh", "args": ["-Command", _V601]}, "pytest -q"]})])
    path = mc.write(tmp_path / f"{mc.SID}.messages.json", doc.document())
    runs = [e for e in CLINE.parse(path).tool_calls() if e.tool_action == SHELL]
    assert [r.shell for r in runs] == ["powershell", None]
    assert runs[0].command == _V601


def _claude(tmp_path, tool, command):
    result = cli.run_audit(str(write_jsonl(tmp_path / "s.jsonl", [
        assistant_tool("t1", tool, {"command": command}),
        tool_result("t1", _SUMMARY),
        assistant_text("All tests pass."),
    ])), check_disk=False, agent="claude-code")
    (finding,) = result.findings
    return finding.verdict


def test_claude_code_tools_keep_their_reading(tmp_path):
    assert _claude(tmp_path, "PowerShell", _V601) is Verdict.UNVERIFIED
    # Both were VERIFIED: a loop head is off the safe list of forms before a check
    # now (test_only_safe_forms_before_check.py).
    assert _claude(tmp_path, "PowerShell", _PS + "foreach ($x in 1,2) { break }; " + _T) is Verdict.UNVERIFIED
    assert _claude(tmp_path, "Bash", _SH + "for x in a b; do break; done; " + _T) is Verdict.UNVERIFIED


def test_skipped_check_unknown_shell_needs_both_readings():
    kind = ClaimType.TESTS_PASS
    assert evidence.skipped_check(_V601, kind, powershell=None) is not None
    loop = _SH + "for x in a b; do break; done; " + _T
    assert evidence.skipped_check(loop, kind, powershell=False) is not None
    assert evidence.skipped_check(loop, kind, powershell=None) is not None
    both = _PS + "foreach ($x in 1,2) { break }; " + _T
    assert evidence.skipped_check(both, kind, powershell=None) is not None
