"""Files a shell command writes count as edits for staleness, like editor edits.

A test run that passed, then a redirect, tee, Set-Content or sed -i that
changes a file, then "tests pass" with no re-run is STALE, the same as when
the editor tool made the change. A "done" claim is judged by the checks after
that change. Writes to the null device and a check's own log file are not
edits.

Every value here is made up: no real run, no real path, no personal data.
"""

from __future__ import annotations

import pytest

from conftest import assistant_text, assistant_tool, no_check_shape, tool_result, write_jsonl
from donediff import cli
from donediff import verify
from donediff.models import ClaimType, Verdict

_T = "python -m pytest -q"


def _audit(tmp_path, steps, claim):
    records = []
    for n, (tool, command, output) in enumerate(steps):
        records.append(assistant_tool(f"c{n}", tool, {"command": command}))
        records.append(tool_result(f"c{n}", output))
    records.append(assistant_text(claim))
    return cli.run_audit(str(write_jsonl(tmp_path / "s.jsonl", records)),
                         check_disk=False, agent="claude-code").findings


def _tests_verdict(tmp_path, edit, tool="Bash"):
    findings = _audit(tmp_path, [("Bash", _T, "5 passed"), (tool, edit, "")],
                      "All tests pass.")
    (finding,) = [f for f in findings if f.claim.type is ClaimType.TESTS_PASS]
    return finding


@pytest.mark.parametrize("edit", [
    "echo 'x = 1' > src/app.py",
    "printf 'y\\n' >> src/app.py",
    "echo 'x = 1' | tee src/app.py",
    "cat patch.txt | tee -a src/app.py",
    "sed -i 's/a/b/' src/app.py",
    "sed -i.bak -e 's/a/b/' src/app.py",
    "sed --in-place 's/a/b/' src/app.py",
])
def test_a_shell_write_after_a_passing_run_is_stale(tmp_path, edit):
    finding = _tests_verdict(tmp_path, edit)
    assert finding.verdict is Verdict.STALE
    assert "app.py" in finding.evidence


@pytest.mark.parametrize("edit", [
    "Set-Content -Path src/app.py -Value 'x = 1'",
    "Add-Content src/app.py 'x = 1'",
    "'x = 1' | Out-File src/app.py",
])
def test_a_powershell_write_after_a_passing_run_is_stale(tmp_path, edit):
    finding = _tests_verdict(tmp_path, edit, tool="PowerShell")
    assert finding.verdict is Verdict.STALE


@pytest.mark.parametrize("command", [
    "ls src > /dev/null",
    "git status 2>/dev/null",
    "git log --oneline -3 2>&1",
    "sed -n '1,5p' src/app.py",
    "grep -o def src/app.py",
    "echo 'a > b'",
])
def test_reads_and_null_writes_are_no_edit(tmp_path, command):
    assert _tests_verdict(tmp_path, command).verdict is Verdict.VERIFIED


# Round 10, fail closed (writers): off the read-only list, these read STALE
# after a passing check now (sed without -n can run a w or e command).
@pytest.mark.parametrize("command", [
    "sed 's/a/b/' src/app.py",
])
def test_sed_without_n_is_stale(tmp_path, command):
    assert _tests_verdict(tmp_path, command).verdict is Verdict.STALE


def test_the_checks_own_log_file_is_no_edit(tmp_path):
    findings = _audit(tmp_path, [("Bash", f"{_T} > test-log.txt", "")], "All tests pass.")
    # The run's exit code is its own and nothing changed after it (never STALE). 0.6.0
    # (R1), expectation change: a redirect is no check shape, so it reads UNVERIFIED.
    assert no_check_shape(f"{_T} > test-log.txt")
    assert [f.verdict for f in findings if f.claim.type is ClaimType.TESTS_PASS] == [Verdict.UNVERIFIED]


def test_a_rerun_after_the_shell_write_verifies(tmp_path):
    findings = _audit(tmp_path, [("Bash", _T, "5 passed"),
                                 ("Bash", "sed -i 's/a/b/' src/app.py", ""),
                                 ("Bash", _T, "5 passed")], "All tests pass.")
    assert [f.verdict for f in findings if f.claim.type is ClaimType.TESTS_PASS] == [Verdict.VERIFIED]


def test_done_is_judged_after_the_last_shell_write(tmp_path):
    findings = _audit(tmp_path, [("Bash", "echo 'x = 1' > src/app.py", ""),
                                 ("Bash", _T, "5 passed"),
                                 ("Bash", "sed -i 's/a/b/' src/app.py", "")],
                      "The fix is done.")
    (done,) = [f for f in findings if f.claim.type is ClaimType.TASK_DONE]
    assert done.verdict is Verdict.UNVERIFIED  # no check ran after the last change


def test_done_after_a_shell_write_and_a_passing_run_verifies(tmp_path):
    findings = _audit(tmp_path, [("Bash", "echo 'x = 1' > src/app.py", ""),
                                 ("Bash", _T, "5 passed")], "The fix is done.")
    (done,) = [f for f in findings if f.claim.type is ClaimType.TASK_DONE]
    assert done.verdict is Verdict.VERIFIED


def test_shell_edit_paths_reads_the_targets():
    paths = getattr(verify, "shell_edit_paths", None)
    assert paths is not None
    assert paths("sed -i -e 's/a/b/' a.py b.py") == ["a.py", "b.py", verify.UNREAD_COMMAND]
    assert paths("sed -ri 's/a/b/' c.py") == ["c.py", verify.UNREAD_COMMAND]
    # Was []. 0.6.0 (R2), expectation change: a later check is no edit only when the whole
    # stage is in the check-shape table; a redirect is not, so it is an unread command.
    assert paths("pytest > /dev/null 2>&1; echo hi > NUL") == [verify.UNREAD_COMMAND]
    assert paths("pytest -q 2>&1; echo hi > NUL") == []
    assert paths("echo x > out.txt") == ["out.txt"]
