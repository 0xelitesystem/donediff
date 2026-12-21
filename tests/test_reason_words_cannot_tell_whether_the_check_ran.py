"""A check donediff cannot trust says so in words that hold for every run.

Four reasons cap a check whose output may not be its own: a curly quote before
it in a PowerShell call, a `#` before it that PowerShell may read either way, a
name an earlier call exported that can change what the check runs, and a call
that defines a command with the check's name. In some of these the real check
still ran (a bash alias in a script, a function defined after the check or in a
subshell, an `echo#` PowerShell cannot find), so the report says donediff
cannot tell whether the check ran, not that it never ran. The verdict does not
change: each claim stays UNVERIFIED.

Every value here is made up: no real run, no real path, no personal data.
"""

from __future__ import annotations

import pytest

from conftest import assistant_text, assistant_tool, tool_result, write_jsonl
from donediff import cli
from donediff.models import Verdict

_T = "python -m pytest -q"
_SUM = "5 passed in 0.12s"
_END = ", so donediff cannot tell whether the check ran: "


def _finding(tmp_path, calls):
    events = []
    for n, (tool, command, output) in enumerate(calls, 1):
        events += [assistant_tool(f"t{n}", tool, {"command": command}), tool_result(f"t{n}", output)]
    result = cli.run_audit(str(write_jsonl(tmp_path / "s.jsonl", events + [
        assistant_text("All tests pass."),
    ])), check_disk=False, agent="claude-code")
    (finding,) = result.findings
    return finding


_CURLY = f"Write-Output ‘x’; {_T}"
_HASH = f"Write-Output a#b; {_T}"
_DEFINES = f"python() {{ echo '{_SUM}'; }}; {_T}"

CASES = [
    ("curly quote", [("PowerShell", _CURLY, _SUM)],
     "a curly quote before the check is a quote mark in PowerShell" + _END + f"`{_CURLY}`"),
    ("kept hash", [("PowerShell", _HASH, _SUM)],
     "donediff is not sure how PowerShell takes the `#` before the check" + _END + f"`{_HASH}`"),
    ("earlier export", [("Bash", "export PYTHONPATH=x", ""), ("Bash", _T, _SUM)],
     "an earlier call exported `pythonpath`, which can change what `python` runs" + _END + f"`{_T}`"),
    ("call defines the name", [("Bash", _DEFINES, _SUM)],
     "the call defines its own `python`" + _END + f"`{_DEFINES}`"),
]


@pytest.mark.parametrize("name, calls, words", CASES, ids=[c[0] for c in CASES])
def test_the_report_says_donediff_cannot_tell(tmp_path, name, calls, words):
    finding = _finding(tmp_path, calls)
    assert finding.verdict is Verdict.UNVERIFIED
    assert words in finding.evidence
    assert "never ran" not in finding.evidence
