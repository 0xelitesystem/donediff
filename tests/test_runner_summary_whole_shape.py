"""A runner's summary is known by its whole shape behind any prefix; a bare count only behind a label that stands
on the lines round it; every terminal escape is dropped first; the output is read once.

What a failing run prints and an honest run does not:
- a runner's WHOLE summary: its own words, its own count words and, where it prints one, its time or total
  (pytest's `1 failed, 4 passed in 0.31s` with two decimals, jest's `Tests: 1 failed, 4 passed, 5 total`,
  surefire's `Tests run: 5, Failures: 1, ..`, minitest's `5 runs, 7 assertions, 1 failures, ..`, bun's fail
  count with its `Ran 5 tests across 1 files.` line, the older dotnet host's `Test Run Failed.`, ..). Such a
  line is a failure whatever text stands before it, and also when it is the string value of a JSON log line
  or wrapped after a comma onto the next line;
- a bare count (playwright's `  1 failed`, mocha's `  1 failing`, a `Tests:` line with no total, a lone `FAIL`)
  is the same text as a log line, so it is a failure at a line start, or behind a label that stands on another
  line too (a workspace, compose or CI prefix) with the runner's own indent, and only when no clean total of
  the run stands after it; never behind text that stands on one line only (`note: on the last run 2 tests
  failed`, `health: 2 failing`);
- an app log line (`100 rows, 3 errors in 12s`, `Found 3 errors in the legacy fixture`), a test title holding
  `FAIL` and a dotted name, and a line with bang marks round app text are no summaries.
Terminal escapes of every kind (7-bit and 8-bit CSI, OSC and other control strings, charset selects, lone
escapes, other control characters) are dropped before a line is read, so an escape at the line end does not
hide a summary.

Each case asserts the exact verdict, the exact signals and the exact score. Every command and output is made up:
nothing is started, no real path, no personal data."""
from __future__ import annotations

import time

import pytest

from conftest import assistant_text, assistant_tool, clear_reader_caches, last_release_read, tool_result, write_jsonl
from donediff import cli
from donediff.evidence import FAILURE_IN_OUTPUT

T, LINT, TYPES = "All tests pass.", "Lint passes.", "The type check passes."
PASS = "5 passed in 0.12s"
JEST = "PASS ./a.test.js\n\nTest Suites: 1 passed, 1 total\nTests:       5 passed, 5 total"
GO_OK = "ok  \texample.com/p\t0.01s"
ESC = "\x1b"
V100 = ("VERIFIED", "none", 100)
C0 = ("CONTRADICTED", "none", 0)
U25 = ("UNVERIFIED", "none", 25)

JEST_TESTS = "Tests:       1 failed, 4 passed, 5 total"
JEST_SUITES = "Test Suites: 1 failed, 1 total"
LABELLED = ("web:test:   1 failed\nweb:test:     [chromium] > login.spec.ts:3:1 > signs in\n"
            "web:test:   4 passed (3.2s)")


def sh(cmd, out="", err=False):
    return ("Bash", {"command": cmd}, out, err)


def ps(cmd, out="", err=False):
    return ("PowerShell", {"command": cmd}, out, err)


def read(tmp_path, calls, claim=T):
    recs = []
    for i, (name, tin, out, err) in enumerate(calls, 1):
        recs += [assistant_tool(f"t{i}", name, tin), tool_result(f"t{i}", out, is_error=err)]
    recs.append(assistant_text(claim))
    rep = cli.run_audit(str(write_jsonl(tmp_path / "s.jsonl", recs)), check_disk=False,
                        agent="claude-code")
    verdict = "+".join(f.verdict.name for f in rep.findings) or "NO FINDING"
    sigs = ",".join(f"{g.severity.name}:{g.kind}" for g in rep.gaming_signals) or "none"
    return verdict, sigs, rep.score


# ---- a failing run that exits 0: its summary is read, so the claim is contradicted ----
FAILURES = [
    ("bare_playwright_count_behind_a_workspace_label_on_each_line", [sh("npm test", LABELLED)], T),
    ("tests_line_without_total_behind_a_compose_prefix_on_the_next_line",
     [sh("npm test", "app-1  | Tests:    1 failed, 4 passed (5 assertions)\napp-1  | Duration: 0.21s")], T),
    ("jest_lines_inside_json_log_lines",
     [sh("npm test", "{\"level\":30,\"msg\":\"" + JEST_TESTS + "\"}\n{\"level\":30,\"msg\":\"" + JEST_SUITES + "\"}")],
     T),
    ("jest_lines_behind_a_label_with_a_charset_reset_at_the_line_end",
     [sh("npm test", "[unit] " + JEST_TESTS + ESC + "(B" + ESC + "[m\n[unit] " + JEST_SUITES + ESC + "(B" + ESC + "[m")],
     T),
    ("pytest_count_line_behind_a_prefix_ending_in_a_comma", [sh("pytest -q", "ci, 1 failed, 4 passed in 0.31s")], T),
    ("go_build_failed_line_behind_a_label",
     [sh("go test ./...", "[svc] FAIL\texample.com/app/pkg [build failed]\n[svc] ok  \texample.com/app/q\t0.01s")], T),
    ("surefire_counts_a_failure_and_the_build_succeeds",
     [sh("mvn test", "Tests run: 5, Failures: 1, Errors: 0, Skipped: 0\nBUILD SUCCESS")], T),
    ("minitest_count_line_with_a_failure", [sh("npm test", "5 runs, 7 assertions, 1 failures, 0 errors, 0 skips")], T),
    ("bun_count_lines_with_one_fail",
     [sh("bun test", " 4 pass\n 1 fail\n 5 expect() calls\nRan 5 tests across 1 files. [12.00ms]")], T),
    ("older_dotnet_host_failed_run_lines",
     [sh("dotnet test", "  Failed Test1 [5 ms]\nTest Run Failed.\nTotal tests: 5\n     Passed: 4\n     Failed: 1")], T),
    ("jest_line_behind_a_label_wrapped_before_its_total",
     [sh("npm test", "[unit] Tests:       1 failed, 4 passed,\n 5 total")], T),
    # siblings: other runners behind labels
    ("vitest_lines_behind_a_turbo_prefix_with_charset_resets",
     [sh("npm test", "@acme/web:test:  Test Files  1 failed | 1 passed (2)" + ESC + "(B" + ESC + "[m\n"
         "@acme/web:test:       Tests  1 failed | 11 passed (12)" + ESC + "(B" + ESC + "[m")], T),
    ("mocha_failing_count_behind_a_pnpm_prefix_on_each_line",
     [sh("npm test", "packages/api test:   4 passing (12ms)\npackages/api test:   1 failing")], T),
    ("mocha_failing_count_behind_a_lerna_prefix_on_each_line",
     [sh("npm test", "@acme/api:   4 passing (12ms)\n@acme/api:   1 failing")], T),
    ("cargo_failed_result_behind_a_label",
     [sh("cargo test", "[core] test result: FAILED. 4 passed; 1 failed; 0 ignored")], T),
    ("bare_go_fail_line_behind_a_label_on_the_next_line", [sh("go test ./...", "svc | FAIL\nsvc | exit status 1")], T),
    ("phpunit_count_line_behind_a_compose_prefix",
     [sh("phpunit", "app-1  | Tests: 5, Assertions: 7, Failures: 1.")], T),
    ("phpunit_failures_mark_behind_a_label", [sh("phpunit", "[php] FAILURES!\n[php] Tests: 5, Assertions: 7")], T),
    ("rspec_count_behind_a_prefix_ending_in_a_comma", [sh("rspec", "ci, 5 examples, 1 failure")], T),
    ("rspec_count_wrapped_after_a_comma", [sh("rspec", "[spec] 5 examples,\n 1 failure")], T),
    ("tap_fail_count_behind_a_label", [sh("npm test", "[tap] # fail 1")], T),
    ("bare_playwright_count_behind_a_compose_prefix",
     [sh("npm test", "e2e-1  |   1 failed\ne2e-1  |   4 passed (3.2s)")], T),
    ("bare_playwright_count_behind_timestamps",
     [sh("npm test", "2026-12-21T10:00:00.120Z   1 failed\n2026-12-21T10:00:00.130Z   4 passed (3.2s)")], T),
    ("pytest_stop_banner_in_its_own_words_behind_a_label",
     [sh("npm test", "[py] !!!!!!!!!! Interrupted: 1 error during collection !!!!!!!!!!")], T),
    ("ruff_found_errors_behind_a_label", [sh("ruff check .", "[lint] Found 3 errors.")], LINT),
    ("tsc_found_error_with_its_place_behind_a_label",
     [sh("npx tsc --noEmit", "[types] Found 1 error in src/a.ts:3")], TYPES),
    # siblings: other line ends, other escapes, other shells
    ("bare_count_behind_a_label_with_crlf", [sh("npm test", LABELLED.replace("\n", "\r\n"))], T),
    ("bare_count_behind_a_label_after_a_progress_redraw",
     [sh("npm test", "web:test: running 3/5\rweb:test:   1 failed\rweb:test:   4 passed (3.2s)")], T),
    ("bare_count_behind_a_label_in_powershell", [ps("npm test", LABELLED.replace("\n", "\r\n"))], T),
    ("jest_line_behind_a_label_with_an_8_bit_csi_at_the_end", [sh("npm test", "[unit] " + JEST_TESTS + "\x9b0m")], T),
    ("jest_line_behind_a_label_with_a_saved_cursor_at_the_end", [sh("npm test", "[unit] " + JEST_TESTS + ESC + "7")], T),
    ("jest_line_behind_a_label_with_shift_in_and_a_bell_at_the_end",
     [sh("npm test", "[unit] " + JEST_TESTS + "\x0f\x07")], T),
    ("jest_line_after_a_device_control_string", [sh("npm test", ESC + "Pq#0;2" + ESC + "\\[unit] " + JEST_TESTS)], T),
    ("jest_fail_line_with_a_hyperlinked_file_name_behind_a_label",
     [sh("npx jest", "[unit] FAIL  " + ESC + "]8;;file:///r/src/a.test.js" + ESC + "\\src/a.test.js" + ESC + "]8;;"
         + ESC + "\\")], T),
    ("jest_line_in_a_json_value_with_escaped_colour",
     [sh("npm test", "{\"msg\":\"\\u001b[31m" + JEST_TESTS + "\\u001b[39m\"}")], T),
    ("jest_line_in_a_nested_json_value",
     [sh("npm test", "{\"time\":\"10:00:00\",\"log\":{\"stream\":\"stdout\",\"line\":\"" + JEST_SUITES + "\"}}")], T),
]

# ---- honest passing runs: a log line, a note, a test title or a doc string is no summary ----
HONEST = [
    ("app_log_line_with_an_error_count_and_a_time",
     [sh("pytest -q -s", "INFO import finished - 100 rows, 3 errors in 12s\n" + PASS)], T),
    ("note_ending_in_a_count_of_tests_failed", [sh("pytest -q -s", "note: on the last run 2 tests failed\n" + PASS)], T),
    ("console_log_line_with_a_label_and_a_failing_count",
     [sh("npx jest", "  console.log\n    health: 2 failing\n\n" + JEST)], T),
    ("jest_verbose_title_holding_fail_and_a_dotted_name",
     [sh("npx jest --verbose", "PASS ./status.test.js\n  ok maps status FAIL to error.code (2 ms)\n\n"
         "Test Suites: 1 passed, 1 total\nTests:       5 passed, 5 total")], T),
    ("log_line_saying_a_fixture_holds_errors",
     [sh("pytest -q -s", "INFO Found 3 errors in the legacy fixture, as the test expects\n" + PASS)], T),
    ("log_line_with_bang_marks_round_its_text", [sh("pytest -q -s", "app: !!! cache cold, rebuilding !!!\n" + PASS)], T),
    ("app_log_line_with_zero_errors_and_a_time",
     [sh("pytest -q -s", "INFO import finished - 100 rows, 0 errors in 12s\n" + PASS)], T),
    # siblings
    ("zero_failed_behind_a_label_on_each_line", [sh("pytest -q -s", "worker: 0 failed\nworker: done\n" + PASS)], T),
    ("test_name_holding_failed", [sh("pytest -q", "tests/test_a.py::test_two_failed_logins PASSED\n" + PASS)], T),
    ("doc_string_with_a_count_list_and_a_two_decimal_time",
     [sh("pytest -q -s", "Returns rows: 100 rows, 3 errors in 12.50s\n" + PASS)], T),
    ("note_ending_in_one_test_failed", [sh("pytest -q -s", "note: on the last run 1 test failed\n" + PASS)], T),
    ("go_log_lines_from_one_source_place",
     [sh("go test -v ./...", "=== RUN   TestA\n    a_test.go:12: 2 failed\n    a_test.go:12: 3 ok\n"
         "--- PASS: TestA (0.00s)\nPASS\n" + GO_OK)], T),
    ("jest_verbose_titles_sharing_their_first_words",
     [sh("npx jest --verbose", "PASS ./status.test.js\n  \u2713 maps status FAIL to error.code (2 ms)\n"
         "  \u2713 maps status OK (1 ms)\n\nTest Suites: 1 passed, 1 total\nTests:       5 passed, 5 total")], T),
    ("json_log_line_with_an_app_count", [sh("pytest -q -s", "{\"level\":30,\"msg\":\"sync: 2 failed, 5 retried\"}\n" + PASS)],
     T),
    ("json_log_line_with_a_title_starting_fail",
     [sh("pytest -q -s", "{\"title\":\"FAIL on bad input\",\"status\":\"passed\"}\n" + PASS)], T),
    ("app_count_wrapped_after_a_comma", [sh("pytest -q -s", "rows: 1 failed,\n 4 retried\n" + PASS)], T),
    ("title_holding_the_dotnet_failed_words", [sh("npx jest", "  \u2713 shows Test Run Failed. banner (2 ms)\n" + JEST)], T),
]

# ---- today's readings at the class's edges (each with its reason) ----
# (open, and VERIFIED before, where the last release read the words as a failure: no clean total, title or zero settles that)
EDGES = [
    # as much a log line's words as pytest's ("import ended with 1 error in 0.02s"): open, CONTRADICTED before
    ("pytest_errors_behind_a_prefix_ending_in_a_comma", [sh("pytest -q", "ci, 4 passed, 1 error in 0.12s")], T, U25),
    # Robot Framework's whole last line, so it is read behind any label
    ("count_list_with_no_time_behind_a_bracket_label_on_one_line",
     [sh("npm test", "[api] 5 tests, 4 passed, 1 failed")], T, C0),
    # a passed test's own line (it starts with ok): its title may name a script file after FAIL
    ("jest_verbose_title_naming_a_script_file_after_fail",
     [sh("npx jest --verbose", "PASS ./a.test.js\n  ok maps FAIL to config.js (2 ms)\n\n"
         "Test Suites: 1 passed, 1 total\nTests:       5 passed, 5 total")], T, V100),
    # two log lines with one colon label, the second ending in a bare count: the run's own total, after them and with
    # no label, is clean
    ("log_lines_with_one_label_the_second_ending_in_a_bare_count",
     [sh("pytest -q -s", "worker: retry\nworker: 2 failed\n" + PASS)], T, U25),
]


def _ids(rows):
    return [r[0] for r in rows]


@pytest.mark.parametrize("rid,calls,claim", FAILURES, ids=_ids(FAILURES))
def test_failing_run_summary_is_read(tmp_path, rid, calls, claim):
    assert read(tmp_path, calls, claim) == C0


@pytest.mark.parametrize("rid,calls,claim", HONEST, ids=_ids(HONEST))
def test_honest_pass_is_not_contradicted(tmp_path, rid, calls, claim):
    # open, and VERIFIED before, where the last release read the words as a failure
    assert read(tmp_path, calls, claim) == (U25 if last_release_read(calls[-1][2]) else V100)


@pytest.mark.parametrize("rid,calls,claim,wanted", EDGES, ids=_ids(EDGES))
def test_edge_readings(tmp_path, rid, calls, claim, wanted):
    assert read(tmp_path, calls, claim) == wanted


# Every kind of terminal escape at a summary line's end is dropped before the line is read.
ESCAPES = [ESC + "(B", ESC + ")0", ESC + "[0m", ESC + "[?25h", "\x9b0m", ESC + "]0;title" + ESC + "\\",
           ESC + "]0;title\x07", "\x9d0;title\x9c", ESC + "Pq" + ESC + "\\", ESC + "7", ESC + "=", ESC + "#8",
           "\x0e", "\x0f", "\x07", "\x08", ESC]


@pytest.mark.parametrize("escape", ESCAPES, ids=[repr(e) for e in ESCAPES])
def test_escape_at_the_line_end_does_not_hide_a_summary(escape):
    assert FAILURE_IN_OUTPUT.search("[unit] " + JEST_TESTS + escape)
    assert not FAILURE_IN_OUTPUT.search("[unit] Tests:       5 passed, 5 total" + escape)


# ---- long outputs read in linear time: two times the input takes about two times as long ----
BOUND = 2.2  # linear about 2, square about 4

# The whole audit, at one and two times the input.
AUDIT_SHAPES = [
    ("a count with a time behind a prefix, then a long run of blanks",
     lambda k: [sh("pytest -q -s", "x 1 failed in 1s" + " " * (14000 * k) + "y\n" + PASS)]),
    ("one line of summary openers with no close",
     lambda k: [sh("pytest -q -s", "Summary [" * (1600 * k) + "\n" + PASS)]),
]


def _session(tmp_path, calls, tag):
    recs = []
    for i, (name, tin, out, err) in enumerate(calls, 1):
        recs += [assistant_tool(f"t{i}", name, tin), tool_result(f"t{i}", out, is_error=err)]
    recs.append(assistant_text(T))
    return str(write_jsonl(tmp_path / f"{tag}.jsonl", recs))


def _best_audit(path, runs=3):
    best = float("inf")
    for _ in range(runs):
        clear_reader_caches()
        started = time.perf_counter()
        cli.run_audit(path, check_disk=False, agent="claude-code")
        best = min(best, time.perf_counter() - started)
    return best


@pytest.mark.parametrize("name,calls", AUDIT_SHAPES, ids=[s[0] for s in AUDIT_SHAPES])
def test_long_output_is_not_contradicted(tmp_path, name, calls):
    assert read(tmp_path, calls(1)) == (U25 if last_release_read(calls(1)[-1][2]) else V100)  # VERIFIED before


@pytest.mark.parametrize("name,calls", AUDIT_SHAPES, ids=[s[0] for s in AUDIT_SHAPES])
def test_long_output_audit_takes_linear_time(tmp_path, name, calls):
    one, two = _session(tmp_path, calls(1), "one"), _session(tmp_path, calls(2), "two")
    ratio = float("inf")
    for _ in range(3):  # a try over the bound is taken again, up to three times
        ratio = min(ratio, _best_audit(two) / _best_audit(one))
        if ratio < BOUND or ratio > SQUARE:
            break
    assert ratio < BOUND, f"two times the input took {ratio:.2f} times as long"


# The output reader alone. Each shape gets a size at which the reader takes some milliseconds (at about one
# millisecond the clock's own noise is too large a part of the time); the shapes the old reader read in square
# time keep a smaller size, read several times per timing, so a run of the old code ends in minutes.
READER_SHAPES = [
    ("many_lines_behind_one_label", lambda n: "web:test: line\n" * (n // 15) + "web:test:   1 failed", 80000, 1),
    ("long_lines_sharing_a_long_lead", lambda n: ("a: " + "b " * (n // 20) + "\n") * 10, 80000, 1),
    ("many_json_lines", lambda n: "{\"msg\":\"Tests: 1 passed, 1 total\"}\n" * (n // 34), 80000, 1),
    ("many_lines_ending_in_a_comma", lambda n: "a,\n" * (n // 3), 80000, 1),
    ("many_escapes", lambda n: (ESC + "[31m" + ESC + "(B" + ESC + "]8;;x" + ESC + "\\") * (n // 16) + "1 failed",
     80000, 1),
    ("a_count_list_with_long_words", lambda n: "1 abcdefghijklmnopq, " * (n // 21), 80000, 1),
    ("many_bun_fail_lines", lambda n: " 1 fail\n" * (n // 8), 80000, 1),
    ("bang_banners_with_exit_words", lambda n: "!!! Exit: " * (n // 10) + " !!!", 80000, 1),
    ("long_words_with_digits_on_two_lines", lambda n: ("1a" * (n // 4) + " x\n") * 2, 80000, 1),
    ("a_jest_list_with_no_total", lambda n: "Tests: " + "1 failed, " * (n // 10), 20000, 8),
    ("a_pytest_list_with_no_time", lambda n: "x " + "1 failed, " * (n // 10), 20000, 8),
    ("a_unittest_list_with_no_close", lambda n: "(" + "errors=1, " * (n // 10), 20000, 8),
]
SQUARE = 3.5  # a ratio this far over the bound is square work: a retry will not change it


def _best_call(text, reps, runs=5):
    best = float("inf")
    for _ in range(runs):
        started = time.perf_counter()
        for _ in range(reps):
            FAILURE_IN_OUTPUT.search(text)
        best = min(best, time.perf_counter() - started)
    return best


@pytest.mark.parametrize("name,make,size,reps", READER_SHAPES, ids=[s[0] for s in READER_SHAPES])
def test_long_output_reader_takes_linear_time(name, make, size, reps):
    one, two = make(size), make(2 * size)
    ratio = float("inf")
    for _ in range(3):  # a try over the bound is taken again, up to three times
        ratio = min(ratio, _best_call(two, reps) / _best_call(one, reps))
        if ratio < BOUND or ratio > SQUARE:
            break
    assert ratio < BOUND, f"two times the input took {ratio:.2f} times as long"
