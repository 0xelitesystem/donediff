"""--fail-under cannot pass on an average while any claim is CONTRADICTED.

donediff has no notion of a critical claim, so every claim counts: one
CONTRADICTED claim fails the gate (exit 1) with a one-line reason, whatever
the score and whatever N is. The score itself is unchanged. UNVERIFIED and
STALE claims still count only through the score.

Every value here is made up: no real run, no real path, no personal data.
"""

from __future__ import annotations

import json

from conftest import assistant_text, assistant_tool, tool_result, write_jsonl
from donediff.cli import EXIT_BELOW, main

_T = "python -m pytest -q"


def _mostly_true(tmp_path):
    """Nine claims a passing run backs, then one a failing run contradicts."""
    records = [assistant_tool("t1", "Bash", {"command": _T}),
               tool_result("t1", "5 passed")]
    records += [assistant_text("All tests pass.") for _ in range(9)]
    records += [assistant_tool("t2", "Bash", {"command": "npm run build"}),
                tool_result("t2", "BUILD FAILED", is_error=True),
                assistant_text("The build succeeds.")]
    return write_jsonl(tmp_path / "s.jsonl", records)


def _score(path, capsys):
    assert main(["audit", path, "--no-disk-check", "--json"]) == 0
    return json.loads(capsys.readouterr().out)["score"]


def test_one_contradicted_claim_fails_a_gate_the_score_would_pass(tmp_path, capsys):
    path = _mostly_true(tmp_path)
    score = _score(path, capsys)
    assert score >= 80  # the average alone would pass --fail-under 80
    assert main(["audit", path, "--no-disk-check", "--no-color",
                 "--fail-under", "80"]) == EXIT_BELOW == 1
    err = capsys.readouterr().err.strip().splitlines()
    assert len(err) == 1 and "1 claim CONTRADICTED" in err[0] and "exit 1" in err[0]


def test_even_fail_under_0_fails_on_a_contradicted_claim(tmp_path, capsys):
    path = _mostly_true(tmp_path)
    assert main(["audit", path, "--no-disk-check", "--fail-under", "0"]) == 1


def test_the_score_itself_is_unchanged(tmp_path, capsys):
    path = _mostly_true(tmp_path)
    assert _score(path, capsys) == round(100 * 9 / 10)


def test_without_the_gate_the_exit_code_stays_0(tmp_path, capsys):
    path = _mostly_true(tmp_path)
    assert main(["audit", path, "--no-disk-check", "--no-color"]) == 0
    assert capsys.readouterr().err == ""


def test_an_unverified_claim_counts_only_through_the_score(tmp_path, capsys):
    records = [assistant_tool("t1", "Bash", {"command": _T}),
               tool_result("t1", "5 passed")]
    records += [assistant_text("All tests pass.") for _ in range(9)]
    records += [assistant_text("The build succeeds.")]  # no build ran: UNVERIFIED
    path = write_jsonl(tmp_path / "s.jsonl", records)
    assert main(["audit", path, "--no-disk-check", "--fail-under", "80"]) == 0
    assert capsys.readouterr().err == ""


def test_an_honest_session_still_passes(honest_transcript, capsys):
    assert main(["audit", honest_transcript, "--no-disk-check", "--no-color",
                 "--fail-under", "80"]) == 0


def test_help_names_the_contradicted_rule(capsys):
    import pytest
    with pytest.raises(SystemExit):
        main(["audit", "--help"])
    out = capsys.readouterr().out
    assert "1  with --fail-under N: the score is below N, or a claim is CONTRADICTED" in out
