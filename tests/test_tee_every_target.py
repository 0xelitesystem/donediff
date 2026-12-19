"""Every file `tee` names counts as a write target (0.6.0).

`echo x | tee a.txt pkg/app.py` writes both files, and so do `tee -a /dev/null
pkg/app.py` and `tee >(cat) pkg/app.py`, but only the first word after `tee` was read
as its target, so after a check run in `pkg` the claim read VERIFIED. Now every word
after `tee` (or `Tee-Object`) that is not an option counts as a target; a process
substitution such as `>(cat)` is no file and is skipped, and a redirection keeps its own
reading.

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
    "echo x | tee a.txt pkg/app.py",
    "echo x | tee -a /dev/null pkg/app.py",
    "echo x | tee >(cat) pkg/app.py",
    "echo x | tee /dev/null pkg/app.py",
    "echo x | tee >(cat -n) 'pkg/app.py'",
]


@pytest.mark.parametrize("write", _RED)
def test_every_tee_target_counts(tmp_path, write):
    assert _verdict(tmp_path, "Bash", write) is Verdict.STALE


def test_second_redirect_stays_stale(tmp_path):
    assert _verdict(tmp_path, "Bash", "echo x > /dev/null > pkg/app.py") is Verdict.STALE


def test_tee_to_no_file_writes_nothing(tmp_path):
    assert _verdict(tmp_path, "Bash", "echo x | tee -a /dev/null") is Verdict.VERIFIED


def test_tee_targets_are_named():
    paths = shell_edit_paths("echo x | tee a.txt >(cat) b.txt 2>/dev/null")
    assert "a.txt" in paths and "b.txt" in paths


def test_many_tee_words_read_fast():
    started = time.perf_counter()
    shell_edit_paths("echo x | tee " + "a " * 16000)
    shell_edit_paths("echo x | tee " + "tee " * 8000)
    shell_edit_paths("echo x | tee " + ">(" * 10000)
    assert time.perf_counter() - started < 5
