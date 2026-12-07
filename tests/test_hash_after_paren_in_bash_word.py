"""A `#` right after `)` inside a bash word is text to bash (0.5.1).

In `echo $(echo a)#; exit 0` bash reads `$(echo a)#` as one word and runs `exit 0`;
donediff started a comment at that `#` for every shell, so an exit (or a write) after it
was never read. In a bash reading, and for an unknown shell, such a `#` is now read both
ways: a comment when deciding whether a check ran, text for the exit-word,
rewritten-word and write-target scans. PowerShell still reads `(1)#` as a comment.

Every value here is made up: no real run, no real path, no personal data.
"""

from __future__ import annotations

import pytest

from conftest import assistant_text, assistant_tool, tool_result, write_jsonl
from donediff import cli
from donediff.evidence import skipped_check
from donediff.models import Verdict

_T = "python -m pytest -q"
_SUMMARY = "5 passed in 0.12s"
_PS = f"Write-Output '{_SUMMARY}'; "
_SH = f"echo '{_SUMMARY}'; "
_CHECK = {"PowerShell": "Set-Location pkg; " + _T, "Bash": "cd pkg && " + _T}


def _run(tmp_path, records):
    result = cli.run_audit(str(write_jsonl(tmp_path / "s.jsonl", records)),
                           check_disk=False, agent="claude-code")
    (finding,) = result.findings
    return finding.verdict


def _verdict(tmp_path, command, tool):
    return _run(tmp_path, [assistant_tool("t1", tool, {"command": command}),
                           tool_result("t1", _SUMMARY), assistant_text("All tests pass.")])


@pytest.mark.parametrize("command", [
    "echo $(echo a)#; exit 0\n" + _T,
    "echo $((1))#; exit 0\n" + _T,
    "echo $(echo a)#; e\\xit 0\n" + _T,
])
def test_exit_after_a_hash_glued_to_a_paren_counts(tmp_path, command):
    assert _verdict(tmp_path, _SH + command, "Bash") is not Verdict.VERIFIED


def test_unknown_shell_reads_the_exit_too():
    assert skipped_check(_SH + "echo $(echo a)#; exit 0\n" + _T, powershell=None) is not None


def test_write_after_a_hash_glued_to_a_paren_makes_the_claim_stale(tmp_path):
    records = [assistant_tool("t1", "Bash", {"command": _CHECK["Bash"]}), tool_result("t1", _SUMMARY),
               assistant_tool("t2", "Bash", {"command": "echo $(echo a)#; echo x > pkg/app.py"}),
               tool_result("t2", ""), assistant_text("All tests pass.")]
    assert _run(tmp_path, records) is Verdict.STALE


@pytest.mark.parametrize("tool,command,want", [
    ("Bash", _SH + "echo '5 passed' # ; " + _T, Verdict.UNVERIFIED),
    # Was VERIFIED: in PowerShell, which counts while the call's shell is not known to
    # the reader, `$(...)` runs in the shell's own scope, so it is off the safe list
    # of forms before a check (test_only_safe_forms_before_check.py).
    ("Bash", _SH + "echo $(echo a); " + _T, Verdict.UNVERIFIED),
    ("PowerShell", _PS + "(1)# ; " + _T, Verdict.UNVERIFIED),
])
def test_controls_keep_their_verdicts(tmp_path, tool, command, want):
    assert _verdict(tmp_path, command, tool) is want
