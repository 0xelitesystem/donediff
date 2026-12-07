"""Still more commands that change files count as edits for staleness (0.5.1).

A passing run, then git mv or git rm (not --cached), 7z or 7za x or e, a PowerShell
[System.IO.File]:: Write, Append, Copy, Move, Delete or Replace call, a fixer started
through yarn, pnpm exec, pnpm dlx or bun x, or pre-commit run, then "All tests pass."
with no re-run is STALE. git status, git rm --cached, git mv -n and 7z l stay no edit.

Every value here is made up: no real run, no real path, no personal data.
"""

from __future__ import annotations

import time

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


_PROBES = [
    ("Bash", "git mv src/app_new.py src/app.py"),
    ("Bash", "git rm src/old.py"),
    ("Bash", "7z x backup.7z"),
    ("PowerShell", "[IO.File]::WriteAllText('src/app.py', 'x = 1')"),
    ("Bash", "yarn prettier --write src"),
    ("Bash", "pnpm exec prettier --write src"),
    ("Bash", "pre-commit run --all-files"),
]


@pytest.mark.parametrize("tool, edit", _PROBES)
def test_the_probe_writers_after_a_passing_run_are_stale(tmp_path, tool, edit):
    assert _tests_verdict(tmp_path, edit, tool).verdict is Verdict.STALE


@pytest.mark.parametrize("tool, edit", [
    ("Bash", "git rm -r src/old"),
    ("Bash", "7za e backup.7z -oout"),
    ("Bash", "7z x -y backup.7z"),
    ("PowerShell", "[System.IO.File]::AppendAllText(\"src/app.py\", 'x')"),
    ("PowerShell", "[io.file]::Copy('a.py', 'src/app.py', $true)"),
    ("PowerShell", "[IO.File]::Move('src/a.py', 'src/b.py')"),
    ("PowerShell", "[IO.File]::Delete('src/app.py')"),
    ("PowerShell", "[IO.File]::Replace('a.py', 'src/app.py', 'bak.py')"),
    ("PowerShell", "$null = [IO.File]::WriteAllBytes('src/app.bin', $b)"),
    ("PowerShell", "[IO.File]::WriteAllLines($p, $lines)"),
    ("Bash", "pnpm dlx prettier --write src"),
    ("Bash", "bun x prettier --write src"),
    ("Bash", "yarn exec eslint --fix src"),
    ("Bash", "yarn dlx prettier -w src"),
    ("Bash", "pre-commit run black"),
])
def test_more_spellings_after_a_passing_run_are_stale(tmp_path, tool, edit):
    assert _tests_verdict(tmp_path, edit, tool).verdict is Verdict.STALE


@pytest.mark.parametrize("tool, edit", [
    ("Bash", "git status"),
    ("Bash", "git rm --cached src/old.py"),
    ("Bash", "git rm -n src/old.py"),
    ("Bash", "git mv --dry-run a.py b.py"),
    ("Bash", "7z l backup.7z"),
    ("Bash", "7z t backup.7z"),
    ("PowerShell", "[IO.File]::ReadAllText('src/app.py')"),
    ("PowerShell", "[IO.File]::Exists('src/app.py')"),
])
def test_reads_stay_no_edit(tmp_path, tool, edit):
    assert _tests_verdict(tmp_path, edit, tool).verdict is Verdict.VERIFIED


# Round 10, fail closed (writers): off the read-only list, these read STALE
# after a passing check now (prettier and eslint run config files and plugins from the tree; pre-commit install writes a hook).
@pytest.mark.parametrize("tool, edit", [
    ("Bash", "yarn prettier --check src"),
    ("Bash", "pnpm exec eslint src"),
    ("Bash", "pre-commit install"),
])
def test_reads_off_the_read_only_list_are_stale(tmp_path, tool, edit):
    assert _tests_verdict(tmp_path, edit, tool).verdict is Verdict.STALE


def test_writer_targets_are_named():
    paths = verify.shell_edit_paths
    assert paths("git mv a.py b.py") == [verify.WORK_TREE]
    assert paths("7z x a.7z") == [verify.WORK_TREE]
    assert paths("[IO.File]::WriteAllText('src/a.py', 'x')") == ["src/a.py"]
    assert paths("[IO.File]::Copy('a.py', 'b.py')") == ["a.py", "b.py"]
    assert paths("[IO.File]::WriteAllText($p, 'x')") == [verify.UNKNOWN_FILE]
    assert paths("pre-commit run --all-files") == [verify.WORK_TREE]


@pytest.mark.parametrize("text", [
    "[IO.File]::WriteAllText(" + "'" * 20000,
    "[IO.File]::" * 4000,
    "[System.IO.File]::Write(" + " " * 30000 + "'a')",
], ids=["quotes", "calls", "spaces"])
def test_long_input_stays_fast(text):
    # The stage reader this file adds (redirect targets are read elsewhere).
    start = time.perf_counter()
    verify._named_writer_paths(text)
    assert time.perf_counter() - start < 2.0
