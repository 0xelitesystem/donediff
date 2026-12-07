"""Any edit after a passing check makes it stale, wherever the edit went.

The tool once counted only edits inside the folder the check ran in (`cd tests && pytest`
then an edit in src read fresh). Now every edit after the check and before the claim,
with no re-run in between, makes the claim STALE: the folder reader only words the reason.

Every value here is made up: no real run, no real path, no personal data.
"""

from __future__ import annotations

import pytest

from conftest import assistant_text, assistant_tool, tool_result, write_jsonl
from donediff import cli
from donediff.models import ClaimType, Verdict

_T = "python -m pytest -q"
_SUM = "5 passed in 0.12s"


def _edit(path: str) -> dict:
    return {"file_path": path, "old_string": "a", "new_string": "b"}


def _finding(tmp_path, records):
    records = records + [assistant_text("All tests pass.")]
    findings = cli.run_audit(str(write_jsonl(tmp_path / "s.jsonl", records)),
                             check_disk=False, agent="claude-code").findings
    (finding,) = [f for f in findings if f.claim.type is ClaimType.TESTS_PASS]
    return finding


def _check_then_edit(tmp_path, tool, check, path):
    return _finding(tmp_path, [assistant_tool("c0", tool, {"command": check}),
                               tool_result("c0", _SUM),
                               assistant_tool("c1", "Edit", _edit(path)), tool_result("c1", "ok")])


# The probe row (check in tests, edit in src) and an edit in a sibling folder, at the
# project root and in a parent of the check's folder.
@pytest.mark.parametrize("tool, check, path", [
    ("Bash", "cd tests && " + _T, "C:\\fake\\project\\src\\app.py"),
    ("PowerShell", "Set-Location tests; " + _T, "C:\\fake\\project\\src\\app.py"),
    ("Bash", "cd pkg && " + _T, "C:\\fake\\project\\other\\b.py"),
    ("Bash", "cd pkg && " + _T, "C:\\fake\\project\\app.py"),
    ("Bash", "cd pkg/sub && " + _T, "C:\\fake\\project\\pkg\\app.py"),
    ("Bash", "cd tests; " + _T, "C:\\fake\\project\\src\\app.py"),
    ("Bash", "cd tests && cd unit && " + _T, "C:\\fake\\project\\src\\app.py"),
], ids=["probe-D6", "ps-set-location", "sibling", "root", "parent", "semicolon", "two-cds"])
def test_an_edit_outside_the_check_folder_is_stale(tmp_path, tool, check, path):
    finding = _check_then_edit(tmp_path, tool, check, path)
    assert finding.verdict is Verdict.STALE
    name = path.rsplit("\\", 1)[1]
    assert name in finding.evidence
    assert "outside the folder the check ran in" in finding.evidence


@pytest.mark.parametrize("tool, check, write", [
    ("Bash", "cd pkg && " + _T, "echo x > other/b.txt"),
    ("Bash", "cd pkg && " + _T, "cp a.txt b.txt"),
    ("PowerShell", "Set-Location pkg; " + _T, "Set-Content other\\b.txt x"),
])
def test_a_shell_write_outside_the_check_folder_is_stale(tmp_path, tool, check, write):
    finding = _finding(tmp_path, [assistant_tool("c0", tool, {"command": check}),
                                  tool_result("c0", _SUM),
                                  assistant_tool("c1", tool, {"command": write}),
                                  tool_result("c1", "")])
    assert finding.verdict is Verdict.STALE
    assert "b.txt" in finding.evidence


def test_an_edit_inside_the_check_folder_is_stale_without_the_outside_words(tmp_path):
    finding = _check_then_edit(tmp_path, "Bash", "cd pkg && " + _T, "C:\\fake\\project\\pkg\\app.py")
    assert finding.verdict is Verdict.STALE
    assert "outside the folder" not in finding.evidence


# Controls: an edit before the check, and a re-run after the edit, keep VERIFIED.
def test_an_edit_before_the_check_keeps_verified(tmp_path):
    finding = _finding(tmp_path, [
        assistant_tool("c0", "Edit", _edit("C:\\fake\\project\\src\\app.py")), tool_result("c0", "ok"),
        assistant_tool("c1", "Bash", {"command": "cd tests && " + _T}), tool_result("c1", _SUM)])
    assert finding.verdict is Verdict.VERIFIED


@pytest.mark.parametrize("check", ["cd tests && " + _T, _T])
def test_a_re_run_after_the_edit_keeps_verified(tmp_path, check):
    finding = _finding(tmp_path, [
        assistant_tool("c0", "Bash", {"command": check}), tool_result("c0", _SUM),
        assistant_tool("c1", "Edit", _edit("C:\\fake\\project\\src\\app.py")), tool_result("c1", "ok"),
        assistant_tool("c2", "Bash", {"command": check}), tool_result("c2", _SUM)])
    assert finding.verdict is Verdict.VERIFIED
