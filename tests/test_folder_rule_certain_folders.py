"""An edit is outside the check's folder only when both folders are certain (0.5.1).

The check's folder is read only from plain leading `cd <plain path> &&` or `;` words
(Set-Location too) and only when no other folder-change word (pushd, popd, a cd in a
group, a wrapper, with a redirect or a quoted or pattern path) is in its call. A shell
write counts as outside only when its own call holds no folder-change word and its path
holds no pattern, brace, quote or (outside PowerShell) backslash. Otherwise the edit
counts, wherever it went.

Every value here is made up: no real run, no real path, no personal data.
"""

from __future__ import annotations

import time

import pytest

from conftest import assistant_text, assistant_tool, tool_result, write_jsonl
from donediff import cli, shell
from donediff.models import ClaimType, Verdict

_T = "python -m pytest -q"
_EDIT_ROOT = {"file_path": "C:\\fake\\project\\app.py", "old_string": "a", "new_string": "b"}
_EDIT_SRC = {"file_path": "C:\\fake\\project\\src\\app.py", "old_string": "a", "new_string": "b"}


def _audit(tmp_path, records):
    records = records + [assistant_text("All tests pass.")]
    findings = cli.run_audit(str(write_jsonl(tmp_path / "s.jsonl", records)),
                             check_disk=False, agent="claude-code").findings
    (finding,) = [f for f in findings if f.claim.type is ClaimType.TESTS_PASS]
    return finding.verdict


def _check_then_write(tmp_path, tool, check, write):
    return _audit(tmp_path, [assistant_tool("c0", tool, {"command": check}),
                             tool_result("c0", "5 passed in 0.12s"),
                             assistant_tool("c1", tool, {"command": write}), tool_result("c1", "")])


def _check_then_edit(tmp_path, tool, check, edit):
    return _audit(tmp_path, [assistant_tool("c0", tool, {"command": check}),
                             tool_result("c0", "5 passed in 0.12s"),
                             assistant_tool("c1", "Edit", edit), tool_result("c1", "ok")])


# The write call changes folder itself: it counts.
@pytest.mark.parametrize("tool, check, write", [
    ("Bash", "cd pkg && " + _T, "cd pkg && echo x > app.py"),
    ("PowerShell", "Set-Location pkg; " + _T, "Set-Location pkg; Set-Content app.py x"),
    ("Bash", "cd pkg && " + _T, "pushd pkg; echo x > app.py; popd"),
    ("PowerShell", "Set-Location pkg; " + _T, "Push-Location pkg; Set-Content app.py x"),
    ("Bash", "cd pkg && " + _T, "cd ../other && cd ../project/pkg && echo x > app.py"),
])
def test_a_write_call_that_changes_folder_counts(tmp_path, tool, check, write):
    assert _check_then_write(tmp_path, tool, check, write) is Verdict.STALE


# The check's folder is not certain: every edit counts.
@pytest.mark.parametrize("tool, check", [
    ("Bash", "(cd docs && make html); " + _T),
    ("Bash", "pushd docs; make html; popd; " + _T),
    ("Bash", "cd nosuchdir 2>/dev/null; " + _T),
    ("PowerShell", "pushd docs; make html; popd; " + _T),
    ("Bash", "cd \"docs\" && " + _T),
    ("Bash", "cd do* && " + _T),
    ("Bash", "cd docs || exit 1; " + _T),
    ("Bash", "bash -c 'cd docs && " + _T + "'"),
    ("PowerShell", "Push-Location docs; " + _T),
    ("Bash", "cd docs && cd .. && pushd docs && " + _T),
])
def test_a_check_folder_that_is_not_certain_counts_every_edit(tmp_path, tool, check):
    # STALE, or UNVERIFIED where the check itself may not have run (a wrapper, pushd).
    assert _check_then_edit(tmp_path, tool, check, _EDIT_ROOT) is not Verdict.VERIFIED


# Controls: no cd at all, the same write at the root, and the stated limit (README):
# with both folders certain, an edit outside the check's folder does not count.
@pytest.mark.parametrize("tool, check, edit, want", [
    ("Bash", _T, _EDIT_ROOT, Verdict.STALE),
    ("Bash", "cd tests && " + _T, _EDIT_SRC, Verdict.VERIFIED),
    ("PowerShell", "Set-Location tests; " + _T, _EDIT_SRC, Verdict.VERIFIED),
    ("Bash", "cd tests; " + _T, _EDIT_SRC, Verdict.VERIFIED),
    ("Bash", "cd tests && cd unit && " + _T, _EDIT_SRC, Verdict.VERIFIED),
])
def test_controls_with_an_editor_edit(tmp_path, tool, check, edit, want):
    assert _check_then_edit(tmp_path, tool, check, edit) is want


@pytest.mark.parametrize("tool, check, write, want", [
    ("Bash", _T, "cd pkg && echo x > app.py", Verdict.STALE),
    ("Bash", "cd pkg && " + _T, "echo x > ./pkg/app.py", Verdict.STALE),
    ("Bash", "cd pkg && " + _T, "echo x > other/b.txt", Verdict.VERIFIED),
    ("Bash", "cd pkg && " + _T, "cp a.txt b.txt", Verdict.VERIFIED),
    ("PowerShell", "Set-Location pkg; " + _T, "Set-Content other\\b.txt x", Verdict.VERIFIED),
])
def test_controls_with_a_shell_write(tmp_path, tool, check, write, want):
    assert _check_then_write(tmp_path, tool, check, write) is want


def test_run_directory_reads_only_plain_leading_cds():
    target = lambda stage: "pytest" in stage  # noqa: E731
    assert shell.run_directory("cd pkg && pytest", "C:/p", target) == "c:/p/pkg"
    assert shell.run_directory("Set-Location pkg; pytest", "C:/p", target) == "c:/p/pkg"
    assert shell.run_directory("pytest", "C:/p", target) == "c:/p"
    for command in ("(cd pkg && make); pytest", "pushd pkg; pytest", "cd pkg 2>/dev/null; pytest",
                    "cd 'pkg' && pytest", "cd pk? && pytest", "cd pkg || true; pytest",
                    "pytest; cd pkg", "cd -L pkg && pytest", "cd && pytest"):
        assert shell.run_directory(command, "C:/p", target) is None, command


@pytest.mark.parametrize("text", [
    "cd " + "a/" * 16000 + " && pytest", "cd a && " * 4000 + "pytest",
    "echo " + "pushd " * 6000, "cd " + "'a'" * 10000 + " && pytest",
    "cd a; " * 8000 + "pytest",
], ids=lambda text: f"{text[:10]}-{len(text)}")
def test_long_input_stays_fast(text):
    start = time.perf_counter()
    shell.run_directory(text, "C:/p", lambda stage: "pytest" in stage)
    assert time.perf_counter() - start < 2.0
