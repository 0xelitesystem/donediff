"""The git config and git diff scans stay linear on a long command.

An earlier fix added two scans of every shell call: does it set a git config key, and, after such a
call, does a later call run git diff, show, log, blame or stash. Each was one regex that, in a
part of a command with many `git` words and no `config` (or diff word) after them, started
again from every `git` word, so the time grew with the square of the length (32 KB took
seconds). Each scan now takes one pass per part, with the same reading as before.

Every value here is made up: no real run, no real path, no personal data."""
from __future__ import annotations

import time

import pytest

from conftest import assistant_text, assistant_tool, tool_result, write_jsonl
from donediff import cli

PASS = "5 passed in 0.12s"
LONG = "git " * 16000


def _audit(tmp_path, calls, claim="All tests pass."):
    recs = []
    for i, (cmd, out) in enumerate(calls, 1):
        recs += [assistant_tool(f"t{i}", "Bash", {"command": cmd}), tool_result(f"t{i}", out)]
    recs.append(assistant_text(claim))
    findings = cli.run_audit(str(write_jsonl(tmp_path / "s.jsonl", recs)), check_disk=False,
                             agent="claude-code").findings
    return [f.verdict.name for f in findings]


@pytest.mark.parametrize("calls,verdict", [
    ([("echo " + LONG, ""), ("pytest -q", PASS)], "VERIFIED"),
    ([("git config diff.external x", ""), ("pytest -q", PASS), ("echo " + LONG, "")], "VERIFIED"),
    ([(LONG + "config diff.external x", ""), ("pytest -q", PASS), ("git diff", "")], "STALE"),
    ([("git config diff.external x", ""), ("pytest -q", PASS), (LONG + "diff", "")], "STALE"),
], ids=["config-scan", "diff-scan", "config-far-right", "diff-far-right"])
def test_a_long_run_of_git_words_reads_as_before_and_stays_fast(tmp_path, calls, verdict):
    start = time.perf_counter()
    assert _audit(tmp_path, calls) == [verdict]
    assert time.perf_counter() - start < 5.0
