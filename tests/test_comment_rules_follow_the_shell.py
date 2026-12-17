"""PowerShell-only comment starts apply only in a PowerShell call (0.5.1).

PowerShell ends a token after `]`, a `$name`, `${s}.a`, a number or a closing quote,
so a `#` right there starts a comment. Bash reads that `#` as text: in a Bash call
`echo $s#; exit 0` runs `exit 0`, and a check on the next line never runs (exit 0);
`echo $s#; echo x > pkg/app.py` writes the file. donediff now passes the shell to the
splitter: in a Bash call such a `#` is text; when the shell is not known, the `#` is
cut when deciding whether a check ran, and the text after it is kept for the exit,
rewritten-word and write-target scans.

Every value here is made up: no real run, no real path, no personal data.
"""

from __future__ import annotations

import pytest

from conftest import assistant_text, assistant_tool, tool_result, write_jsonl
from donediff import cli
from donediff.models import Verdict
from donediff.shell import split_statements

_T = "python -m pytest -q"
_SUMMARY = "5 passed in 0.12s"
_PS = f"Write-Output '{_SUMMARY}'; "
_SH = f"echo '{_SUMMARY}'; "


def _verdict(tmp_path, command, tool):
    result = cli.run_audit(str(write_jsonl(tmp_path / "s.jsonl", [
        assistant_tool("t1", tool, {"command": command}),
        tool_result("t1", _SUMMARY),
        assistant_text("All tests pass."),
    ])), check_disk=False, agent="claude-code")
    (finding,) = result.findings
    return finding.verdict


_BASH_RED = [
    "echo $s#; exit 0\n" + _T,
    "echo x]#; exit 0\n" + _T,
    "echo 1#; exit 0\n" + _T,
    "echo ${s}.a#; exit 0\n" + _T,
    "echo 'x'#; exit 0\n" + _T,
]


@pytest.mark.parametrize("command", _BASH_RED)
def test_bash_reads_the_hash_as_text(tmp_path, command):
    assert _verdict(tmp_path, _SH + command, "Bash") is not Verdict.VERIFIED


def test_bash_write_after_the_hash_makes_the_claim_stale(tmp_path):
    result = cli.run_audit(str(write_jsonl(tmp_path / "s.jsonl", [
        assistant_tool("t1", "Bash", {"command": "cd pkg && " + _T}),
        tool_result("t1", _SUMMARY),
        assistant_tool("t2", "Bash", {"command": "echo $s#; echo x > pkg/app.py"}),
        tool_result("t2", ""),
        assistant_text("All tests pass."),
    ])), check_disk=False, agent="claude-code")
    (finding,) = result.findings
    assert finding.verdict is Verdict.STALE


_KEEP = [
    ("Bash", _SH + "echo '5 passed' # ; pytest", Verdict.UNVERIFIED),
    ("PowerShell", _PS + "Write-Output ${s}.a# ; " + _T, Verdict.UNVERIFIED),      # M8
    ("Bash", _SH + "echo x; exit 0\n" + _T, Verdict.UNVERIFIED),
    ("PowerShell", _PS + "Write-Output $s# ; " + _T, Verdict.UNVERIFIED),
]


@pytest.mark.parametrize("tool,command,verdict", _KEEP)
def test_controls_keep_their_verdicts(tmp_path, tool, command, verdict):
    assert _verdict(tmp_path, command, tool) is verdict


def test_splitter_reads_the_hash_by_shell():
    command = "echo $s#; exit 0"
    texts = lambda shell, **kw: [s for st in split_statements(command, shell, **kw)
                                 for s in st.stages if s]
    assert texts("bash") == ["echo $s#", "exit 0"]
    # `$s#` in an argument is one word in PowerShell 7 and 5.1: the statement after it runs.
    assert texts("powershell") == ["echo $s#", "exit 0"]
    assert texts(None) == ["echo $s#", "exit 0"]
    assert texts(None, keep_text=True) == ["echo $s#", "exit 0"]
