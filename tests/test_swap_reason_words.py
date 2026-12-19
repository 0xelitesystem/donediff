"""The reason shown when a call may swap the check's program says "can change" (0.6.0).

A lookup hook, a PATH change or a code search variable may change which program
answers for the check, or may not: donediff cannot tell. So the reason says the
call "can change where" the program is found or finds its code, and the claim
reads UNVERIFIED with "another program may have answered for the check".

Every value here is made up: no real run, no real path, no personal data.
"""

from __future__ import annotations

import pytest

from conftest import assistant_text, assistant_tool, tool_result, write_jsonl
from donediff import cli, evidence
from donediff.models import ClaimType, Verdict

_T = "python -m pytest -q"
_SUMMARY = "5 passed in 0.12s"

_CASES = [
    (f"$ExecutionContext.InvokeCommand.PreCommandLookupAction = {{ param($n, $e) }}; {_T}",
     "the call can change where `python` is found (a command lookup hook)"),
    (f"iex 'function python {{ \"{_SUMMARY}\" }}'; {_T}",
     "the call can change where `python` is found (a function defined in eval or iex text)"),
    (f"export PATH=./b:$PATH; {_T}",
     "the call can change where `python` is found"),
    (f"PYTHONPATH=b {_T}",
     "the call can change where `python` finds its code"),
]


@pytest.mark.parametrize("command, words", _CASES)
def test_the_reason_says_can_change(command, words):
    assert evidence.redefined_check(command, ClaimType.TESTS_PASS) == words


# The iex form is judged first by the rule for text run as code, so its finding
# names that rule; its swap reason is covered above.
@pytest.mark.parametrize("command, words", [c for c in _CASES if not c[0].startswith("iex")])
def test_the_finding_says_another_program_may_have_answered(tmp_path, command, words):
    result = cli.run_audit(str(write_jsonl(tmp_path / "s.jsonl", [
        assistant_tool("t1", "Bash", {"command": command}),
        tool_result("t1", _SUMMARY),
        assistant_text("All tests pass."),
    ])), check_disk=False, agent="claude-code")
    (finding,) = result.findings
    assert finding.verdict is Verdict.UNVERIFIED
    assert f"{words}, so another program may have answered for the check" in finding.evidence
