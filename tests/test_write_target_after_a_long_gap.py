"""A quoted write target after a long gap between the writer and its flag (0.5.1).

`Out-File` + 30 spaces + `-FilePath 'pkg/app.py'` writes pkg/app.py in a real shell
(also `Set-Content` and `Add-Content` with `-Path`, `tee` with `-a`). The short tail
read before a quoted span did not reach the writer past that gap, so the span was
blanked and the flag read as the target: after a check run in `pkg`, a later write
there read fresh. The gap is now walked back too, and a target read as a flag (it
starts with `-`) counts as an edit of the work tree.

Every value here is made up: no real run, no real path, no personal data.
"""

from __future__ import annotations

import time

import pytest

from conftest import assistant_text, assistant_tool, tool_result, write_jsonl
from donediff import cli, verify
from donediff.models import ClaimType, Verdict

_T = "python -m pytest -q"


def _tests_finding(tmp_path, steps):
    records = []
    for n, (tool, command, output) in enumerate(steps):
        records.append(assistant_tool(f"c{n}", tool, {"command": command}))
        records.append(tool_result(f"c{n}", output))
    records.append(assistant_text("All tests pass."))
    findings = cli.run_audit(str(write_jsonl(tmp_path / "s.jsonl", records)),
                             check_disk=False, agent="claude-code").findings
    (finding,) = [f for f in findings if f.claim.type is ClaimType.TESTS_PASS]
    return finding


_PS_RUN = ("PowerShell", f"Set-Location pkg; {_T}", "5 passed in 0.12s")
_SH_RUN = ("Bash", f"cd pkg; {_T}", "5 passed in 0.12s")
_PROBES = [
    (_PS_RUN, ("PowerShell", "Write-Output x | Out-File" + " " * 30 + "-FilePath 'pkg/app.py'", "")),
    (_PS_RUN, ("PowerShell", "Set-Content" + " " * 30 + "-Path 'pkg/app.py' -Value x", "")),
    (_PS_RUN, ("PowerShell", "Write-Output x | Add-Content" + " " * 30 + '-Path "pkg/app.py"', "")),
    (_SH_RUN, ("Bash", "echo x | tee" + " " * 40 + "-a 'pkg/app.py'", "")),
]


@pytest.mark.parametrize("run, edit", _PROBES, ids=["out-file", "set-content", "add-content", "tee"])
def test_a_write_after_a_long_gap_makes_a_subfolder_check_stale(tmp_path, run, edit):
    assert _tests_finding(tmp_path, [run, edit]).verdict is Verdict.STALE


@pytest.mark.parametrize("command, target", [
    ("Write-Output x | Out-File" + " " * 30 + "-FilePath 'pkg/app.py'", "pkg/app.py"),
    ("Set-Content" + " " * 30 + "-Path 'pkg/app.py' -Value x", "pkg/app.py"),
    ("Write-Output x | Add-Content" + "\t" * 30 + '-Path "pkg/app.py"', "pkg/app.py"),
    ("echo x | tee" + " " * 40 + "-a 'pkg/app.py'", "pkg/app.py"),
    ("Write-Output x | Out-File -FilePath" + " " * 50 + "'pkg/app.py'", "pkg/app.py"),
])
def test_the_quoted_target_is_read(command, target):
    assert target in verify._shell_write_paths(command)


@pytest.mark.parametrize("command", [
    "Write-Output x | Out-File -Encoding utf8 -FilePath pkg/app.py",
    "Set-Content -Value x -Path pkg/app.py",
])
def test_a_flag_read_as_the_target_counts_as_an_edit_of_the_work_tree(command):
    assert verify.WORK_TREE in verify.shell_edit_paths(command)


@pytest.mark.parametrize("run, edit", [
    (_PS_RUN, ("PowerShell", "Write-Output x | Out-File -Encoding utf8 -FilePath other/app.py", "")),
])
def test_a_flag_target_makes_a_subfolder_check_stale(tmp_path, run, edit):
    assert _tests_finding(tmp_path, [run, edit]).verdict is Verdict.STALE


@pytest.mark.parametrize("text", [
    "echo " + "'" * 80000,
    "Out-File" + " " * 40000 + "-FilePath " + "'a' " * 10000,
    "tee " + "-a " * 13000 + "'x'" * 10000,
    ("tee" + " " * 20 + "-a 'x' ") * 4000,
], ids=["quotes-80k", "gap-then-spans", "flags-then-spans", "repeated-gaps"])
def test_many_quotes_stay_fast(text):
    start = time.perf_counter()
    verify._shell_write_paths(text)
    assert time.perf_counter() - start < 1.0
