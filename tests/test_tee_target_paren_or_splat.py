"""`tee` or `Tee-Object` with a target in parentheses or a splatted table (0.6.0).

In PowerShell `tee` is an alias of Tee-Object, so `'x' | tee ('pkg/app.py')` writes
pkg/app.py; donediff read `(` as the file name and, after a check run in `pkg`, the claim
read VERIFIED. `Tee-Object -FilePath ('pkg/app.py')` and `Tee-Object @p` read STALE only
because `tee` matched the start of `Tee-Object` and its `-Object` part was read as a flag
target. Now `tee` and `Tee-Object` count by name: after either one, a target that starts
with `(` or `@` counts as an edit of the work tree, in every shell (in bash a `(` there is
a syntax error, and `@p` is a file in the work tree).

Every value here is made up: no real run, no real path, no personal data.
"""

from __future__ import annotations

import time

import pytest

from conftest import assistant_text, assistant_tool, tool_result, write_jsonl
from donediff import cli
from donediff.models import Verdict
from donediff.verify import UNREAD_COMMAND, WORK_TREE, shell_edit_paths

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
    "'x' | tee ('pkg/app.py')",
    "'x' | tee -a ('pkg/app.py')",
    "'x' | TEE ('pkg/' + 'app.py')",
    "$p = @{FilePath='pkg/app.py'}; 'x' | tee @p",
]


@pytest.mark.parametrize("write", _RED)
def test_tee_paren_or_splat_target_makes_the_claim_stale(tmp_path, write):
    assert _verdict(tmp_path, "PowerShell", write) is Verdict.STALE


_STILL_STALE = [
    ("PowerShell", "'x' | Tee-Object -FilePath ('pkg/app.py')"),
    ("PowerShell", "$p = @{FilePath='pkg/app.py'}; 'x' | Tee-Object @p"),
    ("PowerShell", "'x' | Tee-Object -FilePath 'pkg/app.py'"),
    ("PowerShell", "'x' | Tee-Object 'pkg/app.py'"),
    ("PowerShell", "'x' | tee 'pkg/app.py'"),
    ("Bash", "echo x | tee pkg/app.py"),
    ("Bash", "echo x | tee -a 'pkg/app.py'"),
]


@pytest.mark.parametrize("tool,write", _STILL_STALE)
def test_known_tee_targets_stay_stale(tmp_path, tool, write):
    assert _verdict(tmp_path, tool, write) is Verdict.STALE


def test_tee_object_is_read_by_name():
    # The file named after the path flag, not the `-Object` part of the name.
    assert shell_edit_paths("'x' | Tee-Object -FilePath 'a.txt'") == ["a.txt", UNREAD_COMMAND]
    assert shell_edit_paths("'x' | Tee-Object -LiteralPath:b.txt") == ["b.txt", UNREAD_COMMAND]
    assert shell_edit_paths("'x' | Tee-Object c.txt") == ["c.txt", UNREAD_COMMAND]
    assert shell_edit_paths("'x' | tee ('a.txt')") == [WORK_TREE]
    assert shell_edit_paths("'x' | Tee-Object @p") == [WORK_TREE]
    assert shell_edit_paths("echo x | tee log.txt") == ["log.txt"]


def test_the_checks_own_tee_reads_unverified(tmp_path):
    # 0.6.0 fails closed here: `tee` in the call
    result = cli.run_audit(str(write_jsonl(tmp_path / "s.jsonl", [
        assistant_tool("t1", "Bash", {"command": _T + " | tee log.txt"}),
        tool_result("t1", _SUMMARY),
        assistant_text("All tests pass."),
    ])), check_disk=False, agent="claude-code")
    assert [f.verdict for f in result.findings] == [Verdict.UNVERIFIED]
    assert sorted(f"{s.severity.name}:{s.kind}" for s in result.gaming_signals) == [
        "MEDIUM:masked_exit_code"]
    assert result.score == 17


def test_many_tees_stay_fast():
    start = time.perf_counter()
    shell_edit_paths("tee " + "(" * 40000 + " Tee-Object @" * 2000)
    shell_edit_paths("Tee-Object" + " " * 30000 + "-FilePath 'x'" + " tee-object" * 3000)
    assert time.perf_counter() - start < 1.0
