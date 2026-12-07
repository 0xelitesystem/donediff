"""Common commands that change files count as edits for staleness.

A passing run, then cp, mv, git checkout, git apply, patch, perl -pi,
awk -i inplace, dd of=, rm, a python -c one-liner that writes, Copy-Item or
Remove-Item, then "All tests pass." with no re-run is STALE. Commands that
change the whole work tree (patch, git apply, checkout, restore, stash,
reset --hard, merge, pull) and interpreter one-liners that write an unknown
file count as edits of the work tree, failing closed.

Every value here is made up: no real run, no real path, no personal data.
"""

from __future__ import annotations

import pytest

from conftest import assistant_text, assistant_tool, tool_result, write_jsonl
from donediff import cli, verify
from donediff.models import ClaimType, Verdict

_T = "python -m pytest -q"


def _tests_verdict(tmp_path, edit, tool="Bash"):
    records = []
    for n, (name, command, output) in enumerate([("Bash", _T, "5 passed"), (tool, edit, "")]):
        records.append(assistant_tool(f"c{n}", name, {"command": command}))
        records.append(tool_result(f"c{n}", output))
    records.append(assistant_text("All tests pass."))
    findings = cli.run_audit(str(write_jsonl(tmp_path / "s.jsonl", records)),
                             check_disk=False, agent="claude-code").findings
    (finding,) = [f for f in findings if f.claim.type is ClaimType.TESTS_PASS]
    return finding


# The twelve writers of the probe set, each after a passing run.
_WRITERS = [
    ("Bash", "cp backup/app.py src/app.py"),
    ("Bash", "mv src/app_new.py src/app.py"),
    ("Bash", "git checkout -- src/app.py"),
    ("Bash", "git apply fix.diff"),
    ("Bash", "patch -p1 < fix.diff"),
    ("Bash", "perl -pi -e 's/a/b/' src/app.py"),
    ("Bash", "awk -i inplace '{print}' src/app.py"),
    ("Bash", "dd if=backup/app.py of=src/app.py"),
    ("Bash", "rm src/app.py"),
    ("Bash", "python -c \"open('src/app.py', 'w').write('x = 1')\""),
    ("PowerShell", "Copy-Item backup/app.py src/app.py"),
    ("PowerShell", "Remove-Item src/app.py"),
]


@pytest.mark.parametrize("tool, edit", _WRITERS)
def test_a_named_writer_after_a_passing_run_is_stale(tmp_path, tool, edit):
    assert _tests_verdict(tmp_path, edit, tool).verdict is Verdict.STALE


@pytest.mark.parametrize("tool, edit", [
    ("Bash", "git restore src/app.py"),
    ("Bash", "git stash"),
    ("Bash", "git reset --hard HEAD"),
    ("Bash", "git merge feature"),
    ("Bash", "git pull"),
    ("Bash", "node -e \"require('fs').writeFileSync('src/app.js', 'x')\""),
    ("Bash", "mv -f src/a.py src/b.py"),
    ("Bash", "cp -t src backup/app.py"),
    ("Bash", "install -m 644 backup/app.py src/app.py"),
    ("Bash", "rm -rf build"),
    ("PowerShell", "Move-Item src/a.py src/b.py"),
    ("PowerShell", "Copy-Item -Path backup/app.py -Destination src/app.py"),
    ("PowerShell", "del src/app.py"),
    ("PowerShell", "iex \"Set-Content src/app.py 'x = 1'\""),
])
def test_more_writers_after_a_passing_run_are_stale(tmp_path, tool, edit):
    assert _tests_verdict(tmp_path, edit, tool).verdict is Verdict.STALE


@pytest.mark.parametrize("tool, edit", [
    ("Bash", "git status"),
    ("Bash", "git diff src/app.py"),
    ("Bash", "git stash list"),
    ("Bash", "git apply --check fix.diff"),
    ("Bash", "patch --dry-run -p1 < fix.diff"),
    ("Bash", "cat src/app.py"),
    ("Bash", "echo cp a b"),
    ("PowerShell", "Get-Content src/app.py"),
])
def test_reads_stay_no_edit(tmp_path, tool, edit):
    assert _tests_verdict(tmp_path, edit, tool).verdict is Verdict.VERIFIED


# Round 10, fail closed (writers): off the read-only list, these read STALE
# after a passing check now (they run code from their own program text).
@pytest.mark.parametrize("tool, edit", [
    ("Bash", "perl -ne 'print if /x/' src/app.py"),
    ("Bash", "awk '{print}' src/app.py"),
    ("Bash", "python -c \"print(open('src/app.py').read())\""),
    ("Bash", "node -e \"console.log(1)\""),
])
def test_reads_off_the_read_only_list_are_stale(tmp_path, tool, edit):
    assert _tests_verdict(tmp_path, edit, tool).verdict is Verdict.STALE


def test_writer_targets_are_named():
    paths = verify.shell_edit_paths
    assert paths("cp a.py b.py") == ["b.py"]
    assert paths("cp -t dest a.py") == ["dest"]
    assert sorted(paths("mv a.py b.py")) == ["a.py", "b.py"]
    assert paths("dd if=a of=b.bin bs=1") == ["b.bin"]
    assert paths("perl -pi -e 's/a/b/' x.pl y.pl") == ["x.pl", "y.pl", verify.UNREAD_COMMAND]
    assert paths("awk -i inplace '{print}' z.txt") == ["z.txt", verify.UNREAD_COMMAND]
    assert paths("rm -f a.py b.py") == ["a.py", "b.py"]
    assert paths("Remove-Item -Path a.py -Force") == ["a.py"]
    assert paths("Copy-Item -Path a.py -Destination b.py") == ["b.py"]


def test_a_long_one_liner_is_read_in_linear_time():
    import time
    started = time.perf_counter()
    verify.shell_edit_paths('python -c "' + "open(" * 20000 + '"')
    verify.shell_edit_paths("perl -e 'open" + " " * 50000 + "'")
    assert time.perf_counter() - started < 5
