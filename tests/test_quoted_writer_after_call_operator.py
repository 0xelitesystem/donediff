"""A PowerShell writer named in quotes after `&` or `.` (0.5.1).

`'x' | & 'Tee-Object' pkg/app.py`, `& 'Out-File' pkg/app.py` and `. 'Tee-Object' ...`
write pkg/app.py in PowerShell 5.1 and 7, but the quoted name was blanked out with the
other quoted text before the scan for writers, so after a check run in `pkg` the claim
read VERIFIED. Now a stage that starts with a quoted plain name, after `&` or `.` or not,
is read with the name unquoted (`& 'Tee-Object'` as `Tee-Object`). A writer named
without quotes still counts as before.

Every value here is made up: no real run, no real path, no personal data.
"""

from __future__ import annotations

import time

import pytest

from conftest import assistant_text, assistant_tool, tool_result, write_jsonl
from donediff import cli
from donediff.models import Verdict
from donediff.verify import shell_edit_paths

_T = "python -m pytest -q"
_SUMMARY = "5 passed in 0.12s"
_CHECK = {"PowerShell": "Set-Location pkg; " + _T, "Bash": "cd pkg && " + _T}


def _verdict(tmp_path, tool, write):
    result = cli.run_audit(str(write_jsonl(tmp_path / "s.jsonl", [
        assistant_tool("t1", tool, {"command": _CHECK[tool]}),
        tool_result("t1", _SUMMARY),
        assistant_tool("t2", tool, {"command": write}),
        tool_result("t2", ""),
        assistant_text("All tests pass."),
    ])), check_disk=False, agent="claude-code")
    (finding,) = result.findings
    return finding.verdict


_RED = [
    "'x' | & 'Out-File' pkg/app.py",
    "& 'Set-Content' pkg/app.py x",
    "'x' | & \"Tee-Object\" pkg/app.py",
    "'x' | . 'Tee-Object' pkg/app.py",
    "'x' | & 'Tee-Object' pkg/app.py",
    "'x' | & 'Tee-Object' ('pkg/app.py')",
]


@pytest.mark.parametrize("write", _RED)
def test_quoted_writer_after_call_operator_is_stale(tmp_path, write):
    assert _verdict(tmp_path, "PowerShell", write) is Verdict.STALE


@pytest.mark.parametrize("write", ["'x' | Out-File pkg/app.py",
                                   "'x' | & (Get-Command Tee-Object) pkg/app.py"])
def test_controls_stay_stale(tmp_path, write):
    assert _verdict(tmp_path, "PowerShell", write) is Verdict.STALE


def test_quoted_writer_names_its_target():
    assert "pkg/app.py" in shell_edit_paths("'x' | & 'Out-File' pkg/app.py")


def test_quoted_text_that_is_not_a_writer_writes_nothing(tmp_path):
    assert _verdict(tmp_path, "PowerShell", "& 'Write-Output' pkg/app.py") is Verdict.VERIFIED


def test_long_quoted_names_read_fast():
    started = time.perf_counter()
    shell_edit_paths("& '" + "a" * 32000 + "' x")
    shell_edit_paths("& '" + "a" * 32000)
    shell_edit_paths("'a' " * 8000)
    assert time.perf_counter() - started < 5
