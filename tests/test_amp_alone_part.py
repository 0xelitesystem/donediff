"""A PowerShell part made of `&` alone names no program: the call is a refused shape, not a crash.

`pytest -q && & | Select-Object -Last 5` splits into a check part and a last part that holds
only the call operator `&`. Under a last-lines cut, the test for the cut's runner read the
program words of that last part, found none and raised IndexError: the audit stopped with a
traceback and wrote no report. The same part without the cut already reads "`&`". Now the cut
gives that same reason, in every entry point that splits a call into parts (the refusal, the
program words, the cut-summary check), so the call reads UNVERIFIED like every other shape the
reader refuses. A part that starts with `&` and names a program is unchanged.

Every value here is made up: no real run, no real path, no personal data."""
from __future__ import annotations

import pytest

from conftest import assistant_text, assistant_tool, tool_result, write_jsonl
from donediff import checkshape, cli

T = "All tests pass."
PASS = "5 passed in 0.12s"
REFUSED = (["UNVERIFIED"], [], 25)

AMP_ALONE = [
    "pytest -q && & | Select-Object -Last 5",
    "& | Select-Object -Last 5",
    "pytest -q && & & | Select-Object -Last 5",
    "$env:CI=1; pytest -q && & | Select-Object -Last 5",
    "cd x; & | Select-Object -Last 5",
    "pytest -q && & 2>&1 | Select-Object -Last 5",
]


def _read(tmp_path, command):
    """(verdicts, signals as SEVERITY:kind, score) of a made-up PowerShell session."""
    rep = cli.run_audit(str(write_jsonl(tmp_path / "s.jsonl", [
        assistant_tool("t1", "PowerShell", {"command": command}),
        tool_result("t1", PASS),
        assistant_text(T),
    ])), check_disk=False, agent="claude-code")
    return ([f.verdict.name for f in rep.findings],
            sorted(f"{s.severity.name}:{s.kind}" for s in rep.gaming_signals), rep.score)


@pytest.mark.parametrize("command", AMP_ALONE)
def test_a_last_part_of_amp_alone_under_a_cut_is_refused_in_every_entry_point(command):
    assert checkshape.refusal(command, "powershell") == "`&`"
    assert checkshape.programs(command, "powershell") == ([], [])
    assert checkshape.cut_summary_doubt(command, "powershell", PASS) is None


def test_with_the_shell_unknown_both_readings_end():
    command = AMP_ALONE[0]
    assert checkshape.refusal(command, None) == "`&` (background)"
    assert checkshape.programs(command, None) == ([], [])
    assert checkshape.cut_summary_doubt(command, None, PASS) is None


@pytest.mark.parametrize("command", AMP_ALONE[:5])
def test_such_a_call_reads_unverified_and_the_audit_ends(tmp_path, command):
    assert _read(tmp_path, command) == REFUSED


@pytest.mark.parametrize("command, why", [
    ("& && pytest -q | Select-Object -Last 5", "`&`"),
    ("pytest -q && &", "`&`"),
    ("pytest -q | Select-Object -Last 5", None),
    ("& pytest -q | Select-Object -Last 5", None),
    ("pytest -q && & pytest -q | Select-Object -Last 5", None),
])
def test_a_part_that_names_a_program_reads_as_before(command, why):
    assert checkshape.refusal(command, "powershell") == why
