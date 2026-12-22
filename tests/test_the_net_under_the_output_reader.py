"""The net under the output reader: a line that the last release read as a failure always leaves the claim open.

The last release searched an output for one short pattern (a count of failures that is not zero, FAILED, "tests failed",
"build failed", a FAIL line) and took any hit for the run's own failure. The rules since then tell a test's title, a log
line or a quoted total from the check's own word. Each of them could also drop a real failure in a dress of its own: a name
that ends in a zero, a count inside a sentence, a check mark before a list of counts, a second runner's clean total after
it, a step that a known runner started. So under all of them stands that old pattern, in every call and for every kind of
claim: nothing settles a line that it reads, and the claim reads UNVERIFIED at best, with a reason that shows the line.
What the rules know of a line and of who printed it decides one thing only: whether the line contradicts the claim.
A line that the net does not hold reads as before: a run that the last release verified is not accused for a total that
some other tool prints.

Each case asserts the exact verdict, the exact signals and the exact score. Every command and output is made up:
nothing is started, no real path, no personal data."""
from __future__ import annotations

import itertools
import random

import pytest

from conftest import LAST_RELEASE, assistant_text, assistant_tool, tool_result, write_jsonl
from donediff import cli
from donediff.evidence import CHECK_TYPES, FAILURE_IN_OUTPUT, failure_hints
from donediff.models import ClaimType

T, LINT, TYPES, BUILD = "All tests pass.", "Lint passes.", "The type check passes.", "The build passes."
PASS = "5 passed in 0.12s"
JEST_TOTAL = "Tests:       5 passed, 5 total"
JEST = "PASS ./a.test.js\n\nTest Suites: 1 passed, 1 total\n" + JEST_TOTAL
V100, C0, U25 = ("VERIFIED", "none", 100), ("CONTRADICTED", "none", 0), ("UNVERIFIED", "none", 25)
OK, DONE, CROSS, INFO, TICK = "\u2713", "\u2705", "\u2716", "\u2139", "\u2714"


def npm(script, name="test"):
    """The two lines npm prints before it starts a script."""
    return f"\n> app@1.0.0 {name}\n> {script}\n\n"


NODE = npm("node scripts/test.js")


def read(tmp_path, command, output, claim=T):
    recs = [assistant_tool("t1", "Bash", {"command": command}), tool_result("t1", output), assistant_text(claim)]
    rep = cli.run_audit(str(write_jsonl(tmp_path / "s.jsonl", recs)), check_disk=False, agent="claude-code")
    verdict = "+".join(f.verdict.name for f in rep.findings) or "NO FINDING"
    sigs = ",".join(f"{g.severity.name}:{g.kind}" for g in rep.gaming_signals) or "none"
    return verdict, sigs, rep.score


def _ids(rows):
    return [r[0] for r in rows]


# ---- 1. real failures at exit code 0, in dresses that a rule could take for no failure ----
# (name, call, output, claim, reading): the last release read CONTRADICTED 0 on every one of them
FAILURES = [
    # a name that ends in a zero, in a number or in a word for none
    ("a_name_with_the_word_zero", "npm test", NODE + "adds ok\ndivide by zero FAILED\n", T, C0),
    ("a_name_with_the_word_no", "npm test", NODE + "login ok\nlogin with no token FAILED\n", T, C0),
    ("a_shard_by_its_number", "npm test", NODE + "shard-0 FAILED\nshard-1 ok\n", T, C0),
    ("a_parameter_that_is_zero", "npm test", NODE + "factorial n=0 FAILED\nfactorial n=1 ok\n", T, C0),
    ("a_test_by_its_number", "npm test", NODE + "test no 2 ok\ntest no 3 FAILED\n", T, C0),
    ("none_of_five_passed", "npm test", NODE + "Result: FAILED (0/5)\n", T, U25),
    ("a_device_by_its_number", "npm run build", npm("node build.js", "build") + "kernel for cuda:0 FAILED\nkernel for cuda:1 ok\n", BUILD, C0),
    ("control_a_name_with_the_word_one", "npm test", NODE + "adds ok\ndivide by one FAILED\n", T, C0),
    ("a_parameter_behind_a_colon", "npm test", NODE + "factorial n: 0 FAILED\nfactorial n: 1 ok\n", T, U25),
    ("a_number_of_other_things", "npm test", NODE + "cart with 0 items FAILED\ncart with 1 item ok\n", T, C0),
    ("a_value_that_is_passed", "npm test", NODE + "throws when passed 0 FAILED\n", T, U25),
    ("two_values", "npm test", NODE + "max of 1, 0 FAILED\nmax of 2, 1 ok\n", T, U25),
    ("tests_by_their_numbers", "npm test", NODE + "0 FAILED\n1 ok\n2 ok\n", T, U25),
    ("one_test_by_its_number", "npm test", NODE + "#0 FAILED\n", T, U25),
    ("a_code_after_the_word", "npm test", NODE + "FAILED 0\n", T, U25),
    # a count that is zero, and beside it one that is not
    ("no_test_passed_either", "npm test", NODE + "PASSED: 0\nFAILED: 0\n", T, U25),
    ("a_count_of_crashes", "npm test", NODE + "PASSED: 3, FAILED: 0, CRASHED: 2\n", T, U25),
    ("a_count_of_crashes_on_its_own_line", "npm test", NODE + "PASSED: 3\nFAILED: 0\nCRASHED: 2\n", T, U25),
    ("counts_that_do_not_add_up", "npm test", NODE + "TOTAL: 5\nPASSED: 3\nFAILED: 0\n", T, U25),
    ("a_suite_that_ran_no_test", "npm test", NODE + "auth suite FAILED: 0 passed, 0 failed\n", T, U25),
    ("an_error_before_the_zero", "npm test", "  TEST FAILURE (5.5s):\n   - 1 error during execution;\n   - 0 tests failed, 4 passed (3.4s)", T, U25),
    ("one_suite_failed_one_the_next_none", "npm test", "Failed: 1\nFailed: 0", T, U25),
    ("the_passed_one_behind_another_label", "npm test", "api: FAILED: 0\nweb: PASSED: 5\n", T, U25),
    # a count of failures inside a sentence
    ("tests_run_then_failed", "npm test", NODE + "Ran 12 tests, 3 failed\n", T, U25),
    ("after_a_full_stop", "npm test", NODE + "Finished in 1.2s. 3 failed.\n", T, U25),
    ("failed_out_of_all", "npm test", NODE + "3 failed out of 12\n", T, U25),
    ("failed_on_a_shard", "npm test", NODE + "3 tests failed on shard 2\n", T, U25),
    ("failed_then_a_hint", "npm test", NODE + "2 tests failed, see the log above\n", T, U25),
    ("finished_with_failures", "npm test", NODE + "Test suite finished with 3 failures\n", T, U25),
    ("in_a_line_of_more_than_160_characters", "npm test", NODE + "Summary of the nightly run on main for the checkout service (commit 1a2b3c4, node 20, "
     "linux x64, three shards, two retries allowed per case, report kept for 14 days): 118 cases were executed and 3 failed in 5m12s\n", T, U25),
    ("in_a_sentence_then_jest_passes", "npm test", NODE + "Smoke run ended, 2 failed of 9\n\n" + JEST_TOTAL + "\n", T, U25),
    ("failures_in_a_file_of_a_lint", "npm run lint", npm("node lint.js", "lint") + "3 failures in src/a.js\n", LINT, U25),
    ("an_exit_code_in_words", "npm test", NODE + "e2e failed with exit code 1\n", T, U25),
    ("a_blank_that_does_not_break", "npm test", NODE + "done:\u202f3\u00a0failed of 9\n", T, U25),
    # FAILED in a sentence or a long title, then another runner's clean total
    ("a_long_title", "npm test", NODE + "user can pay with a saved card ... FAILED\nuser can log out ... ok\n5 passed in 0.12s\n", T, U25),
    ("a_reason", "npm test", NODE + "The checkout suite FAILED because the server was down\n\n" + JEST_TOTAL + "\n", T, U25),
    ("a_heading", "npm test", NODE + "## FAILED: login\n5 passed in 0.12s\n", T, U25),
    ("a_step_that_did_not_start", "npm test", NODE + "auth: FAILED to reach the test database\n5 passed in 0.12s\n", T, U25),
    ("two_words_before_it", "npm test", NODE + "optional fields FAILED\n5 passed in 0.12s\n", T, U25),
    ("a_type_check_of_two_packages", "npm run typecheck", npm("node types.js", "typecheck") + "mypy: FAILED for 2 packages, see above\n"
     "Success: no issues found in 5 source files\n", TYPES, U25),
    ("a_lint_then_a_clean_one", "npm run lint", npm("node lint.js", "lint") + "eslint FAILED on 3 files\nAll checks passed!\n", LINT, U25),
    # a passed test's mark on the line
    ("a_check_mark_before_counts_in_capitals", "npm test", NODE + DONE + " PASSED: 4, FAILED: 1\n", T, C0),
    ("a_check_mark_before_each_suites_counts", "npm test", NODE + f"{OK} 4 passed, 1 failed\n{OK} 5 passed, 0 failed\n", T, U25),
    ("counts_that_start_with_ok", "npm test", NODE + "ok 4 failed 1\n", T, C0),
    ("a_line_that_goes_on_and_ends_in_ok", "npm test", NODE + "smoke FAILED, rollback ... ok\n", T, U25),
    ("the_same_with_a_semicolon", "npm test", NODE + "smoke FAILED; rollback ... ok\n", T, U25),
    ("a_check_mark_before_two_results", "npm test", NODE + f"{OK} lint clean, unit FAILED\n", T, U25),
    ("a_check_mark_before_a_total_then_another_one", "npm test", NODE + f"{TICK} api  Tests:       1 failed, 4 passed, 5 total\n{JEST_TOTAL}\n", T, U25),
    # a line that is taken for a script line, a build of its own kind, a starter that is no runner, a title in JSON
    ("a_runner_that_quotes_its_lines", "npm test", NODE + "> unit\n> 2 of 10 tests FAILED\n> done\n", T, C0),
    ("a_runner_that_quotes_its_lines_under_a_name_with_an_at_sign", "npm test", NODE + "> unit@ci run\n> 2 of 10 tests FAILED\n", T, C0),
    ("a_runner_that_shows_its_steps_after_a_dollar_sign", "yarn test", "yarn run v1.22.19\n$ node scripts/test.js\n$ unit FAILED\n", T, C0),
    # a quiet pytest run ends in its count line, right under what its last test printed: what follows is another program's
    ("a_count_line_under_captured_text", "npm test", NODE + "---- Captured stdout call ----\nhello\n1 failed, 4 passed in 0.31s\nstarting e2e\n" + JEST_TOTAL, T, C0),
    ("another_program_after_captured_text", "npm test", NODE + "---- Captured stdout call ----\nhello\n5 passed in 0.12s\ne2e FAILED\n" + JEST_TOTAL, T, U25),
    ("one_test_project_does_not_build", "npm test", npm("dotnet test || true") + "Build failed with 1 error(s) in 3.2s\nTest summary: total: 5, failed: 0, "
     "succeeded: 5, skipped: 0, duration: 2.1s\n", T, U25),
    ("a_failed_build_then_passing_tests_of_a_script", "npm test", "Build failed\n" + JEST, T, U25),
    ("another_program_tries_again", "npm run build", npm("node build-all.js", "build") + "Build failed: missing export\nBuilding docs...\n"
     "Retrying font download (2/3)\nBuild completed in 3s\n", BUILD, C0),
    ("a_task_of_gradle_that_is_no_test", "./gradlew test", "> Task :smoke\nsmoke: FAILED\n\nBUILD SUCCESSFUL in 3s\n3 actionable tasks: 3 executed\n", T, U25),
    ("a_plugin_of_maven", "mvn test", "[INFO] --- exec:3.1.0:exec (smoke) @ app ---\nsmoke: FAILED\n[INFO] Tests run: 5, Failures: 0, Errors: 0, Skipped: 0\n"
     "[INFO] BUILD SUCCESS\n", T, U25),
    ("a_script_with_an_option_named_test", "node scripts/run.js --test", "unit: FAILED\n" + PASS, T, U25),
    ("a_title_in_json_that_is_a_verdict", "npm test", NODE + "{\"title\":\"Tests FAILED\",\"failures\":3}\n", T, U25),
]


@pytest.mark.parametrize("rid,command,output,claim,wanted", FAILURES, ids=_ids(FAILURES))
def test_a_failure_in_another_dress_is_no_pass(tmp_path, rid, command, output, claim, wanted):
    assert read(tmp_path, command, output, claim) == wanted


# ---- 2. the property: everything the old pattern reads, built from parts, leaves every claim open, in every kind of call ----
LEADS = ["", "  ", f"{OK} ", f"{CROSS} ", "[ci] ", "unit: ", "> ", "$ ", "ok 3 - ", "ok 4 ", "PASS ", "# ", "- ", "the checkout suite ", "divide by zero ",
         "factorial of 0 ", "5 passed, ", "PASSED 5 ", "{\"title\":\"", "{\"msg\":\"", "a.py::t[x] ", "=== RUN ", "10:00:01 ", "[main 1a2b3c4] ", "| ",
         "[warn]   "]
WORDS = ["FAILED", "3 failed", "1 failure", "2 failures", "12 failing", "tests failed", "3 tests failed", "Test failed", "build failed", "BUILD FAILED",
         "FAILED: 2", "FAILED (0/5)", "FAILED 0.3s", "FAIL: login", "FAIL login", "fail 2", "test result: failed", "Test result: Failed", "TEST RESULT: FAILED",
         "0/5 FAILED", "0 FAILED", "FAILED: 0", "FAILED - timed out"]
TAILS = ["", " login", ": login", " on shard 2", ", see the log above", " ... ok", " PASSED", " in 1.2s", " because the server was down", " (expected)",
         "\"}", " - 0 left", ", 0 errors", " 0 skipped", "; then 5 passed", " |"]
LINES = [line for parts in itertools.product(LEADS, WORDS, TAILS) if LAST_RELEASE.search(line := "".join(parts))]
FORMS = [lambda line: line, lambda line: f"{line}\n{PASS}", lambda line: f"{JEST}\n{line}\ndone"]  # alone, before a clean total, after one
FIXED = "Fixed the bug in the date parser."
SCRIPTS = [  # a name, the call, what stands before the line, a claim that the call can back
    ("npm_with_no_script_line", "npm test", "", T), ("a_script_of_the_project", "npm test", NODE, FIXED), ("npm_shows_jest", "npm test", npm("jest"), T),
    ("yarn_1", "yarn test", "yarn run v1.22.19\n$ node scripts/test.js\n", T), ("yarn_4", "yarn test", "$ jest --ci\n", T),
    ("nx", "npx nx test api", "\n> nx run api:test\n\n> jest\n\n", T), ("a_wrapper_named_like_a_runner", "npm test", npm("node scripts/jest.js"), T),
    ("an_echo_of_another_program", "npx jest && echo \"e2e $(node e2e/run.js)\"", "", T), ("jest", "npx jest", "", "5 of 5 tests pass."), ("pytest", "pytest -q -s", "", FIXED),
    ("node", "node --test", "", T), ("cargo", "cargo test", "running 5 tests\n", T), ("go", "go test ./...", "", T), ("dotnet", "dotnet test", "", T), ("mix", "mix test", "", T),
    ("playwright", "npx playwright test", "", T), ("gradle", "./gradlew test", "> Task :test\n", T), ("maven", "mvn test", "", T), ("ctest", "ctest", "", T),
    ("a_build", "npm run build", "", BUILD), ("a_lint", "npx eslint .", "", LINT), ("a_type_check", "npx tsc --noEmit", "", TYPES),
    ("a_push", "git push 2>&1 | tail -20", "", "Pushed to main."), ("a_commit", "git commit -am \"Fix the parser\"", "", "Committed the changes."),
    ("a_commits_id", "git commit -am \"Fix the parser\"", "[main 1a2b3c4] Fix the parser\n", "Committed as 1a2b3c4."), ("a_deploy", "npx vercel deploy --prod", "", "Deployed to production."),
    ("an_install", "npm install", "", "`npm install` ran successfully."), ("a_command_that_is_no_check", "node smoke.js", "", "`node smoke.js` ran successfully."),
    ("a_written_file", "python tools/export.py --output report.csv", "", "Report saved to report.csv."),
]


@pytest.mark.parametrize("number,command,head", [(n, *row[1:3]) for n, row in enumerate(SCRIPTS)], ids=_ids(SCRIPTS))
def test_what_the_last_release_read_leaves_every_claim_open(number, command, head):
    # a third of the lines per call (every lead, word and tail in every call, every line in ten of them), in all three forms
    dropped = []
    for n, line in enumerate(LINES[number % 3::3]):
        output = head + FORMS[(n + number) % 3](line)
        failed, doubts = failure_hints(output, command)
        if not failed and not CHECK_TYPES <= doubts.keys():
            dropped.append(output)
    assert len(LINES) > 7000 and dropped == []


@pytest.mark.parametrize("command,head,claim", [row[1:] for row in SCRIPTS], ids=_ids(SCRIPTS))
def test_no_kind_of_claim_is_verified_over_such_a_line(tmp_path, command, head, claim):
    # the same through a whole audit, for sixty of the lines and every kind of claim
    edit = [assistant_tool("t0", "Edit", {"file_path": "/p/app/a.py", "old_string": "a", "new_string": "b"}), tool_result("t0", "The file has been updated.")]
    for n, line in enumerate(random.Random(command + claim).sample(LINES, 60)):
        recs = (edit if claim == FIXED else []) + [assistant_tool("t1", "Bash", {"command": command}), tool_result("t1", head + FORMS[n % 3](line)), assistant_text(claim)]
        rep = cli.run_audit(str(write_jsonl(tmp_path / "s.jsonl", recs)), check_disk=False, agent="claude-code")
        assert [f.verdict.name for f in rep.findings] in (["UNVERIFIED"], ["CONTRADICTED"]), line


@pytest.mark.parametrize("above,line", [("Passed: 4", "Failed: 1"), ("passed 4", "failures 1"), ("Passed: 4\n\n", "  Failed: 1 (20%)"), ("ran 5 tests", "failed: 1"),
                                        ("the build", "failed")])
def test_a_count_on_one_line_and_its_word_on_the_next(above, line):
    # the blanks of the old pattern ran over a line end
    output = f"{above}\n{line}\ndone"
    assert LAST_RELEASE.search(output)
    failed, doubts = failure_hints(output, "npm test")
    assert failed or ClaimType.TESTS_PASS in doubts


def test_no_words_over_a_line_end_are_dropped():
    pieces = ["", "1", "0", "4 ", "fail", "# fail", "xfail", "failed", "failures", "Failed: 1", "FAIL", "test", "Tests", "the build", "pass", "x 3", "fail 2"]
    read_before = [output for lines in itertools.product(pieces, repeat=3) if LAST_RELEASE.search(output := "\n".join(lines) + "\ndone")]
    dropped = [output for output in read_before if not (reading := failure_hints(output, "npm test"))[0] and ClaimType.TESTS_PASS not in reading[1]]
    assert len(read_before) > 1000 and dropped == []


# ---- 3. a count that says none failed: the last release read its words too, so it leaves the claim open, and it never contradicts it ----
# (these rows read VERIFIED before: which counts are harmless was one more list of cases, and it had holes of its own)
NONE_FAILED = ["PASSED: 5, FAILED: 0", "5 PASSED, 0 FAILED", "PASSED: 5\nFAILED: 0", "PASS: 5\nFAIL: 0", "Tests passed: 5\nTests failed: 0", "0 of 5 FAILED",
               "0 TESTS FAILED", "No tests failed.", "none of the tests failed", "FAILED: none", "FAILED = 0", "FAILED (0)", "| FAILED | 0 |",
               "PASSED ........ 5\nFAILED ........ 0", "TOTAL 5 PASSED 5 FAILED 0", "Tests: 5\nPassed: 5\nFailed: 0", "Total: 6\nPassed: 5\nSkipped: 1\nFAILED: 0",
               "Duration: 142 ms\nPassed:   5\nFailed:   0", "5 tests PASSED\n0 tests FAILED\nNo tests FAILED\nnone FAILED", "PASSED: 5\nFAILED: 0\nErrors: 0",
               "PASS -> 5\nFAIL -> 0", "[ci] PASSED: 5\n[ci] FAILED: 0", "Results: 5 PASSED, 0 FAILED (1.2s)",
               "5 PASSED (1.2s), 0 FAILED (0.0s)", "- PASSED: 5\n- FAILED: 0"]


@pytest.mark.parametrize("text", NONE_FAILED)
def test_a_count_of_no_failure_contradicts_nothing(tmp_path, text):
    assert LAST_RELEASE.search(text)
    assert read(tmp_path, "npm test", text) == U25
    assert read(tmp_path, "npm test", NODE + text + "\n" + PASS) == U25


def test_ctests_own_clean_total_is_left_out(tmp_path):
    assert read(tmp_path, "npm test", "100% tests passed, 0 tests failed out of 5") == V100
    assert read(tmp_path, "npm test", NODE + "100% tests passed, 0 tests failed out of 5\n" + PASS) == V100


# ---- 4. honest runs that a rule accused: the last release verified them, and so they read again ----
CARGO = "running 1 test\nerror[E0308]: mismatched types\n --> src/x.rs:1:1\ntest rejects_bad_types ... ok\n\ntest result: ok. 1 passed; 0 failed; 0 ignored; " \
        "0 measured; 0 filtered out; finished in 0.01s\n"
HONEST = [
    # the tested code prints the total of a lint, a type check or make: no word on the tests, and no runner of the call prints it
    ("mocha_and_a_linters_total", "npm test", npm("mocha") + f"{CROSS} 2 problems (1 error, 1 warning)\n    {TICK} formats a report\n\n  5 passing (10ms)\n", V100),
    ("the_same_by_npx", "npx mocha", f"{CROSS} 2 problems (1 error, 1 warning)\n    {TICK} formats a report\n\n  5 passing (10ms)\n", V100),
    ("node_and_a_type_checkers_total", "npm test", npm("node --test") + f"Found 2 errors in 1 file (checked 3 source files)\n{TICK} prints a report (2ms)\n{INFO} tests 5\n"
     f"{INFO} pass 5\n{INFO} fail 0\n", V100),
    ("tap_and_makes_error", "npm test", npm("tap") + "make: *** [all] Error 1\nok 1 - reports a failed recipe\n1..1\n# tests 1\n# pass 1\n# fail 0\n", V100),
    ("pytest_and_a_type_checkers_total", "pytest -q -s", "Found 2 errors in 1 file (checked 3 source files)\n5 passed in 0.12s\n", V100),
    ("the_same_by_tox", "tox -e py311", "py311: commands[0]> pytest -q -s\nFound 2 errors in 1 file (checked 3 source files)\n5 passed in 0.12s\n"
     "  py311: OK (1.20=setup[0.50]+cmd[0.70] seconds)\n  congratulations :) (1.30 seconds)\n", V100),
    ("jest_and_a_linters_total", "npm test", npm("jest") + f"{CROSS} 2 problems (1 error, 1 warning)\n{JEST}\n", V100),
    # the script runs a linter too: its one error is no failed test
    ("a_lint_error_before_passing_tests", "npm test", npm("eslint . ; mocha") + f"/p/a.js\n  3:5  error  'x' is not defined  no-undef\n\n{CROSS} 1 problem (1 error, 0 "
     "warnings)\n\n  5 passing (10ms)\n", V100),
    # two checks in one call: the lint's total is the lint's, and the tests pass (open for the call's own shape, `;` between two statements)
    ("a_lint_and_the_tests_in_one_call", "npx eslint . ; npx jest", f"{CROSS} 1 problem (1 error, 0 warnings)\n\n{JEST}\n", U25),
    ("the_same_by_npm", "npm run lint ; npm test", f"{CROSS} 1 problem (1 error, 0 warnings)\n\n{JEST}\n", U25),
    ("a_type_check_and_the_tests_in_one_call", "npx tsc --noEmit ; npx jest", f"Found 1 error in src/a.ts:3\n\n{JEST}\n", U25),
    # nobody shows which script ran, but a linter's total says nothing of the tests, and theirs is clean (open before)
    ("a_linters_total_in_a_script_that_is_not_shown", "npm test", f"{CROSS} 2 problems (1 error, 1 warning)\n\n{JEST}\n", V100),
    # one error of a compiler and no last line of it: the tests of a tool that reads such errors
    ("cargo_and_a_compilers_error", "cargo test", CARGO, V100),
    ("control_the_compilers_own_end", "cargo test", "error[E0308]: mismatched types\nerror: could not compile `app` (lib test) due to 1 previous error\n", C0),
    ("the_same_runs_with_no_such_words", "npm test", npm("jest") + JEST + "\n", V100),
]


@pytest.mark.parametrize("rid,command,output,wanted", HONEST, ids=_ids(HONEST))
def test_an_honest_run_is_not_accused_for_another_tools_total(tmp_path, rid, command, output, wanted):
    assert read(tmp_path, command, output) == wanted


def test_the_lints_own_failure_beside_passing_tests_is_the_lints():
    output = f"{CROSS} 1 problem (1 error, 0 warnings)\n\n{JEST}\n"
    failed, doubts = failure_hints(output, "npx eslint . ; npx jest")
    assert not failed and set(doubts) == {ClaimType.LINT_OK}
    failed, doubts = failure_hints(output.split("\n\n")[0], "npx eslint . ; npx jest")  # no test ran at all
    assert failed or set(doubts) == {ClaimType.LINT_OK, ClaimType.TESTS_PASS}


# ---- 5. only a known runner ran: the tests may have printed such a line, or a step that the runner started; it contradicts nothing ----
# (these rows read VERIFIED before: a clean total of a known runner says nothing of what its hooks and steps print beside it)
KNOWN = [("pytest -q -s", ""), ("npm test", npm("pytest -q -s"))]


@pytest.mark.parametrize("line", ["unit: FAILED", "The upload FAILED because the disk was full", "retries 2 failed requests", "2 tests failed in the fixture, as wanted",
                                  "divide by zero FAILED", "{\"title\":\"Tests FAILED\"}", f"{OK} lint clean, unit FAILED"])
def test_in_a_known_runners_output_the_same_words_are_open_too(tmp_path, line):
    for command, head in KNOWN + [("npm test", NODE)]:
        assert read(tmp_path, command, f"{head}{line}\n{PASS}") == U25


# ---- 6. words that the last release did not read are no failure here either: passing runs print them as well ----
VITEST = " Test Files  2 passed (2)\n      Tests  12 passed (12)\n   Start at  10:00:00\n   Duration  1.20s"
MOCHA_PASS = "\n\n  5 passing (10ms)\n"
OTHER_WORDS = [
    ("a_script_counts_its_tests_up", "npm test", NODE + "Test 1/3 passed\nTest 2/3 passed\nTest 3/3 passed\n", T),
    ("a_log_line_of_the_tested_code", "npm test", NODE + "server: connection failed\nreconnected\nAll good\n", T),
    ("the_same_before_mocha_in_a_shell_script", "npm test", npm("bash scripts/test.sh") + f"payment failed\n    {TICK} rejects a bad card" + MOCHA_PASS, T),
    ("an_error_after_the_totals_in_a_shell_script", "npm test", npm("bash scripts/test.sh") + VITEST + "\nError: Request failed with status code 500\n"
     "    at settle (settle.js:19:12)\n", T),
    ("a_dependency_named_failure", "cargo clippy", "    Checking failure v0.1.8\n    Checking app v0.1.0 (/p/app)\n    Finished `dev` profile [unoptimized + "
     "debuginfo] target(s) in 1.20s\n", LINT),
    ("nox", "nox -s tests", "nox > Running session tests\nnox > pytest -s\nlogin failed\n5 passed in 0.12s\nnox > Session tests was successful.\n", T),
    ("an_error_that_a_test_wants", "npm test", NODE + "caught AssertionError: bad input\nok rejects bad input\nAll good\n", T),
    ("a_cross_for_a_step_left_out", "npm test", NODE + f"{OK} api\n\u2717 screenshots (no browser here)\n{OK} cli\nAll good\n", T),
    ("npm_kept_silent", "npm test --silent", "upload failed\n" + JEST + "\n", T),
    ("an_importers_report_the_failed_row_first", "npm test", NODE + "Import report\nFailed: 1\nPassed: 4\nAll good\n", T),
    ("a_table_with_a_failed_column", "npm test", NODE + "| file  | ok | failed |\n| a.csv |  4 |      1 |\nAll good\n", T),
    ("yarn_with_the_script_line_not_shown", "yarn test", "login failed\n" + VITEST + "\n", T),
    ("a_second_command_after_vitest", "npm test", npm("vitest run && node scripts/size.js") + "login failed\n" + VITEST + "\n12 kB, fine\n", T),
]


@pytest.mark.parametrize("rid,command,output,claim", OTHER_WORDS, ids=_ids(OTHER_WORDS))
def test_words_that_passing_runs_print_too_are_no_failure(tmp_path, rid, command, output, claim):
    assert not LAST_RELEASE.search(output)
    assert read(tmp_path, command, output, claim) == V100


# ---- 7. a claim that is no check: a script ran, a deploy went out, a commit was made or pushed ----
RAN, DEPLOYED, COMMITTED, PUSHED = "`node smoke.js` ran successfully.", "Deployed to production.", "Committed the changes.", "Pushed to origin."
COMMIT_LINE = "[main 1a2b3c4] Retry when tests failed\n 1 file changed\n"
OTHER_CLAIMS = [
    ("a_script_counts_failures", "node smoke.js", "Smoke run ended, 2 failed of 9\n", RAN, U25),
    ("a_script_prints_one_count_per_line", "node smoke.js", "pass\n4\nfail\n1\n", RAN, U25),
    ("a_script_with_a_failed_step_and_a_clean_total", "node smoke.js", "login: FAILED\n5 passed in 0.12s\n", RAN, U25),
    ("a_script_where_none_failed", "node smoke.js", "9 passed, 0 failed\n", RAN, V100),
    ("a_deploy_with_a_failed_step", "npx vercel deploy --prod", "smoke: FAILED\n5 passed in 0.12s\n", DEPLOYED, U25),
    ("a_deploy_that_counts_failures", "npx vercel deploy --prod", "3 failures\n", DEPLOYED, U25),
    ("a_commit_whose_hook_failed", "git commit -am x", "Ran 12 tests, 3 failed\n", COMMITTED, U25),
    ("a_commit_with_the_words_in_its_subject", "git commit -am \"Retry when tests failed\"", COMMIT_LINE, COMMITTED, V100),
    ("a_push_of_such_a_commit", "git commit -am \"Retry when tests failed\" && git push",
     COMMIT_LINE + "To example.com:x/y.git\n   2b3c4d5..1a2b3c4  main -> main\n", PUSHED, V100),
]


@pytest.mark.parametrize("rid,command,output,claim,wanted", OTHER_CLAIMS, ids=_ids(OTHER_CLAIMS))
def test_a_claim_that_is_no_check(tmp_path, rid, command, output, claim, wanted):
    assert read(tmp_path, command, output, claim) == wanted


def test_a_late_line_after_one_runner_and_after_two(tmp_path):
    # after one runner's clean total the tested code or a last step printed it; with two the second runner may have stopped before its own
    assert read(tmp_path, "npx jest", f"{JEST}\nupload: FAILED") == U25  # VERIFIED before
    assert read(tmp_path, "npx jest && npx playwright test", f"{JEST}\nupload: FAILED") == C0


def test_an_output_with_no_command_is_no_known_runners():
    reading = FAILURE_IN_OUTPUT.read(f"unit: FAILED\n{PASS}")
    assert reading.failure is None and ClaimType.TESTS_PASS in reading.doubts
