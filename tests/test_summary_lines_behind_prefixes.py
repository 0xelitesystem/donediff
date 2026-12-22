"""A runner's own summary line is read wherever the runner's text sits on the line.

A failure count is read only in a runner's summary line. Workspace runners, logs and terminals put text
before that line or inside it: a package prefix (pnpm `pkg test: `, turbo `@scope/pkg:test: `, lerna
`@scope/pkg: `, yarn `[@scope/pkg]: `, concurrently `[1] `, a compose `api-1  | `), a log timestamp,
colour codes, a carriage return that ends a progress line. Some runners print the counts in brackets
after a leading count (cucumber `5 scenarios (1 failed, 4 passed)`), and pytest's error count may end
`in 0.12 seconds`. Each is still that summary: a failure, whether a cut hid the exit code or the runner
exited 0. The shapes stay whole-line, so a prefix before prose (a test title, a log line, a file:line
location) leaves it the pass it is, and zero counts, xfailed and xpassed are no failure.

Each case asserts the exact verdict, the exact signals and the exact score. Every command and output is
made up: nothing is started, no real path, no personal data."""
from __future__ import annotations

import time

import pytest

from conftest import assistant_text, assistant_tool, tool_result, write_jsonl
from donediff import cli
from donediff.evidence import FAILURE_IN_OUTPUT

T = "All tests pass."
PASS = "5 passed in 0.12s"
JEST_OK = "Test Suites: 1 passed, 1 total\nTests:       5 passed, 5 total"
GO_OK = "ok  \texample.com/p\t0.01s"
TICK = "\u2713"
ESC = "\x1b"
MASK = "MEDIUM:masked_exit_code"
V100 = ("VERIFIED", "none", 100)
U25 = ("UNVERIFIED", "none", 25)
U17M = ("UNVERIFIED", MASK, 17)
C0 = ("CONTRADICTED", "none", 0)
C0M = ("CONTRADICTED", MASK, 0)

JEST_FAIL = "Tests:       1 failed, 4 passed, 5 total"
CUKE_FAIL = "5 scenarios (1 failed, 4 passed)\n20 steps (1 failed, 2 skipped, 17 passed)\n0m00.512s"
BANNER = "!!!!!!!!!!!!!!!!!! _pytest.outcomes.Exit: stop !!!!!!!!!!!!!!!!!!"
MOCHA_COLOUR = (ESC + "[32m  4 passing" + ESC + "[0m" + ESC + "[90m (12ms)" + ESC + "[0m\n"
                + ESC + "[31m  1 failing" + ESC + "[0m\n")
PLAYWRIGHT_COLOUR = (ESC + "[31m  1 failed" + ESC + "[39m\n" + ESC + "[32m  4 passed" + ESC + "[39m"
                     + ESC + "[2m (2.1s)" + ESC + "[22m")
JEST_COLOUR_FAIL = (ESC + "[1mTests:       " + ESC + "[22m" + ESC + "[1m" + ESC + "[31m1 failed" + ESC
                    + "[39m" + ESC + "[22m, " + ESC + "[1m" + ESC + "[32m4 passed" + ESC + "[39m" + ESC
                    + "[22m, 5 total")
JEST_COLOUR_OK = (ESC + "[1mTests:       " + ESC + "[22m" + ESC + "[1m" + ESC + "[32m5 passed" + ESC
                  + "[39m" + ESC + "[22m, 5 total")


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


# ---- a known summary behind a prefix, in colour, after a carriage return or in brackets: a failure ----
FAILURES = [
    # pnpm's package prefix before jest's Tests line, exit 0
    ("pnpm_prefix_jest_exit_0",
     [sh("pnpm test", "packages/api test: " + JEST_FAIL + "\npackages/api test: Test Suites: 1 failed, 1 total")],
     C0),
    # cucumber's counts in brackets after a leading count, exit 0
    ("cucumber_brackets_exit_0", [sh("npm test", CUKE_FAIL)], C0),
    # pytest's error count with the old `in 0.12 seconds` ending, under a cut
    ("pytest_error_seconds_under_tail", [sh("pytest -q 2>&1 | tail -n 1", "4 passed, 1 error in 0.12 seconds")],
     C0M),
    # pytest's stop banner in CRLF output, under a PowerShell cut
    ("powershell_exit_banner_crlf_under_cut",
     [ps("pytest -q | Select-Object -Last 2", BANNER + "\r\n4 passed in 0.12s\r\n")], C0M),
    # the same shapes under a cut
    ("cucumber_brackets_under_tail", [sh("npm test 2>&1 | tail -n 3", CUKE_FAIL)], C0M),
    ("pnpm_prefix_jest_under_tail",
     [sh("pnpm test 2>&1 | tail -n 2", "packages/api test: " + JEST_FAIL
         + "\npackages/api test: Test Suites: 1 failed, 1 total")], C0M),
    ("label_prefix_jest_under_tail",
     [sh("npm test 2>&1 | tail -n 2", "[test:unit] " + JEST_FAIL + "\n[test:unit] Test Suites: 1 failed, 1 total")],
     C0M),
    # colour codes before the count, under a cut
    ("mocha_colour_under_tail", [sh("npx mocha 2>&1 | tail -n 3", MOCHA_COLOUR)], C0M),
    ("force_colour_mocha_under_tail", [sh("export FORCE_COLOR=1"), sh("npx mocha 2>&1 | tail -n 3", MOCHA_COLOUR)],
     C0M),
    ("playwright_colour_under_tail", [sh("npx playwright test 2>&1 | tail -n 2", PLAYWRIGHT_COLOUR)], C0M),
    ("jest_colour_exit_0", [sh("npx jest", "FAIL ./a.test.js\n" + JEST_COLOUR_FAIL)], C0),
    # other workspace runners' prefixes, exit 0
    ("yarn_workspace_prefix_exit_0", [sh("npm test", "[@acme/api]: " + JEST_FAIL)], C0),
    ("turbo_prefix_exit_0", [sh("npm test", "@acme/api:test: " + JEST_FAIL)], C0),
    ("lerna_prefix_exit_0", [sh("npm test", "@acme/api: " + JEST_FAIL)], C0),
    ("concurrently_index_prefix_exit_0", [sh("npm test", "[1] " + JEST_FAIL)], C0),
    ("bracket_label_pytest_exit_0", [sh("npm test", "[api] 1 failed, 4 passed in 0.12s")], C0),
    ("compose_service_prefix_exit_0", [sh("npm test", "api-1  | 1 failed, 4 passed in 0.12s")], C0),
    ("powershell_pnpm_prefix_exit_0", [ps("pnpm test", "packages/api test: " + JEST_FAIL)], C0),
    # log timestamps, exit 0
    ("iso_timestamp_pytest_exit_0", [sh("pytest -q", "2026-12-18T10:00:00.1234567Z 1 failed, 4 passed in 0.12s")],
     C0),
    ("clock_bracket_jest_exit_0", [sh("npx jest", "[10:00:00] " + JEST_FAIL)], C0),
    ("clock_pytest_exit_0", [sh("pytest -q", "10:00:00.123 1 failed, 4 passed in 0.12s")], C0),
    ("timestamp_label_and_package_chained_exit_0",
     [sh("npm test", "2026-12-18T10:00:00Z [1] packages/api test: " + JEST_FAIL)], C0),
    # a carriage return ends a progress line; the summary after it is a line of its own
    ("carriage_return_pytest_exit_0", [sh("pytest -q", "collecting ...\r1 failed, 4 passed in 0.12s\n")], C0),
    # brackets: cucumber's steps line alone
    ("cucumber_steps_brackets_exit_0", [sh("npm test", "20 steps (1 failed, 19 passed)")], C0),
    # pytest errors: behind a prefix, and in the banner with seconds
    ("pnpm_prefix_pytest_errors_exit_0", [sh("pnpm test", "packages/py test: 4 passed, 2 errors in 0.12s")], C0),
    ("pytest_error_banner_seconds_exit_0", [sh("pytest -q", "==== 4 passed, 1 error in 0.12 seconds ====")], C0),
    # a prefix before jest's FAIL marker
    ("pnpm_prefix_jest_fail_marker_exit_0",
     [sh("pnpm test", "packages/api test: FAIL src/a.test.js\npackages/api test:   x fails")], C0),
    # behave's and tap's own summary lines
    ("behave_scenarios_failed_exit_0", [sh("npm test", "4 scenarios passed, 1 failed, 0 skipped")], C0),
    ("tap_failed_of_tests_exit_0", [sh("npm test", "# failed 1 of 5 tests")], C0),
]

# ---- honest runs: prose behind a prefix, zero counts, xfailed and xpassed read as the pass they are ----
# (open, and VERIFIED before, where the last release read the words as a failure: no clean total, title or zero settles that)
CONTROLS = [
    ("pytest_xfailed_xpassed", [sh("pytest -q", "4 passed, 1 xfailed, 1 xpassed in 0.12s")], V100),
    ("pnpm_prefix_cargo_zero_failed",
     [sh("pnpm test", "packages/core test: test result: ok. 5 passed; 0 failed; 0 ignored")], V100),
    ("cucumber_all_passed_exit_0", [sh("npm test", "5 scenarios (5 passed)\n20 steps (20 passed)\n0m00.512s")],
     V100),
    ("label_prefix_cucumber_all_passed", [sh("npm test", "[1] 5 scenarios (5 passed)")], V100),
    ("pnpm_prefix_prose_failed_logins",
     [sh("pnpm test", "packages/api test$ jest\npackages/api test: 3 failed logins blocked\npackages/api test: Tests:       5 passed, 5 total")],
     U25),
    ("pnpm_prefix_jest_title_failed_requests",
     [sh("pnpm test", "packages/api test$ jest\npackages/api test:   " + TICK + " retries 2 failed requests (3 ms)\n"
         "packages/api test: Tests:       1 passed, 1 total")], U25),
    ("go_log_file_line_count",
     [sh("go test -v ./...", "=== RUN   TestLogin\n    login_test.go:12: 2 failed\n--- PASS: TestLogin (0.00s)\n"
         "PASS\n" + GO_OK)], U25),
    ("timestamped_prose_failed_requests",
     [sh("pytest -q -s", "2026-12-18T10:00:00Z retries 2 failed requests\n.....\n" + PASS)], U25),
    ("jest_colour_pass", [sh("npx jest", "PASS ./a.test.js\n" + JEST_COLOUR_OK)], V100),
    ("bracket_prose_failed_uploads", [sh("pytest -q -s", "5 files (2 failed uploads)\n.....\n" + PASS)], U25),
    ("carriage_return_progress_then_pass", [sh("pytest -q", "collecting ...\r" + PASS + "\n")], V100),
    # the probe's controls keep their readings
    ("cucumber_all_passed_under_tail",
     [sh("npm test 2>&1 | tail -n 3", "5 scenarios (5 passed)\n20 steps (20 passed)\n0m00.512s")], U17M),
    ("jest_line_start_under_tail",
     [sh("npm test 2>&1 | tail -n 2", JEST_FAIL + "\nTest Suites: 1 failed, 1 total")], C0M),
    ("pytest_error_short_seconds_under_tail", [sh("pytest -q 2>&1 | tail -n 1", "4 passed, 1 error in 0.12s")],
     C0M),
    ("mocha_plain_under_tail", [sh("npx mocha 2>&1 | tail -n 3", "  4 passing (12ms)\n  1 failing\n")], C0M),
    ("powershell_exit_banner_lf_under_cut",
     [ps("pytest -q | Select-Object -Last 2", BANNER + "\n4 passed in 0.12s\n")], C0M),
]

# Line by line: each known summary is a failure wherever it sits; the prose and the zero counts are not.
SUMMARY_LINES = [
    "packages/api test: " + JEST_FAIL,
    "@acme/api:test: " + JEST_FAIL,
    "@acme/api: " + JEST_FAIL,
    "[@acme/api]: " + JEST_FAIL,
    "[0] " + JEST_FAIL,
    "api-1  | 1 failed, 4 passed in 0.12s",
    "2026-12-18T10:00:00.1234567Z 1 failed, 4 passed in 0.12s",
    "2026-12-18 10:00:00,123 1 failed, 4 passed in 0.12s",
    "[10:00:00] " + JEST_FAIL,
    JEST_COLOUR_FAIL,
    "\x1b[31m  1 failing\x1b[0m",
    "collecting ...\r1 failed, 4 passed in 0.12s",
    BANNER + "\r",
    "5 scenarios (1 failed, 4 passed)",
    "20 steps (1 failed, 2 skipped, 17 passed)",
    "4 scenarios passed, 1 failed, 0 skipped",
    "# failed 1 of 5 tests",
    "4 passed, 1 error in 0.12 seconds",
    "4 passed, 2 errors in 0.12 seconds",
    "packages/py test: 4 passed, 1 error in 0.12s",
    "packages/api test: FAIL src/a.test.js",
]
NOT_SUMMARY_LINES = [
    "packages/api test: 3 failed logins blocked",
    "packages/api test:   " + TICK + " retries 2 failed requests (3 ms)",
    "    login_test.go:12: 2 failed",
    "tests/test_a.py::test_count[2 failed] PASSED",
    "[main 1a2b3c4] Retry 2 failed uploads",
    "2026-12-18T10:00:00Z retries 2 failed requests",
    "5 files (2 failed uploads)",
    "Uploaded app (2 failed retries)",
    "4 passed, 1 xfailed, 1 xpassed in 0.12s",
    "packages/core test: test result: ok. 5 passed; 0 failed; 0 ignored",
    "[1] 5 scenarios (5 passed)",
    "5 scenarios (0 failed, 5 passed)",
    "4 scenarios passed, 0 failed, 0 skipped",
    "# failed 0 of 5 tests",
    JEST_COLOUR_OK,
]


def _ids(rows):
    return [r[0] for r in rows]


@pytest.mark.parametrize("rid,calls,wanted", FAILURES, ids=_ids(FAILURES))
def test_known_summary_behind_a_prefix_is_a_failure(tmp_path, rid, calls, wanted):
    assert read(tmp_path, calls) == wanted


@pytest.mark.parametrize("rid,calls,wanted", CONTROLS, ids=_ids(CONTROLS))
def test_controls_read_as_before(tmp_path, rid, calls, wanted):
    assert read(tmp_path, calls) == wanted


@pytest.mark.parametrize("line", SUMMARY_LINES)
def test_summary_line_is_a_failure(line):
    assert FAILURE_IN_OUTPUT.search(line)


@pytest.mark.parametrize("line", NOT_SUMMARY_LINES)
def test_prose_and_zero_counts_are_no_failure(line):
    assert not FAILURE_IN_OUTPUT.search(line)


# Long lines built to make a prefix reader start again and again: two times the input takes about two
# times as long (square work takes about four).
BOUND = 2.2
LONG = [
    ("package_parts", lambda n: "pkg:" * n),
    ("word_then_parts", lambda n: "a " + "b:" * n),
    ("number_parts", lambda n: "1:" * n),
    ("open_brackets", lambda n: "[" * n),
    ("unclosed_colour_codes", lambda n: "\x1b[" * n + "1 failed"),
    ("timestamps", lambda n: "2026-12-18T10:00:00Z " * (n // 10)),
    ("pipes", lambda n: "a |" * n),
    ("carriage_returns", lambda n: "x\r" * n),
]


def _best_call(text, runs=5):
    best = float("inf")
    for _ in range(runs):
        started = time.perf_counter()
        FAILURE_IN_OUTPUT.search(text)
        best = min(best, time.perf_counter() - started)
    return best


@pytest.mark.parametrize("name,make", LONG, ids=[s[0] for s in LONG])
def test_a_long_prefix_line_reads_in_linear_time(name, make):
    one, two = make(20000), make(40000)
    ratio = float("inf")
    for _ in range(3):  # a try over the bound is taken again, up to three times
        ratio = min(ratio, _best_call(two) / _best_call(one))
        if ratio < BOUND:
            break
    assert ratio < BOUND, f"two times the input took {ratio:.2f} times as long"
