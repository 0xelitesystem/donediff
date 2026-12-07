"""A PowerShell write target glued by `:` or after a backtick line continuation is read (0.5.1).

`Set-Content -Path:'pkg/app.py' -Value x` and `'x' | Out-File -FilePath:pkg/app.py`
write pkg/app.py, and so does `Set-Content` with a backtick at the end of the line and
`-Path 'pkg/app.py' -Value x` on the next: PowerShell joins the two lines. donediff read
`:` or the backtick as the target, a file in the root, so after a check run in `pkg`
the claim read VERIFIED. A target with no path text in it now counts as an edit of the
work tree.

Every value here is made up: no real run, no real path, no personal data.
"""

from __future__ import annotations

import time

import pytest

from conftest import assistant_text, assistant_tool, tool_result, write_jsonl
from donediff import cli
from donediff.models import Verdict
from donediff.verify import UNREAD_COMMAND, shell_edit_paths

_T = "python -m pytest -q"
_SUMMARY = "5 passed in 0.12s"
_G30 = " " * 30
_CHECK = {"PowerShell": "Set-Location pkg; " + _T, "Bash": "cd pkg && " + _T}


def _verdict(tmp_path, tool, write, check=None):
    result = cli.run_audit(str(write_jsonl(tmp_path / "s.jsonl", [
        assistant_tool("t1", tool, {"command": check or _CHECK[tool]}),
        tool_result("t1", _SUMMARY),
        assistant_tool("t2", tool, {"command": write}),
        tool_result("t2", ""),
        assistant_text("All tests pass."),
    ])), check_disk=False, agent="claude-code")
    (finding,) = result.findings
    return finding.verdict


_RED = [
    "Set-Content -Path:'pkg/app.py' -Value x",
    "'x' | Out-File -FilePath:pkg/app.py",
    "Set-Content `\n-Path 'pkg/app.py' -Value x",
    "Set-Content `\r\n-Path 'pkg/app.py' -Value x",
    "Set-Content -LiteralPath:'pkg/app.py' -Value x",
    "Out-File -LiteralPath pkg/app.py -InputObject x",
]


@pytest.mark.parametrize("write", _RED)
def test_colon_and_continued_targets_make_the_claim_stale(tmp_path, write):
    assert _verdict(tmp_path, "PowerShell", write) is Verdict.STALE


_STILL_STALE = [
    ("PowerShell", "'x' | Out-File" + _G30 + "-FilePath 'pkg/app.py'"),                  # W1
    ("PowerShell", "Set-Content" + _G30 + "-Path 'pkg/app.py' -Value x"),                 # W2
    ("PowerShell", "'x' | Out-File" + "\t" * 30 + "-FilePath 'pkg/app.py'"),              # W3
    ("PowerShell", "Write-Output x | Add-Content" + _G30 + "-Path \"pkg/app.py\""),       # W4
    ("PowerShell", "Set-Content -Path 'pkg/app.py' -Value x"),
]


@pytest.mark.parametrize("tool,write", _STILL_STALE)
def test_known_targets_stay_stale(tmp_path, tool, write):
    assert _verdict(tmp_path, tool, write) is Verdict.STALE


def test_a_root_target_is_read_as_before():
    assert shell_edit_paths("Set-Content -Path 'a.txt' x") == ["a.txt"]
    assert shell_edit_paths("Set-Content -Path:'a.txt' x") == ["a.txt", UNREAD_COMMAND]


def test_many_quotes_stay_fast():
    start = time.perf_counter()
    shell_edit_paths("echo " + "'" * 80000)
    shell_edit_paths("Set-Content " + "`\n" * 20000 + "-Path 'a.txt' x")
    assert time.perf_counter() - start < 1.0
