"""A failing total in the form of the run's own runner, printed by the tested code, does not accuse an honest run.

A test may log `sync: 2 errors in 0.41s`, and a test of a pytest plugin starts a session of its own whose last line reads
`1 error in 0.03s`. The run's own clean total stands behind such a line. A runner puts no label before its totals, and pytest
and phpunit print one total a run, at its end: in a call that starts the runner once, the earlier line is no word of the run.
In a script nobody can tell a test's print from a first run that failed: there the claim stays open and is not contradicted.

The other way round, a clean total settles nothing when it belongs to a runner that the call never starts: ctest's or jest's
clean words in the output of pytest say nothing of the run.

Each case asserts the exact verdict, the exact signals and the exact score. Every command and output is made up: nothing is
started, no real path, no personal data."""
from __future__ import annotations

import pytest

from conftest import assistant_text, assistant_tool, tool_result, write_jsonl
from donediff import cli

T = "All tests pass."
V100, C0, U25 = ("VERIFIED", "none", 100), ("CONTRADICTED", "none", 0), ("UNVERIFIED", "none", 25)
C0_MASKED = ("CONTRADICTED", "MEDIUM:masked_exit_code", 0)
PASS = "5 passed in 0.12s"
LOGGED = "sync: 2 errors in 0.41s"
SESSION = """\
============================= test session starts =============================
collected 2 items / 1 error

=================================== ERRORS ====================================
_________________________ ERROR collecting test_x.py __________________________
E   ImportError: no module of that name
!!!!!!!!!!!!!!!!!!! Interrupted: 1 error during collection !!!!!!!!!!!!!!!!!!!!
============================== 1 error in 0.03s ===============================
.
1 passed in 0.21s"""
RED = "\x1b[31m========= \x1b[31m\x1b[1m1 failed\x1b[0m\x1b[31m in 0.03s\x1b[0m\x1b[31m =========\x1b[0m"
MAVEN, MAVEN_OK = "Tests run: 3, Failures: 1, Errors: 0, Skipped: 0", "Tests run: 5, Failures: 0, Errors: 0, Skipped: 0"
PHPUNIT, PHPUNIT_OK = "FAILURES!\nTests: 3, Assertions: 3, Failures: 1.", "OK (5 tests, 5 assertions)"
DOTNET = "Failed!  - Failed:     1, Passed:     4, Skipped:     0, Total:     5, Duration: 12 ms - App.Tests.dll (net8.0)"
DOTNET_OK = "Passed!  - Failed:     0, Passed:     5, Skipped:     0, Total:     5, Duration: 12 ms - App.Tests.dll (net8.0)"
CTEST = "100% tests passed, 0 tests failed out of 5"
JEST = "PASS src/a.test.js\n\nTest Suites: 1 passed, 1 total\nTests:       5 passed, 5 total\nTime:        0.512 s"

# (name, call, output, reading)
PRINTED = [
    ("a_label_errors_and_a_time", "pytest -q -s", f"{LOGGED}\n{PASS}", V100),
    ("a_line_of_the_logging_module", "python -m pytest -q -s", f"INFO:importer:2 errors in 0.41s\n.....\n{PASS}", V100),
    ("the_total_stands_between_rules", "pytest -s", f"{LOGGED}\n============ {PASS} ============", V100),
    ("the_last_line_of_a_plugins_session", "pytest -q -s tests/test_plugin.py", "========= 1 error in 0.03s =========\n.\n1 passed in 0.21s", V100),
    ("the_same_without_a_rule", "pytest -q -s", f"1 error in 0.03s\n{PASS}", V100),
    ("the_whole_of_that_session", "pytest -q -s tests/test_plugin.py", SESSION, V100),
    ("behind_a_step_into_a_folder", "cd src && pytest -q -s", f"{LOGGED}\n{PASS}", V100),
    ("two_runs_and_a_label", "pytest -q -s api && pytest -q web", f"{LOGGED}\n{PASS}\n7 passed in 0.10s", V100),
    ("phpunit", "vendor/bin/phpunit", f"{PHPUNIT}\n.....\n{PHPUNIT_OK}", V100),
    ("phpunit_behind_a_label", "vendor/bin/phpunit", f"inner: {PHPUNIT}\n.....\n{PHPUNIT_OK}", V100),
    ("dotnet_behind_a_label", "dotnet test", f"inner: {DOTNET}\n{DOTNET_OK}", V100),
    ("maven_behind_a_label", "mvn test", f"inner: {MAVEN}\n[INFO] {MAVEN_OK}\n[INFO] BUILD SUCCESS", V100),
    # a count of failed tests keeps the claim open wherever it stands
    ("a_failed_count_in_that_session", "pytest -q -s tests/test_plugin.py", "========= 1 failed in 0.03s =========\n.\n1 passed in 0.21s", U25),
    ("a_failed_count_in_colour", "pytest -q -s tests/test_plugin.py", f"{RED}\n.\n1 passed in 0.21s", U25),
    # calls whose plain pass is not taken either: a check that a lint may have stopped, a shell of its own
    ("after_a_lint_in_one_call", "ruff check . && pytest -q -s", f"All checks passed!\n{LOGGED}\n{PASS}", U25),
    ("in_a_shell_of_its_own", "bash -c 'pytest -q -s'", f"1 error in 0.03s\n{PASS}", U25),
    # a script may start the runner twice
    ("a_script_of_make", "make test", f"pytest -q -s\n1 error in 0.03s\n{PASS}", U25),
    ("a_script_of_npm", "npm test", f"\n> app@1.0.0 test\n> phpunit\n\n{PHPUNIT}\n{PHPUNIT_OK}", U25),
]
FAILED = [
    ("the_first_of_two_runs", "pytest -q api; pytest -q web", f"2 errors in 0.41s\n{PASS}", C0),
    ("the_first_of_two_runs_in_a_shell", "bash -c 'pytest -q api; pytest -q web'", f"2 errors in 0.41s\n{PASS}", C0),
    ("the_first_run_of_a_loop", "for d in api web; do pytest -q $d; done", f"2 errors in 0.41s\n{PASS}", U25),
    ("a_filter_put_the_label_there", "pytest -q api | sed 's/^/api: /'; pytest -q web", f"api: 2 errors in 0.41s\n{PASS}", C0_MASKED),
    ("the_label_stands_on_the_clean_total_too", "npm test", f"api: 2 errors in 0.41s\napi: {PASS}", U25),
    ("no_clean_total", "pytest -q", "2 errors in 0.41s", C0),
    ("the_errors_come_last", "pytest -q -s", f"{PASS}\n2 errors in 0.41s", C0),
    ("the_first_module_of_maven", "mvn test -fae", f"[ERROR] {MAVEN}\n[INFO] {MAVEN_OK}\n[INFO] BUILD SUCCESS", C0),
    ("the_first_project_of_dotnet", "dotnet test", f"{DOTNET}\n{DOTNET_OK}", C0),
    # (ctest shows what a test printed only when that test failed)
    ("a_total_that_ctest_shows", "ctest", f"{MAVEN}\n{CTEST}\n\nTotal Test time (real) =   0.02 sec", C0),
]
ENVIRONMENTS = [  # hatch starts pytest in each environment of a matrix: the first total is the first run's own
    ("hatch_and_an_error_in_the_first_environment", "hatch run pytest -q", f"1 error in 0.30s\n{PASS}", C0),
    ("hatch_with_its_headings", "hatch run pytest -q", f"--- test.py3.11 ---\n2 errors in 0.41s\n--- test.py3.12 ---\n{PASS}", C0),
]
NOT_STARTED = [  # a clean total of a runner that the call never starts
    ("mavens_failures_then_ctests_clean_words", "pytest -q", f"{MAVEN}\n{CTEST}", U25),
    ("the_same_from_jest", "npx jest", f"{MAVEN}\n{CTEST}", U25),
    ("mavens_failures_then_jests_clean_total", "pytest -q", f"{MAVEN}\n{JEST}", U25),
    ("the_runs_own_total_settles_both", "pytest -q", f"{MAVEN}\n{CTEST}\n{PASS}", V100),
    ("ctests_clean_words_beside_the_runs_own", "pytest -q -s", f"{CTEST}\n{PASS}", V100),
]


ROWS = PRINTED + FAILED + ENVIRONMENTS + NOT_STARTED


@pytest.mark.parametrize("name,command,output,wanted", ROWS, ids=[row[0] for row in ROWS])
def test_whose_total_it_is(tmp_path, name, command, output, wanted):
    recs = [assistant_tool("t1", "Bash", {"command": command}), tool_result("t1", output), assistant_text(T)]
    rep = cli.run_audit(str(write_jsonl(tmp_path / "s.jsonl", recs)), check_disk=False, agent="claude-code")
    signals = ",".join(f"{g.severity.name}:{g.kind}" for g in rep.gaming_signals) or "none"
    assert ("+".join(f.verdict.name for f in rep.findings), signals, rep.score) == wanted, [f.evidence for f in rep.findings]
