"""More commands that change files count as edits for staleness (0.5.1).

A passing run, then git switch, rebase, cherry-pick, revert or am, an archive
extracted (tar -x, unzip, Expand-Archive), rsync, ln, truncate, Rename-Item, the
PowerShell aliases sc, ac, ni and rni, or a formatter or fixer that writes (black,
ruff --fix, ruff format, prettier --write, eslint --fix, cargo fmt, gofmt -w),
then "All tests pass." with no re-run is STALE. The read-only forms (black
--check, prettier --check, unzip -l, tar -t, rsync -n) stay no edit.
Scripts and build steps (python tools/x.py, make) are not read: the limits list
says so.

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


# The probe set's writers that a command line names (scripts and make are not).
_WRITERS = [
    ("Bash", "git switch feature"),
    ("Bash", "git rebase main"),
    ("Bash", "git cherry-pick abc1234"),
    ("Bash", "git revert --no-edit HEAD"),
    ("Bash", "git am fix.patch"),
    ("Bash", "tar -xzf backup.tgz"),
    ("Bash", "unzip -o backup.zip"),
    ("Bash", "rsync -a backup/ src/"),
    ("Bash", "ln -sf ../backup/app.py src/app.py"),
    ("Bash", "truncate -s 0 src/app.py"),
    ("PowerShell", "Rename-Item src/app_new.py app.py"),
    ("PowerShell", "sc src/app.py 'x = 1'"),
    ("PowerShell", "ni src/app.py -Value 'x = 1' -Force"),
    ("Bash", "black ."),
    ("Bash", "ruff check --fix ."),
    ("Bash", "prettier --write src"),
    ("Bash", "eslint --fix src"),
    ("Bash", "cargo fmt"),
    ("Bash", "gofmt -w ."),
]


@pytest.mark.parametrize("tool, edit", _WRITERS)
def test_a_named_writer_after_a_passing_run_is_stale(tmp_path, tool, edit):
    assert _tests_verdict(tmp_path, edit, tool).verdict is Verdict.STALE


@pytest.mark.parametrize("tool, edit", [
    ("Bash", "tar xf backup.tar"),
    ("Bash", "tar --extract -f backup.tar"),
    ("Bash", "ruff format ."),
    ("Bash", "npx prettier -w src"),
    ("Bash", "isort src"),
    ("Bash", "rustfmt src/main.rs"),
    ("Bash", "go fmt ./..."),
    ("Bash", "ln -s ../backup/app.py src/app.py"),
    ("PowerShell", "Expand-Archive backup.zip -DestinationPath src"),
    ("PowerShell", "rni src/app_new.py app.py"),
    ("PowerShell", "ac src/app.py 'x = 1'"),
    ("PowerShell", "New-Item -Path src -Name app.py -ItemType File -Force"),
])
def test_more_spellings_after_a_passing_run_are_stale(tmp_path, tool, edit):
    assert _tests_verdict(tmp_path, edit, tool).verdict is Verdict.STALE


@pytest.mark.parametrize("tool, edit", [
    ("Bash", "black --check ."),
    ("Bash", "black --diff src"),
    ("Bash", "ruff check --no-fix ."),  # 170: bare `ruff check .` may fix (config `fix = true`): STALE now
    ("Bash", "ruff format --check ."),
    ("Bash", "eslint src"),
    ("Bash", "gofmt -l ."),
    ("Bash", "isort --check-only src"),
    ("Bash", "unzip -l backup.zip"),
    ("Bash", "tar -tzf backup.tgz"),
    ("Bash", "rsync -an backup/ src/"),
    ("Bash", "git switch --help"),
    ("Bash", "git rebase --show-current-patch"),
    ("PowerShell", "Get-Item src/app.py"),
])
def test_reads_stay_no_edit(tmp_path, tool, edit):
    assert _tests_verdict(tmp_path, edit, tool).verdict is Verdict.VERIFIED


# Round 10, fail closed (writers): off the read-only list, these read STALE
# after a passing check now (prettier runs a config file from the tree, cargo an alias).
@pytest.mark.parametrize("tool, edit", [
    ("Bash", "prettier --check src"),
    ("Bash", "cargo fmt --check"),
])
def test_reads_off_the_read_only_list_are_stale(tmp_path, tool, edit):
    assert _tests_verdict(tmp_path, edit, tool).verdict is Verdict.STALE


def test_writer_targets_are_named():
    paths = verify.shell_edit_paths
    assert paths("rsync -a backup/ src/") == ["src/", verify.UNREAD_COMMAND]
    assert paths("ln -sf a.py b.py") == ["b.py"]
    assert paths("truncate -s 0 a.py b.py") == ["a.py", "b.py"]
    assert sorted(paths("Rename-Item src/a.py b.py")) == ["src/a.py", "src/b.py"]
    assert paths("sc a.py 'x'") == ["a.py"]
    assert paths("ni a.py -Value 'x'") == ["a.py"]
    assert paths("New-Item -Path src -Name a.py") == ["src/a.py"]
    assert paths("git switch main") == [verify.WORK_TREE]
    assert paths("tar -xf a.tar -C out") == ["out", verify.UNREAD_COMMAND]
    assert paths("unzip a.zip -d out") == ["out", verify.UNREAD_COMMAND]
