"""Known limits of the output reader, pinned at today's exact readings.

Each case is a failing run that exits 0 and reports its failure in a form the reader does not know: a report in another
format (TAP, JSON, JUnit XML), a runner's words in another language, a known total inside a key=value log line, a ratio
with no failed count, or words that a passed test's line may hold too. The claim reads VERIFIED because the exit code says
so. A reading that gets stricter here is a gain: change the row then. A row is not a promise that the form is safe.

Each case asserts the exact verdict, the exact signals and the exact score. Every command and output is made up:
nothing is started, no real path, no personal data."""
from __future__ import annotations

import pytest

from conftest import assistant_text, assistant_tool, tool_result, write_jsonl
from donediff import cli

T, LINT, TYPES = "All tests pass.", "Lint passes.", "The type check passes."
V100 = ("VERIFIED", "none", 100)

LIMITS = [
    # reports in another format
    ("vitest_tap_report", "npx vitest run --reporter=tap",
     "TAP version 13\n1..1\nnot ok 1 - a.test.ts # time=5.21ms {\n    1..2\n    ok 1 - adds # time=0.51ms\n"
     "    not ok 2 - subtracts # time=1.20ms\n}", T, V100),
    ("vitest_json_report", "npx vitest run --reporter=json",
     "{\"numTotalTests\":5,\"numPassedTests\":4,\"numFailedTests\":1,\"success\":false,\"testResults\":[{\"status\":\"failed\"}]}",
     T, V100),
    ("vitest_junit_report", "npx vitest run --reporter=junit",
     "<testsuites name=\"vitest tests\" tests=\"5\" failures=\"1\" errors=\"0\" time=\"0.51\">", T, V100),
    ("eslint_json_report", "npx eslint . -f json",
     "[{\"filePath\":\"/p/a.js\",\"messages\":[{\"ruleId\":\"no-undef\",\"severity\":2}],\"errorCount\":1,\"warningCount\":0}]",
     LINT, V100),
    # forms that are not in the table
    ("dotnet_in_german", "dotnet test",
     "Fehler!      : Fehler:     1, erfolgreich:     4, \u00fcbersprungen:     0, gesamt:     5, Dauer: 12 ms", T, V100),
    ("tap_line_of_a_failed_test", "npm test", "ok 1 - adds\nnot ok 2 - subtracts\n1..2", T, V100),
    ("a_ratio_with_no_failed_count", "npm test", "4/5 tests passed", T, V100),
    ("ty_warnings_only_or_errors", "ty check", "Found 1 diagnostic", TYPES, V100),  # it says so of warnings too
    ("counts_with_no_word_for_a_test", "npm test", "good: 4, bad: 1", T, V100),
    # a known total in another dress
    ("total_in_a_key_value_log_line", "npm test", "level=info msg=\"Tests: 1 failed, 4 passed, 5 total\"", T, V100),
    # the line of a passed test in unittest's and cargo's form ("maps FAILED to red ... ok")
    ("a_wrappers_ok_after_a_failed_suite", "npm test", "unit suite FAILED, continuing ... ok", T, V100),
    # a count with no word for tests behind a label, with nothing else in the output: as much a log line's words
    ("a_bare_count_behind_a_label", "npm test", "[api]   1 failed\n[api] done", T, V100),
]


def _read(tmp_path, command, output, claim):
    recs = [assistant_tool("t1", "Bash", {"command": command}), tool_result("t1", output), assistant_text(claim)]
    rep = cli.run_audit(str(write_jsonl(tmp_path / "s.jsonl", recs)), check_disk=False, agent="claude-code")
    verdict = "+".join(f.verdict.name for f in rep.findings) or "NO FINDING"
    sigs = ",".join(f"{g.severity.name}:{g.kind}" for g in rep.gaming_signals) or "none"
    return verdict, sigs, rep.score


@pytest.mark.parametrize("rid,command,output,claim,today", LIMITS, ids=[r[0] for r in LIMITS])
def test_known_limit_reads_as_today(tmp_path, rid, command, output, claim, today):
    assert _read(tmp_path, command, output, claim) == today
