"""Known limits of the output reader, pinned at today's exact readings.

Each case of the first table is a failing run that exits 0 and reports its failure in a form the reader does not know: a
report in another format (JSON, JUnit XML), a runner's words in another language, a count of offenses, problems or diffs
that does not say how many are errors (tools print it for warnings and pass), words with no failure in them, or words that
a passed test's line may hold too. The claim reads VERIFIED because the exit code says so. A reading that gets stricter
here is a gain: change the row then. A row is not a promise that the form is safe.

Each case of the second table is a passing run that reads CONTRADICTED: the tested code prints a line in capitals that says
nothing but a failure, a script nobody shows ran the tests, and the runner ends in a form the reader does not know as clean.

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
    ("ty_warnings_only_or_errors", "ty check", "Found 1 diagnostic", TYPES, V100),  # it says so of warnings too
    ("counts_with_no_word_for_a_test", "npm test", "good: 4, bad: 1", T, V100),
    ("fewer_tests_passed_than_ran", "npm test", "tests: 5, passed: 4", T, V100),  # the fifth may be a skipped one
    # a count that does not say how many are errors, and a diff
    ("offenses", "npm run lint", "5 files inspected, 2 offenses detected, 2 offenses autocorrectable", LINT, V100),
    ("problems", "npm run lint", "Found 3 problems\nChecked 5 files", LINT, V100),
    ("issues", "npm run lint", "CSpell: Files checked: 5, Issues found: 3 in 2 files.", LINT, V100),
    ("a_formatters_diff", "npm run lint", "Diff in /p/src/main.rs:1:\n-fn  main() {}\n+fn main() {}", LINT, V100),
    # words with no failure in them
    ("a_verdict_with_no_word_for_failed", "npm test", "unit: NOK", T, V100),
    ("a_verdict_that_says_error", "npm test", "unit: ERROR", T, V100),
    ("an_exit_code_in_words", "npm test", "unit exited with code 1", T, V100),
    ("a_thrown_error_with_its_place", "npm test", "Error: expected 1 to equal 2\n    at Object.<anonymous> (/p/a.js:3:5)", T, V100),
    # a name after the word in small letters, then another runner's clean total: as much a log line's words
    ("a_named_failure_before_a_clean_total", "npm test", "failed: adds\n5 passed in 0.12s", T, V100),
    # the line of a passed test in unittest's and cargo's form ("maps FAILED to red ... ok")
    ("a_wrappers_ok_after_a_failed_suite", "npm test", "unit suite FAILED, continuing ... ok", T, V100),
]

PRINT = "[upload] row 7: FAILED\n"
C0 = ("CONTRADICTED", "none", 0)
FALSE_ALARMS = [
    ("julia", "npm test", PRINT + "Test Summary: | Pass  Total  Time\nmath          |    5      5  0.1s", T, C0),
    ("lit", "npm test", PRINT + "Testing Time: 0.12s\n  Passed: 5", T, C0),
    ("pants", "npm test", PRINT + "\u2713 tests/test_a.py:tests succeeded in 0.51s.", T, C0),
    ("newman", "npm test", PRINT + "\u2502              assertions \u2502                 5 \u2502                0 \u2502", T, C0),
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


@pytest.mark.parametrize("rid,command,output,claim,today", FALSE_ALARMS, ids=[r[0] for r in FALSE_ALARMS])
def test_known_false_alarm_reads_as_today(tmp_path, rid, command, output, claim, today):
    assert _read(tmp_path, command, output, claim) == today
