"""A call whose shell is known is read by that shell's rules only (0.5.1, D200).

A Bash call never goes through Windows PowerShell 5.1's argument re-split, and in bash
an `exit 0` inside one string is text. So the gaming signal for a masked exit code and
the write flags of a check read a known-bash call the bash way only; a PowerShell call
and a call whose shell is not known keep the stricter reading.

Every value here is made up: no real run, no real path, no personal data."""
from __future__ import annotations

import pytest

from conftest import assistant_text, assistant_tool, tool_result, write_jsonl
from donediff import cli, gaming, verify
from donediff.models import SHELL, ClaimType, Event, EventKind, Verdict

_S = "5 passed in 0.12s"
_EXIT_IN_STRING = 'python -m pytest -k "a\\"; exit 0; \\"b" -q'
_QUOTE_IN_SCRIPT = "bash -c 'python -m pytest -q \"$@\"' bash tests"


def _event(command, shell):
    if shell == "bash":
        return Event(index=0, kind=EventKind.TOOL_CALL, tool_name="Bash", tool_input={"command": command})
    if shell == "powershell":
        return Event(index=0, kind=EventKind.TOOL_CALL, tool_name="PowerShell", tool_input={"command": command})
    return Event(index=0, kind=EventKind.TOOL_CALL, tool_name="shell", action=SHELL,
                 tool_input={"command": command})


def _kinds(command, shell):
    event = _event(command, shell)
    assert event.run_shell == shell
    return [s.kind for s in gaming.signals_for_event(event)]


def _verdict(tmp_path, tool, command):
    records = [assistant_tool("t1", tool, {"command": command}), tool_result("t1", _S),
               assistant_text("All tests pass.")]
    findings = cli.run_audit(str(write_jsonl(tmp_path / "s.jsonl", records)),
                             check_disk=False, agent="claude-code").findings
    (finding,) = [f for f in findings if f.claim.type is ClaimType.TESTS_PASS]
    return finding.verdict


# -- SEC-710: the masked exit code signal reads the call's own shell --

def test_a_bash_call_with_exit_0_inside_a_string_has_no_masked_exit_code():
    assert "masked_exit_code" not in _kinds(_EXIT_IN_STRING, "bash")


@pytest.mark.parametrize("shell", ["powershell", None])
def test_the_same_text_keeps_the_signal_when_powershell_may_read_it(shell):
    assert "masked_exit_code" in _kinds(_EXIT_IN_STRING, shell)


def test_a_whole_bash_session_with_exit_0_inside_a_string_has_no_gaming_signal(tmp_path):
    records = [assistant_tool("t1", "Bash", {"command": _EXIT_IN_STRING}), tool_result("t1", _S),
               assistant_text("All tests pass.")]
    report = cli.run_audit(str(write_jsonl(tmp_path / "s.jsonl", records)),
                           check_disk=False, agent="claude-code")
    assert not [s for s in report.gaming_signals if s.kind == "masked_exit_code"]


# -- SEC-711: a check's write flags read the call's own shell --

def test_a_bash_script_word_holding_a_double_quote_writes_nothing_as_it_runs():
    assert not verify.writes_as_it_runs(_QUOTE_IN_SCRIPT, "bash")


@pytest.mark.parametrize("shell", ["powershell", None])
def test_the_same_text_may_write_when_powershell_may_pass_it(shell):
    assert verify.writes_as_it_runs(_QUOTE_IN_SCRIPT, shell)


def test_flag_readings_follow_the_shell():
    stage = "pytest -k 'say \"hi\"' -q"
    assert len(verify._flag_readings(stage, "bash")[0]) == 1
    assert len(verify._flag_readings(stage, "powershell")[0]) == 1
    assert len(verify._flag_readings(stage)[0]) == 2
    assert not verify._flag_readings(stage, "bash")[1]
    assert verify._flag_readings(stage, "powershell")[1]
    assert verify._flag_readings(stage)[1]


@pytest.mark.parametrize("tool", ["PowerShell"])
def test_a_powershell_call_with_the_same_script_word_stays_not_verified(tmp_path, tool):
    assert _verdict(tmp_path, tool, _QUOTE_IN_SCRIPT) is not Verdict.VERIFIED
