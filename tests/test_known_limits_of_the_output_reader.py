"""Known limits of the output reader, pinned at today's exact readings.

Each case is a failing run that exits 0 and reports its failure in a form the reader does not know: a report in another
format (TAP, JSON, JUnit XML), a runner that is not in the reader's table, or a known total in another dress (a table
box, cursor moves in place of blanks, a key=value log line). The claim reads VERIFIED because the exit code says so. A
reading that gets stricter here is a gain: change the row then. A row is not a promise that the form is safe.

Each case asserts the exact verdict, the exact signals and the exact score. Every command and output is made up:
nothing is started, no real path, no personal data."""
from __future__ import annotations

import pytest

from conftest import assistant_text, assistant_tool, tool_result, write_jsonl
from donediff import cli

T, LINT, TYPES, BUILD = "All tests pass.", "Lint passes.", "The type check passes.", "The build passes."
V100, U25 = ("VERIFIED", "none", 100), ("UNVERIFIED", "none", 25)
RULE = "[INFO] " + "-" * 72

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
    # runners and forms that are not in the table
    ("maven_build_failure", "mvn test",
     "[ERROR] COMPILATION ERROR : \n[ERROR] /p/src/A.java:[3,5] cannot find symbol\n[INFO] 1 error\n"
     + RULE + "\n[INFO] BUILD FAILURE\n" + RULE, T, V100),
    ("dotnet_new_test_platform", "dotnet test",
     "Test run summary: Failed!\n  total: 5\n  failed: 1\n  succeeded: 4\n  skipped: 0\n  duration: 1s 234ms", T, V100),
    ("dotnet_terminal_logger", "dotnet test",
     "Test summary: total: 5, failed: 1, succeeded: 4, skipped: 0, duration: 1.2s", T, V100),
    ("dotnet_in_german", "dotnet test",
     "Fehler!      : Fehler:     1, erfolgreich:     4, \u00fcbersprungen:     0, gesamt:     5, Dauer: 12 ms", T, V100),
    ("xctest_with_a_skipped_test_first", "swift test",
     "Executed 5 tests, with 1 test skipped and 1 failure (0 unexpected) in 0.012 (0.013) seconds", T, V100),
    ("ruby_test_unit", "npm test",
     "5 tests, 7 assertions, 1 failures, 0 errors, 0 pendings, 0 omissions, 0 notifications", T, V100),
    ("junit_4_text_runner", "npm test", "FAILURES!!!\nTests run: 5,  Failures: 1", T, V100),
    ("junit_5_console_launcher", "npm test",
     "[         5 tests found           ]\n[         4 tests successful      ]\n[         1 tests failed          ]", T, V100),
    ("testng", "npm test", "Total tests run: 5, Passes: 4, Failures: 1, Skips: 0", T, V100),
    ("webdriverio", "npm test", "Spec Files:\t 1 passed, 1 failed, 2 total (100% completed) in 00:00:05", T, V100),
    ("gotestsum", "make test", "DONE 5 tests, 1 failure in 0.312s", BUILD, V100),
    ("sbt", "npm test", "[error] Failed: Total 5, Failed 1, Errors 0, Passed 4", T, V100),
    ("ty", "ty check", "error[unresolved-import]: Cannot resolve imported module `a`\nFound 1 diagnostic", TYPES, V100),
    ("oxlint", "npm run lint", "Found 0 warnings and 1 error.", LINT, V100),
    ("webpack", "npm run build", "webpack 5.90.0 compiled with 1 error in 1234 ms", BUILD, V100),
    # a known total in another dress
    ("cursor_moves_in_place_of_blanks", "npm test", "Tests:\x1b[7C1 failed,\x1b[1C4 passed,\x1b[1C5 total", T, V100),
    ("count_line_in_a_box", "npm test", "| 1 failed, 4 passed in 0.31s |", T, V100),
    ("total_in_a_key_value_log_line", "npm test", "level=info msg=\"Tests: 1 failed, 4 passed, 5 total\"", T, V100),
    ("counts_with_thousands_separators", "npm test", "Tests:       1,024 failed, 4,000 passed, 5,024 total", T, U25),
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
