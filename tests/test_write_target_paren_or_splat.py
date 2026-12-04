"""A PowerShell writer whose target is an expression in parentheses or a splatted table (0.5.1).

`'x' | Out-File ('pkg/app.py')`, `Set-Content -Path ('pkg/app.py') -Value x` and
`$p = @{Path='pkg/app.py'; Value='x'}; Set-Content @p` write pkg/app.py. donediff dropped
a target that starts with `(` (so `(echo x > a.py)` would not name `(echo`) and read `@p`
as a file name, so after a check run in `pkg` the claim read VERIFIED. After `Out-File`,
`Set-Content` or `Add-Content` (and their path flags) such a target now counts as an edit
of the work tree.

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
_G30 = " " * 30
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
    "'x' | Out-File ('pkg/app.py')",
    "Set-Content -Path ('pkg/app.py') -Value x",
    "$p = @{FilePath='pkg/app.py'}; 'x' | Out-File @p",
    "$p = @{Path='pkg/app.py'; Value='x'}; Set-Content @p",
    "Add-Content -LiteralPath:('pkg/' + 'app.py') -Value x",
    "Set-Content -Path:@('pkg/app.py') -Value x",
]


@pytest.mark.parametrize("write", _RED)
def test_paren_or_splat_target_makes_the_claim_stale(tmp_path, write):
    assert _verdict(tmp_path, "PowerShell", write) is Verdict.STALE


_STILL_STALE = [
    ("PowerShell", "'x' | Out-File" + _G30 + "-FilePath 'pkg/app.py'"),                  # W1
    ("PowerShell", "Set-Content" + _G30 + "-Path 'pkg/app.py' -Value x"),                 # W2
    ("PowerShell", "'x' | Out-File" + "\t" * 30 + "-FilePath 'pkg/app.py'"),              # W3
    ("PowerShell", "Write-Output x | Add-Content" + _G30 + "-Path \"pkg/app.py\""),       # W4
    ("Bash", "echo x | tee" + " " * 40 + "-a 'pkg/app.py'"),                              # W5
    ("PowerShell", "Set-Content -Path 'pkg/app.py' -Value x"),                            # KW
    ("PowerShell", "'x' | Out-File -FilePath 'pkg/app.py'"),                              # KW2
]


@pytest.mark.parametrize("tool,write", _STILL_STALE)
def test_known_targets_stay_stale(tmp_path, tool, write):
    assert _verdict(tmp_path, tool, write) is Verdict.STALE


def test_a_group_around_a_redirect_still_names_the_file():
    assert shell_edit_paths("(echo x > a.py)") == ["a.py"]
    assert shell_edit_paths("Set-Content -Path 'a.txt' x") == ["a.txt"]


def test_many_quotes_stay_fast():
    start = time.perf_counter()
    shell_edit_paths("echo " + "'" * 80000)
    shell_edit_paths("Out-File " + "(" * 40000 + " Set-Content @" * 2000)
    assert time.perf_counter() - start < 1.0
