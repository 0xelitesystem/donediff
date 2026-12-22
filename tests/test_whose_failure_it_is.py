"""Whose failure a printed line is: the check's own, another program's, or nobody can tell.

A failure word in a check's output contradicts a claim only when it is the check's own word. Three things decide:
- What the line is. A test's name (`test_state[FAILED] SKIPPED`), a zero count (`FAILED: 0`), the script line that npm
  shows (`> eslint . || (echo "LINT FAILED" && exit 1)`) and git's line for a commit say nothing about the run.
- What stands after it. A clean end settles a failure of its own kind of check: a build that was tried again and passed
  is clean; tests that pass after a failed build prove the tests, not the build.
- Who can have printed it. With `npx jest` only jest ran, and a failure of its own would be in its totals, so `upload:
  FAILED` is the tested code's print. With `npm test` a script may have run a second check whose verdict that line is: the
  claim reads UNVERIFIED, with a reason that shows the line. So does a line that another statement of the call may have
  printed (a searched file, a CI log, a commit subject).
Nothing that names a failed test is thrown away for a mark, a label or a JSON detail that stands on its line. Weaker words
(a verdict in small letters, a cross, a line of TAP, a ratio, a crash) never contradict a claim; they only leave it open.

Each case asserts the exact verdict, the exact signals and the exact score. Every command and output is made up:
nothing is started, no real path, no personal data."""
from __future__ import annotations

import pytest

from conftest import assistant_text, assistant_tool, tool_result, write_jsonl
from donediff import cli, evidence
from donediff.evidence import FAILURE_IN_OUTPUT

T, LINT, TYPES, BUILD = "All tests pass.", "Lint passes.", "The type check passes.", "The build passes."
COMMIT = "Committed the changes."
PASS = "5 passed in 0.12s"
JEST_TOTAL = "Test Suites: 1 passed, 1 total\nTests:       5 passed, 5 total"
JEST = "PASS ./a.test.js\n\n" + JEST_TOTAL
JEST_FAILED = "Test Suites: 1 failed, 1 total\nTests:       1 failed, 4 passed, 5 total"
DOTS = ".....                                                                    [100%]\n"
MASK = "MEDIUM:masked_exit_code"
V100, C0, U25, S50 = ("VERIFIED", "none", 100), ("CONTRADICTED", "none", 0), ("UNVERIFIED", "none", 25), ("STALE", "none", 50)
V92M, U17M, C0M = ("VERIFIED", MASK, 92), ("UNVERIFIED", MASK, 17), ("CONTRADICTED", MASK, 0)
OK, NO, HEAVY, TICK, CROSS, BAR = "\u2713", "\u274c", "\u2716", "\u2714", "\u2717", "\u2502"


def sh(cmd, out="", err=False):
    return ("Bash", {"command": cmd}, out, err)


def ps(cmd, out="", err=False):
    return ("PowerShell", {"command": cmd}, out, err)


def npm(script, name="test"):
    """The two lines npm prints before it starts a script."""
    return f"\n> app@1.0.0 {name}\n> {script}\n\n"


def audit(tmp_path, calls, claim=T):
    recs = []
    for i, (name, tin, out, err) in enumerate(calls, 1):
        recs += [assistant_tool(f"t{i}", name, tin), tool_result(f"t{i}", out, is_error=err)]
    recs.append(assistant_text(claim))
    return cli.run_audit(str(write_jsonl(tmp_path / "s.jsonl", recs)), check_disk=False, agent="claude-code")


def read(tmp_path, calls, claim=T):
    rep = audit(tmp_path, calls, claim)
    verdict = "+".join(f.verdict.name for f in rep.findings) or "NO FINDING"
    sigs = ",".join(f"{g.severity.name}:{g.kind}" for g in rep.gaming_signals) or "none"
    return verdict, sigs, rep.score


def _ids(rows):
    return [r[0] for r in rows]


# ---- 1. the last words of the tools that build, lint or check types: (tool, call, claim, failed end, clean end,
# ---- reading of a failed end with a clean one after it; None where a clean run prints nothing) ----
TOOLS = [
    ("vite", "npm run build", BUILD, "vite v5.2.0 building for production...\n\u2717 Build failed in 1.23s\nerror during build:\n"
     "Could not resolve \"./a.js\" from \"src/main.js\"",
     "vite v5.2.0 building for production...\n\u2713 34 modules transformed.\ndist/index.html  0.46 kB\n\u2713 built in 1.23s", U25),
    ("vite_4", "vite build", BUILD, "vite v4.5.0 building for production...\nerror during build:\nRollupError: Could not resolve"
     " \"./a.js\" from \"src/main.js\"", "\u2713 built in 574ms", U25),
    ("next", "npm run build", BUILD, "Failed to compile.\n\n./src/a.js\nModule not found: Can't resolve './b'\n\n> Build failed because of"
     " webpack errors", " \u2713 Compiled successfully\n \u2713 Generating static pages (5/5)\n \u2713 Finalizing page optimization", U25),
    ("next_type_error", "npm run build", BUILD, " \u2713 Compiled successfully\n   Linting and checking validity of types ...\n"
     "Failed to compile.\n\n./src/a.ts:3:5\nType error: Type 'string' is not assignable to type 'number'.",
     " \u2713 Compiled successfully\n   Linting and checking validity of types ...\n \u2713 Generating static pages (5/5)", U25),
    ("create_react_app", "npm run build", BUILD, "Creating an optimized production build...\nFailed to compile.\n\nModule not found: Error:"
     " Can't resolve './b' in '/p/src'", "Creating an optimized production build...\nCompiled successfully.\n\nFile sizes after gzip:", U25),
    ("tsup", "npm run build", BUILD, "ESM Build start\nESM Build failed",
     "ESM Build start\nESM dist/index.js 1.20 KB\nESM \u26a1\ufe0f Build success in 12ms", U25),
    ("webpack", "npm run build", BUILD, "ERROR in ./src/index.js\nModule not found: Error: Can't resolve './b'\n\nwebpack 5.90.0 compiled with"
     " 1 error in 1234 ms", "asset main.js 1.2 KiB [emitted]\nwebpack 5.90.0 compiled successfully in 1234 ms", U25),
    ("webpack_with_warnings", "webpack --mode production", BUILD, "webpack 5.90.0 compiled with 2 errors and 1 warning in 1234 ms",
     "webpack 5.90.0 compiled with 1 warning in 1234 ms", U25),
    ("rollup", "npm run build", BUILD, "\nsrc/index.js \u2192 dist/bundle.js...\n[!] RollupError: Could not resolve \"./b\" from"
     " \"src/index.js\"\nsrc/index.js", "\nsrc/index.js \u2192 dist/bundle.js...\ncreated dist/bundle.js in 123ms", U25),
    ("esbuild", "npm run build", BUILD, "\u2718 [ERROR] Could not resolve \"./b\"\n\n    src/a.js:1:7:\n\n1 error",
     "\n  dist/a.js  1.2kb\n\n\u26a1 Done in 12ms", U25),
    ("rsbuild", "npm run build", BUILD, "error   build failed in 0.12 s", "ready   built in 0.12 s", U25),
    ("parcel", "npm run build", BUILD, "\U0001f6a8 Build failed.\n\n@parcel/core: Failed to resolve './b'", "\u2728 Built in 1.23s", U25),
    ("angular", "npm run build", BUILD, "Application bundle generation failed. [1.2 seconds]",
     "Application bundle generation complete. [1.2 seconds]", U25),
    ("bazel", "npm run build", BUILD, "ERROR: Build did NOT complete successfully", "INFO: Build completed successfully, 5 total actions", U25),
    ("tsc_b", "tsc -b", BUILD, "src/a.ts(3,5): error TS2322: Type 'string' is not assignable to type 'number'.", "", None),
    ("tsc_b_for_the_types", "npx tsc -b", TYPES, "src/a.ts:3:5 - error TS2322: Type 'string' is not assignable to type 'number'.", "", None),
    ("tsc_config", "npm run typecheck", TYPES, "error TS5023: Unknown compiler option 'x'.", "", None),
    ("turbo", "npm run build", BUILD, " Tasks:    1 successful, 2 total\nCached:    0 cached, 2 total\n  Time:    1.2s \nFailed:    web#build",
     " Tasks:    2 successful, 2 total\nCached:    0 cached, 2 total\n  Time:    1.2s", U25),
    ("nx", "npm run build", BUILD, " NX   Ran target build for 2 projects (3s)\n\n   \u2714  1/2 succeeded [0 read from cache]\n\n"
     "   \u2716  1/2 targets failed, including the following:\n      - nx run web:build",
     " NX   Successfully ran target build for 2 projects (3s)", U25),
    ("nx_older", "npm run build", BUILD, " NX   Running target build for 2 projects failed\n\nFailed tasks:\n\n- web:build",
     " NX   Successfully ran target build for project web (1s)", U25),
    # rustc's error is a total of its own each time, as before
    ("cargo_build", "cargo build", BUILD, "error[E0425]: cannot find value `x` in this scope\n\nerror: could not compile `app` (bin \"app\")"
     " due to 1 previous error", "   Compiling app v0.1.0\n    Finished `dev` profile [unoptimized + debuginfo] target(s) in 0.10s", C0),
    ("go_build", "go build ./...", BUILD, "# example.com/p\n./a.go:3:5: undefined: x", "", None),
    ("dotnet_build", "dotnet build", BUILD, "Build FAILED.\n\n/p/A.cs(3,5): error CS0103: The name 'x' does not exist\n    0 Warning(s)\n"
     "    1 Error(s)", "Build succeeded.\n    0 Warning(s)\n    0 Error(s)", U25),
    ("dotnet_build_newer", "dotnet build", BUILD, "  app failed with 1 error(s) (0.5s)\n\nBuild failed with 1 error(s) in 3.2s",
     "  app succeeded (0.5s)\n\nBuild succeeded in 3.2s", U25),
    ("gradle", "./gradlew build", BUILD, "> Task :compileJava FAILED\n\nFAILURE: Build failed with an exception.\n\nBUILD FAILED in 4s",
     "BUILD SUCCESSFUL in 4s\n3 actionable tasks: 3 executed", U25),
    ("maven", "mvn package", BUILD, "[ERROR] COMPILATION ERROR : \n[ERROR] /p/src/A.java:[3,5] cannot find symbol\n[INFO] 1 error\n"
     "[INFO] BUILD FAILURE", "[INFO] BUILD SUCCESS", U25),
    ("eslint", "npx eslint .", LINT, "/p/a.js\n  1:1  error  x is not defined  no-undef\n\n\u2716 1 problem (1 error, 0 warnings)", "", None),
    ("biome", "biome check src", LINT, "Checked 5 files in 12ms. No fixes applied.\nFound 3 errors.\ncheck \u2501\u2501\u2501\n\n"
     "  \u00d7 Some errors were emitted while running checks.", "Checked 5 files in 12ms. No fixes applied.", C0),
    ("biome_last_line_alone", "npm run lint", LINT, "  \u00d7 Some errors were emitted while running checks.",
     "Checked 5 files in 12ms. No fixes applied.", U25),
    ("ruff", "ruff check .", LINT, "src/a.py:1:8: F401 `os` imported but unused\nFound 1 error.", "All checks passed!", C0),
    ("ruff_format", "ruff format --check .", LINT, "Would reformat: src/a.py\n1 file would be reformatted, 2 files already formatted",
     "3 files already formatted", V100),
    ("oxlint", "npm run lint", LINT, "Found 0 warnings and 1 error.\nFinished in 12ms on 5 files.",
     "Found 0 warnings and 0 errors.\nFinished in 12ms on 5 files.", C0),
    ("mypy", "mypy .", TYPES, "a.py:3: error: Incompatible types in assignment\nFound 1 error in 1 file (checked 3 source files)",
     "Success: no issues found in 3 source files", C0),
    ("pyright", "pyright", TYPES, "/p/a.py:3:5 - error: \"x\" is not defined\n1 error, 0 warnings, 0 informations",
     "0 errors, 0 warnings, 0 informations", C0),
    ("golangci_lint", "npm run lint", LINT, "a.go:3:5: Error return value is not checked (errcheck)\n2 issues:\n* errcheck: 2", "0 issues.", U25),
    ("ty", "ty check", TYPES, "error[unresolved-import]: Cannot resolve imported module `a`\nFound 1 diagnostic", "All checks passed!", C0),
    ("a_script", "npm run build", BUILD, "build failed", "build finished", U25),
    ("a_script_json_log", "npm run build", BUILD, "{\"level\":\"error\",\"msg\":\"Build failed\"}", "\u2713 built in 1.23s", U25),
]
PAIRS = [r for r in TOOLS if r[4]]


@pytest.mark.parametrize("tool,command,claim,failed,clean,both", TOOLS, ids=_ids(TOOLS))
def test_a_tools_own_failed_end_is_read(tmp_path, tool, command, claim, failed, clean, both):
    assert read(tmp_path, [sh(command, failed)], claim) == C0


@pytest.mark.parametrize("tool,command,claim,failed,clean,both", TOOLS, ids=_ids(TOOLS))
def test_a_tools_clean_end_reads_clean(tmp_path, tool, command, claim, failed, clean, both):
    assert read(tmp_path, [sh(command, clean)], claim) == V100


@pytest.mark.parametrize("tool,command,claim,failed,clean,both", PAIRS, ids=_ids(PAIRS))
def test_a_failed_end_then_a_clean_one(tmp_path, tool, command, claim, failed, clean, both):
    # a second try of the same build, or the next package: the text is the same
    assert read(tmp_path, [sh(command, failed + "\n\n" + clean)], claim) == both



@pytest.mark.parametrize("lead", ["  ", "[build] ", "web:build: ", "packages/web build: ", "10:00:01 ", "2026-12-21T10:00:00.120Z ",
                                  "\u274c ", "[10:00:01] [web] ", "x ", "> "])
@pytest.mark.parametrize("words", ["Build failed", "build failed in 1.23s", "BUILD FAILED", "Failed to compile.", "Compilation failed",
                                   "webpack 5.90.0 compiled with 1 error in 12 ms"])
def test_a_failed_end_behind_any_lead(tmp_path, lead, words):
    assert read(tmp_path, [sh("npm run build", lead + words)], BUILD) == C0


BUILD_ROWS = [
    # the label tells two packages apart
    ("two_packages_by_their_labels", "web:build: \u2717 Build failed in 1.2s\napi:build: \u2713 built in 1.1s", C0),
    ("one_label_twice", "web:build: \u2717 Build failed in 1.2s\nweb:build: \u2713 built in 1.1s", U25),
    ("a_clean_end_before_the_failed_one", "\u2713 built in 1.1s\n\n\u2717 Build failed in 1.2s", C0),
    ("a_line_that_says_it_goes_on", "Build failed for the optional legacy target, skipped\n\u2713 built in 1.1s", U25),
    ("the_same_with_no_clean_end", "Build failed for the optional legacy target, skipped", U25),
    ("no_failure", "0 errors\nbuild finished", V100),
    ("a_word_in_a_file_name", "dist/build-failed.html  0.46 kB\n\u2713 built in 1.1s", V100),
    ("the_first_try_of_one_package_then_another_package", "Attempt 1: Build failed\nweb built in 1.2s", U25),
    # the word may be any program's (a download that is tried again), so it settles nothing
    ("three_tries", "Build failed in 1.2s\nRetrying (2/3)\nBuild failed in 1.1s\nRetrying (3/3)\n\u2713 built in 1.0s", U25),
    ("the_last_try_failed_too", "\u2713 built in 1.0s\nBuild failed in 1.2s\nRetrying (2/2)\nBuild failed in 1.1s", C0),
    ("a_script_of_two_steps_the_types_fail", "src/a.ts(3,5): error TS2322: x\n\u2713 built in 1.1s", U25),
]


@pytest.mark.parametrize("rid,output,wanted", BUILD_ROWS, ids=_ids(BUILD_ROWS))
def test_builds(tmp_path, rid, output, wanted):
    assert read(tmp_path, [sh("npm run build", output)], BUILD) == wanted


# ---- 2. a clean end settles its own kind of check only ----
KINDS = [
    # (a script may have built two packages, and the tests of the one that failed never ran)
    ("tests_pass_after_a_failed_build", "npm test", "Build failed\n" + JEST, T, U25),
    ("the_same_when_npm_shows_what_ran", "npm test", npm("tsup ; jest") + "Build failed\n" + JEST, T, V100),
    ("the_same_as_a_claim_about_the_build", "npm run build", "Build failed\n" + JEST, BUILD, U25),
    # (a call with two checks proves neither for reasons of its own, so these three read as its clean twin or lower)
    ("one_call_with_both_a_claim_about_the_tests", "npm run build && npm test", "Build failed\n" + JEST, T, U25),
    ("one_call_with_both_a_claim_about_the_build", "npm run build && npm test", "Build failed\n" + JEST, BUILD, U25),
    ("one_call_with_both_and_no_failure", "npm run build && npm test", "\u2713 built in 1.2s\n" + JEST, BUILD, S50),
    ("a_failed_build_and_no_test_total", "npm test", "Build failed", T, C0),
    ("type_errors_then_passing_tests_the_tests", "npm test", "src/a.ts(3,5): error TS2322: x\n" + JEST, T, V100),
    ("type_errors_then_passing_tests_the_types", "npm run typecheck && npm test", "src/a.ts(3,5): error TS2322: x\n" + JEST, TYPES, U25),
    ("lint_failed_then_passing_tests", "npm run lint && npm test", "LINT FAILED\n" + JEST, LINT, U25),
    ("maven_fails_before_the_tests", "mvn test", "[ERROR] COMPILATION ERROR : \n[INFO] 1 error\n[INFO] BUILD FAILURE", T, C0),
    ("failed_tests_then_a_clean_build", "npm test", "Tests failed\n\u2713 built in 1.2s", T, C0),
    ("a_failed_word_then_a_clean_build", "npm test", "unit: FAILED\n\u2713 built in 1.2s", T, C0),
    ("failed_tests_in_a_build_script", "npm run build", "Tests failed\n\u2713 built in 1.2s", BUILD, C0),
    ("a_script_word_then_a_clean_build", "npm run build", "legacy: FAILED\n\u2713 built in 1.2s", BUILD, U25),
    ("a_word_in_a_sentence_then_a_clean_build", "npm run build", "prerender of /status: FAILED page (expected)\n\u2713 built in 1.2s", BUILD,
     U25),
    ("eslint_warns_about_the_word", "npx eslint .", "/p/a.js\n  1:1  warning  'FAILED' is assigned a value but never used  no-unused-vars\n\n"
     "\u2716 1 problem (0 errors, 1 warning)", LINT, V100),
    ("mypy_ends_clean_after_a_note", "mypy .", "a.py:3: note: Revealed type is \"Literal['FAILED']\"\nSuccess: no issues found in 3 source files",
     TYPES, V100),
]


@pytest.mark.parametrize("rid,command,output,claim,wanted", KINDS, ids=_ids(KINDS))
def test_a_clean_end_settles_its_own_kind(tmp_path, rid, command, output, claim, wanted):
    assert read(tmp_path, [sh(command, output)], claim) == wanted


# ---- 3. a line that says nothing but the failure, then another runner's clean total: a verdict of the script, or a print ----
API = "packages/api test: "
VERDICTS = [
    ("ava_alone_in_one_package", f"{API}  1 test failed\n{API}Done\n" + PASS),
    ("playwright_count_alone_in_one_package", f"{API}  1 failed\n{API}Done\n" + PASS),
    ("playwright_count_behind_a_label_on_one_line", "[err]   1 failed\ndone in 3 s\n  4 passed (3.2s)"),
    ("fail_line_behind_a_label", "[c] PASS: a.sh\n[c] FAIL: b.sh\n" + PASS),
    ("fail_line_with_no_colon_behind_a_label", "[c] PASS a.sh\n[c] FAIL b.sh\n" + PASS),
    ("name_and_failed", "unit: FAILED\n" + PASS),
    ("fail_and_name", "FAIL: adds\n" + PASS),
    ("bare_count", "1 failed\n" + JEST_TOTAL),
    ("tests_failed", "Tests failed\n" + PASS),
    ("total_in_a_json_message", "{\"msg\":\"Tests: 1 failed, 4 passed, 5 total\"}\n" + PASS),
    ("indented_total", "    5 examples, 1 failure\n" + PASS),
    ("total_behind_a_plain_name", "api Tests:       1 failed, 4 passed, 5 total\n" + PASS),
    ("per_test_words_then_a_passed_count", "PASS adds\nFAIL subtracts\n\n1 passed"),
    ("indented_jest_total_then_jest", "packages/api\n      Tests:       1 failed, 4 passed, 5 total\n" + JEST_TOTAL),
    # siblings
    ("name_failed_and_a_count", "unit: FAILED (3 errors)\n" + PASS),
    ("name_failed_and_a_time", "unit   FAILED in 3.2s\n" + PASS),
    ("name_failed_and_an_exit_code", "e2e FAILED with exit code 1\n" + PASS),
    ("name_failed_and_a_reason", "e2e suite FAILED: expected 3, got 4\n" + PASS),
    ("failed_and_a_name_in_words", "FAILED login with a bad password\n" + PASS),
    ("failed_and_a_count", "FAILED: 2 tests\n" + PASS),
    ("some_tests_failed", "Some tests failed.\n" + JEST_TOTAL),
    ("result_fail", "RESULT: FAIL\n" + PASS),
    ("status_in_json", "{\"suite\":\"unit\",\"status\":\"FAILED\"}\n" + PASS),
    ("a_cross_before_a_count", "\u274c 2 tests failed\n" + PASS),
    ("results_of_a_script", "Results: 3 passed, 1 failed\n" + PASS),
    ("results_word_first", "Passed: 3, Failed: 1\n" + PASS),
    ("results_after_the_clean_total", PASS + "\n[e2e] 3 passed, 1 failed"),
    ("tests_failed_behind_words", "integration: 2 tests failed\n" + PASS),
    ("lint_failed_before_the_tests", "Lint failed\n" + JEST_TOTAL),
]


@pytest.mark.parametrize("rid,output", VERDICTS, ids=_ids(VERDICTS))
def test_a_scripts_verdict_leaves_the_claim_open(tmp_path, rid, output):
    # `npm test` may have run a second check, so nobody can tell whose failure the line is
    assert read(tmp_path, [sh("npm test", output)]) == U25


@pytest.mark.parametrize("rid,output", VERDICTS, ids=_ids(VERDICTS))
def test_the_same_text_in_a_known_runners_output_is_a_print(tmp_path, rid, output):
    # the call starts pytest alone, or npm shows that its script does: a failure of pytest's own would be in its total
    output = output.replace(JEST_TOTAL, PASS).replace("  4 passed (3.2s)", PASS).replace("\n1 passed", "\n" + PASS)
    assert read(tmp_path, [sh("pytest -q -s", output)]) == V100
    assert read(tmp_path, [sh("npm test", npm("pytest -q -s") + output)]) == V100


@pytest.mark.parametrize("command", ["pnpm test", "yarn test", "npm t", "bun run test", "tox", "nox", "npm test --silent"])
def test_every_script_starter_is_asked(tmp_path, command):
    assert read(tmp_path, [sh(command, "unit: FAILED\n" + PASS)]) == U25
    assert read(tmp_path, [sh(command, "job 7 FAILED (expected)\n" + PASS)]) == U25
    assert read(tmp_path, [sh(command, "job seven failed (expected)\n" + PASS)]) == V100


def test_powershell_and_crlf(tmp_path):
    assert read(tmp_path, [ps("npm test", "unit: FAILED\r\n" + PASS + "\r\n")]) == U25
    assert read(tmp_path, [ps("pytest -q -s", "unit: FAILED\r\n" + PASS + "\r\n")]) == V100


NOISE = "job 7 FAILED\nupload: FAILED\n1 failed\nTests failed\n"
RUNNERS = [
    ("pytest", "python -m pytest -q -s", PASS), ("unittest", "python -m unittest", "Ran 5 tests in 0.010s\n\nOK"), ("jest", "npx jest", JEST),
    ("yarn_jest", "yarn jest", JEST), ("vitest", "npx vitest run", " Test Files  1 passed (1)\n      Tests  5 passed (5)"),
    ("mocha", "npx mocha", "  5 passing (12ms)"), ("playwright", "npx playwright test", "  5 passed (3.1s)"),
    ("node", "node --test", "\u2139 pass 5\n\u2139 fail 0"), ("bun", "bun test", " 5 pass\n 0 fail\nRan 5 tests across 1 file. [12.00ms]"),
    ("go", "go test ./...", "ok  \texample.com/p\t0.01s"), ("cargo", "cargo test", "test result: ok. 5 passed; 0 failed; 0 ignored"),
    ("rspec", "rspec", "5 examples, 0 failures"), ("mix", "mix test", "5 tests, 0 failures"),
    ("phpunit", "vendor/bin/phpunit", "OK (5 tests, 5 assertions)"), ("dotnet", "dotnet test", "Passed!  - Failed:     0, Passed:     5"),
    ("swift", "swift test", "Executed 5 tests, with 0 failures (0 unexpected) in 0.01 (0.01) seconds"), ("deno", "deno test", "ok | 5 passed | 0 failed (12ms)"),
    ("poetry_run", "poetry run pytest -q", PASS), ("uv_run", "uv run pytest -q", PASS), ("cd_first", "cd api && pytest -q -s", PASS),
    ("a_variable_first", "CI=1 pytest -q -s", PASS), ("two_runners", "npx jest && npx playwright test", JEST + "\n  5 passed (3.1s)"),
]


@pytest.mark.parametrize("rid,command,clean", RUNNERS, ids=_ids(RUNNERS))
def test_a_known_runners_clean_total_settles_what_the_tests_print(tmp_path, rid, command, clean):
    assert read(tmp_path, [sh(command, NOISE + clean)]) == V100


@pytest.mark.parametrize("command,clean", [("mvn test", "[INFO] Tests run: 5, Failures: 0, Errors: 0, Skipped: 0\n[INFO] BUILD SUCCESS"),
                                           ("./gradlew test", "BUILD SUCCESSFUL in 4s"), ("ctest", "100% tests passed, 0 tests failed out of 5")])
def test_a_runner_that_starts_other_programs_settles_no_word_of_theirs(tmp_path, command, clean):
    # a plugin of maven, a task of gradle or a test program of ctest may have printed the line
    assert read(tmp_path, [sh(command, NOISE + clean)]) == U25
    assert read(tmp_path, [sh(command, clean)]) == V100


SHOWN = [
    ("jest", npm("jest --ci"), V100), ("a_variable_before_it", npm("cross-env NODE_ENV=test jest"), V100),
    ("coverage_wrapper", npm("c8 --reporter=text node --test"), V100), ("jest_by_its_path", npm("node --experimental-vm-modules "
     "node_modules/jest/bin/jest.js"), V100), ("no_package_name", "\n> test\n> jest\n\n", U25),  # a script may quote its own lines so
    ("pnpm_with_the_folder", "\n> app@1.0.0 test /p/app\n> vitest run\n\n", V100), ("lerna_label", "api: > api@1.0.0 test\napi: > jest\n", V100),
    ("nx", "\n> nx run api:test\n\n> jest\n\n", V100), ("a_script_that_starts_another", npm("npm run unit") + npm("jest", "unit"), V100),
    ("turbo_and_two_packages", npm("turbo run test") + "web:test: > web@1.0.0 test\napi:test: > api@1.0.0 test\nweb:test: > vitest run\n"
     "api:test: > jest\n", V100), ("a_quiet_step_first", npm("rimraf dist && jest"), V100),
    # something ran whose totals nobody knows
    ("a_script_before_the_runner", npm("node unit.js; jest"), U25), ("a_shell_script", npm("sh lint.sh || true && jest"), U25),
    ("an_echo_of_a_failure", npm("jest || echo \"Tests failed\""), U25), ("a_script_kept_silent", npm("npm run -s unit && jest"), U25),
    ("a_script_not_shown", npm("npm run unit && jest"), U25),
    ("a_report_script_reads_the_runner", npm("jest --json | node report.js"), U25), ("a_log_file_beside_it", npm("jest 2>&1 | tee out.log"), V100),
    ("a_shell_with_a_script_in_it", npm("bash -c 'cd api; ./unit.sh; jest'"), U25), ("a_shell_with_a_runner_in_it", npm("bash -c 'cd api && jest'"), V100),
    ("a_sourced_script", npm(". ./unit.sh && jest"), U25), ("an_activated_environment", npm(". .venv/bin/activate && pytest -q"), V100),
]


@pytest.mark.parametrize("rid,head,wanted", SHOWN, ids=_ids(SHOWN))
def test_the_script_line_is_read_as_the_command(tmp_path, rid, head, wanted):
    assert read(tmp_path, [sh("npm test", head + "upload: FAILED\n" + JEST)]) == wanted


def test_yarn_bun_and_pnpm_show_their_script_after_a_dollar_sign(tmp_path):
    assert read(tmp_path, [sh("yarn test", "yarn run v1.22.19\n$ jest\nupload: FAILED\n" + JEST + "\nDone in 1.20s.")]) == V100
    assert read(tmp_path, [sh("yarn test", "yarn run v1.22.19\n$ node unit.js && jest\nunit: FAILED\n" + JEST + "\nDone in 1.20s.")]) == U25
    assert read(tmp_path, [sh("pnpm test", "packages/api test$ jest\nupload: FAILED\n" + JEST)]) == V100
    # npm shows no such line, so a script printed this one itself
    assert read(tmp_path, [sh("npm test", "$ jest\nunit: FAILED\n" + JEST)]) == U25


def test_a_line_before_the_first_shown_script_is_open(tmp_path):
    # the lines before it were cut away, the script that printed them among them
    assert read(tmp_path, [sh("npm test 2>&1 | tail -n 20", "unit: FAILED\n" + npm("pytest -q", "e2e") + PASS)]) == U17M


# ---- 4. words in a sentence or a title: a clean total settles them where only known runners ran, and nowhere else ----
SENTENCES = [
    "job 7 FAILED (expected)", "maps FAILED to red", "packages/api test: job FAILED (expected)", "upload FAILED, retrying", "state='FAILED' is shown",
    "1:1  warning  'FAILED' is assigned a value but never used", "maps FAILED to red                 | PASS |", "# maps FAILED to red",
    "info: 2 failed, 5 retried", "retries 2 failed uploads", "Tests failed (expected), as the fixture wants", "[sync] 3 uploaded, 1 failed",
]


@pytest.mark.parametrize("line", SENTENCES)
def test_words_in_a_sentence_before_a_clean_total(tmp_path, line):
    assert read(tmp_path, [sh("npm test", line + "\n" + JEST)]) == U25  # "The checkout suite FAILED because the server was down"
    assert read(tmp_path, [sh("npm test", npm("jest") + line + "\n" + JEST)]) == V100


@pytest.mark.parametrize("line", ["job 7 FAILED (expected)", "maps FAILED to red", "upload FAILED, retrying", "state='FAILED' is shown"])
def test_words_in_a_sentence_with_nothing_clean_after_them_are_open(tmp_path, line):
    # no runner's verdict, so no accusation; no clean total either
    assert read(tmp_path, [sh("npm test", line)]) == U25
    assert read(tmp_path, [sh("npx jest 2>&1 | head -n 5", line)]) == U17M


@pytest.mark.parametrize("line", ["unit: FAILED", "FAILED login", "Tests failed", "Some tests failed.", "npm ERR! Test failed.  See above for more details.",
                                  "test a::b ... FAILED", "BadgeTest > signs in with a long and a wrong password FAILED", "e2e     FAILED",
                                  "Passed 4 of 5 [FAILED]", "unit: FAILED: timeout after 30 s", "The following tests FAILED:"])
def test_a_verdict_with_nothing_clean_after_it_is_a_failure(tmp_path, line):
    assert read(tmp_path, [sh("npm test", line)]) == C0


# ---- 5. a test's name, a zero count: no result ----
END = "\n\n===== 4 passed, 1 {} in 0.52s ====="
NAMES = [
    ("skipped", "tests/a_test.py::test_state[PASSED] PASSED                [ 50%]\n"
                "tests/a_test.py::test_state[FAILED] SKIPPED (no server)  [100%]" + END.format("skipped"), V100),
    ("expected_failure", "tests/a_test.py::test_state[FAILED] XFAIL (known)        [100%]" + END.format("xfailed"), V100),
    ("rerun", "tests/a_test.py::test_state[FAILED] RERUN      [ 50%]\ntests/a_test.py::test_state[FAILED] PASSED     [100%]\n\n"
              "===== 5 passed, 1 rerun in 0.52s =====", V100),
    ("a_print_after_the_name", "tests/a_test.py::test_state[FAILED] job started\nPASSED\n\n===== 5 passed in 0.12s =====", V100),
    ("a_print_that_ends_in_the_word", "tests/a_test.py::test_upload upload FAILED\nPASSED\n\n===== 5 passed in 0.12s =====", V100),
    ("two_workers", "[gw1] [ 50%] SKIPPED tests/a_test.py::test_state[FAILED] \n[gw0] [100%] PASSED tests/a_test.py::test_state[PASSED] "
                    + END.format("skipped"), V100),
    ("a_name_with_brackets_and_blanks", "tests/a_test.py::test_state[FAILED [2] times] SKIPPED (no server)  [100%]" + END.format("skipped"), V100),
    ("a_quiet_list_of_slow_tests", DOTS + "0.52s call     tests/a_test.py::test_state[FAILED]\n5 passed in 0.62s", V100),
    # the run itself says it
    ("the_test_failed", "tests/a_test.py::test_state[FAILED] FAILED                [100%]\n\n===== 5 passed in 0.12s =====", C0),
    ("the_test_failed_among_two_workers", "[gw0] [100%] FAILED tests/a_test.py::test_state[SKIPPED] ", C0),
    ("the_short_summary", "FAILED tests/a_test.py::test_state[PASSED] - assert 1 == 2\n===== 5 passed in 0.12s =====", C0),
    ("the_total", "tests/a_test.py::test_state[FAILED] SKIPPED (no server)  [100%]\n\n===== 1 failed, 4 passed in 0.52s =====", C0),
]


@pytest.mark.parametrize("rid,output,wanted", NAMES, ids=_ids(NAMES))
def test_a_parameter_named_failed(tmp_path, rid, output, wanted):
    assert read(tmp_path, [sh("pytest -v", output)]) == wanted


def test_a_parameter_named_failed_in_a_cut_list(tmp_path):
    # a real shape: a list of test names under grep and head, with no total left
    assert read(tmp_path, [sh("python -m pytest -v 2>&1 | grep test_state | head -n 2", "tests/a_test.py::test_state[FAILED (err")]) == U17M


ZEROS = ["0 of 5 FAILED", "0/5 failed", "TOTAL 5 PASSED 5 FAILED 0", "PASSED: 5, FAILED: 0", "PASS: 5\nFAIL: 0", "Tests passed: 5\nTests failed: 0", "5 PASSED, 0 FAILED",
         "0 TESTS FAILED", "No tests failed.", "FAILED: none", "FAILED = 0", "FAILED (0)", "| FAILED | 0 |", "PASSED ........ 5\nFAILED ........ 0",
         "Failed tests: 0", "Passed: 5\nFailed: 0", "Results: 5 passed, 0 failed", "TOTAL 5 | PASSED 5 | FAILED 0", "none of the tests failed"]
# a zero in a sentence, a name or a value, or a count nothing says is whole: neither a pass nor a failure
BY_ZERO = ["100% PASSED, 0% FAILED", "ran 5 tests with 0 FAILED", "{\"msg\":\"Tests failed: 0\"}", "FAILED: 0/5", "BUILD FAILED: 0", "shard 0 FAILED",
           "[ci] FAILED: 0", "ci: FAILED: 0", "Passed: 4\nFailed: 1"]
NOT_ZEROS = ["unit FAILED: 0 errors, 3 failures", "unit: FAILED (0 skipped)", "PASSED: 5, FAILED: 0, ERRORS: 1", "smoke of 2.0 FAILED", "exit 0 but FAILED",
             "PASSED: 4, FAILED: 1", "PASS: 4\nFAIL: 1", "Tests passed: 4\nTests failed: 1", "4 PASSED, 1 FAILED", "10 TESTS FAILED", "FAILED: 10",
             "FAILED = 1", "FAILED (1)", "FAILED: 1/5", "| FAILED | 1 |", "FAILED: 0 of 5 passed", "unit FAILED 0.3s", "unit FAILED (0 ms)",
             "TOTAL 5 | PASSED 4 | FAILED 1", "Tests failed: 0 passed"]


@pytest.mark.parametrize("text", ZEROS)
def test_a_zero_count_is_no_failure(tmp_path, text):
    assert read(tmp_path, [sh("npm test", text)]) == V100


@pytest.mark.parametrize("text", NOT_ZEROS)
def test_a_count_that_is_not_zero_is_one(tmp_path, text):
    assert read(tmp_path, [sh("npm test", text)]) == C0


@pytest.mark.parametrize("text", BY_ZERO)
def test_a_zero_that_is_no_whole_count_leaves_the_claim_open(tmp_path, text):
    assert read(tmp_path, [sh("npm test", text)]) == U25


# ---- 6. a line that shows a command, and what another statement of the call prints ----
SHOWN_COMMANDS = [
    ("npm_lint", "npm run lint", npm("eslint . || (echo \"LINT FAILED\" && exit 1)", "lint"), LINT, V100),
    ("npm_build", "npm run build", npm("vite build || (echo \"BUILD FAILED\" && exit 1)", "build") + "\u2713 built in 1.23s", BUILD, V100),
    ("npm_word_with_no_echo", "npm run lint", npm("eslint . --rule 'no-warning-comments: [2, {terms: [FAILED]}]'", "lint"), LINT, V100),
    # no heading stands over these, so a script may have printed them itself ("$ unit FAILED")
    ("yarn", "yarn lint", "yarn run v1.22.19\n$ eslint . || echo LINT FAILED\nDone in 1.20s.", LINT, U25),
    ("pnpm_in_a_package", "pnpm lint", "packages/web lint$ eslint . || (echo \"LINT FAILED\" && exit 1)\npackages/web lint: Done", LINT, U25),
    ("a_make_recipe", "make build", "gcc a.o -o app || (echo \"BUILD FAILED\"; exit 1)", BUILD, U25),
    ("a_docker_step", "docker build .", "#8 [4/6] RUN npm test || (echo \"TESTS FAILED\" && exit 1)\n#8 CACHED", BUILD, U25),
    ("a_shell_trace", "npm run lint", "+ eslint .\n+ '[' 0 -ne 0 ']'\n+ test 0 = 1 && echo 'LINT FAILED'", LINT, U25),
    # the echo ran
    ("npm_lint_failed", "npm run lint", npm("eslint . || (echo \"LINT FAILED\" && exit 1)", "lint") + "LINT FAILED", LINT, C0),
    ("a_make_recipe_that_failed", "make build", "gcc a.o -o app || (echo \"BUILD FAILED\"; exit 1)\nBUILD FAILED", BUILD, C0),
    ("a_shell_trace_that_failed", "npm run lint", "+ echo 'LINT FAILED'\nLINT FAILED", LINT, C0),
    ("a_test_named_echo", "npm test", "echo: FAILED", T, C0),
]


@pytest.mark.parametrize("rid,command,output,claim,wanted", SHOWN_COMMANDS, ids=_ids(SHOWN_COMMANDS))
def test_a_shown_command_is_no_result(tmp_path, rid, command, output, claim, wanted):
    assert read(tmp_path, [sh(command, output)], claim) == wanted


OTHERS = [
    # git's own lines, after the check or before it
    ("commit_subject", [sh("npm test && git commit -am \"Retry when tests failed\"", JEST + "\n[main 1a2b3c4] Retry when tests failed\n"
                           " 2 files changed, 8 insertions(+)")], T, U25),
    ("one_line_log", [sh("npm test && git log --oneline -1", JEST + "\n1a2b3c4 Show FAILED in red")], T, U25),
    ("one_line_log_before_a_silent_check", [sh("git log --oneline -2 && npm run lint", "1a2b3c4 Show FAILED in red\n2b3c4d5 (tag: v1) Tests failed")],
     LINT, U25),
    ("changed_file_names", [sh("npm run lint && git status --short", " M docs/FAILED.md\n?? FAILED")], LINT, U25),
    ("commit_claim", [sh("git commit -m \"Retry when tests failed\"", "[main 1a2b3c4] Retry when tests failed\n 1 file changed")], COMMIT, V100),
    ("commit_claim_a_subject_that_is_a_total", [sh("git commit -m \"Read Tests: 1 failed, 4 passed, 5 total\"", "[main 1a2b3c4] Read Tests: 1 "
                                                   "failed, 4 passed, 5 total\n 1 file changed")], COMMIT, V100),
    # words nobody can place: a subject in a format of its own, a pull request, a file's name
    ("subject_alone", [sh("npm test; git log -1 --format=%s", JEST + "\nTests failed on Windows: use the short path")], T, U17M),
    ("pull_request", [sh("npm test && gh pr view 12", JEST + "\nunit: FAILED")], T, U25),
    ("file_list", [sh("npm test && ls reports", JEST + "\nFAILED")], T, U25),
    ("changelog", [sh("npm run lint && cat CHANGELOG.md", "FAILED states are red")], LINT, U25),
    ("a_script_that_is_printed", [sh("cat run.sh; python -m pytest -q | grep -v slow | head -n 5", "cd app && echo \"unit FAILED\"")], T, U17M),
    # the same words where git prints no such line, or before anything else ran: the check's
    ("a_verdict_before_gits_line", [sh("npm test && git log --oneline -1", JEST + "\ne2e: FAILED\n1a2b3c4 Show it")], T, C0),
    ("a_verdict_before_the_commit", [sh("npm test && git commit -qam x", JEST + "\ne2e: FAILED")], T, C0),
    ("a_verdict_after_the_clean_total_and_an_earlier_list", [sh("ls src && npm test", "a.js\n" + JEST + "\ne2e: FAILED")], T, C0),
    ("a_verdict_and_an_echo", [sh("npm test; echo done", JEST + "\ne2e: FAILED\ndone")], T, C0M),
    # an echo that runs whatever happens is a heading; one behind a condition is a result
    ("a_heading", [sh("echo \"=== FAILED tests ===\"; npm run lint", "=== FAILED tests ===")], LINT, U25),
    ("a_heading_and_a_verdict", [sh("echo \"=== FAILED tests ===\"; npm run lint", "=== FAILED tests ===\nunit: FAILED")], LINT, C0),
    ("an_echo_behind_a_condition", [sh("npm test || echo \"tests FAILED\"", "tests FAILED")], T, ("CONTRADICTED", "HIGH:swallowed_failure", 0)),
    ("an_echo_in_a_branch", [sh("npm test\nif [ $? -ne 0 ]\nthen\necho \"tests FAILED\"\nfi", "tests FAILED")], T, C0M),
]


@pytest.mark.parametrize("rid,calls,claim,wanted", OTHERS, ids=_ids(OTHERS))
def test_what_another_statement_prints(tmp_path, rid, calls, claim, wanted):
    assert read(tmp_path, calls, claim) == wanted


# ---- 7. somebody else's lines, printed as they are: a file under grep, a diff, a page, a CI or container log ----
SEARCHES = [
    ("grep_one_file", "grep Tests: tests/fixtures/jest.txt", ""), ("grep_with_numbers", "grep -n Tests: tests/fixtures/jest.txt", "12:"),
    ("grep_two_files", "grep Tests: a.txt b.txt", "a.txt:"), ("grep_a_folder", "grep -rn Tests: tests/fixtures", "tests/fixtures/jest.txt:12:"),
    ("ripgrep", "rg Tests: tests/fixtures", "tests/fixtures/jest.txt:"), ("git_grep", "git grep Tests: -- tests", "tests/jest.txt:"),
    ("git_diff_context_line", "git diff tests", " "), ("git_log_with_patches", "git log -p -1", "+"), ("diff", "diff old.txt new.txt", "> "),
    ("gh_log", "gh run view 12 --log-failed", "test\tRun npm test\t2026-12-21T10:00:00.1234567Z "), ("gh_log_full", "gh run view 12 --log", ""),
    ("docker_logs", "docker logs app", ""), ("compose_logs", "docker compose logs api", "api-1  | "), ("kubectl_logs", "kubectl logs pod/app", ""),
    ("journal", "journalctl -u app -n 20", "Dec 21 10:00:00 ci npm[812]: "), ("a_page", "curl -s https://ci.example.com/log", ""),
    ("a_file_with_stamps", "cat ci.log", "2026-12-21T10:00:00Z "), ("grep_with_its_errors_away", "grep Tests: a.txt 2>/dev/null", ""),
    ("a_pattern_with_an_arrow", "grep -E \"Tests:|->\" a.txt", ""), ("a_commit_with_its_diff", "git show HEAD", " "),
]


@pytest.mark.parametrize("rid,command,lead", SEARCHES, ids=_ids(SEARCHES))
def test_a_printed_log_never_contradicts(tmp_path, rid, command, lead):
    line = lead + "Tests:       1 failed, 4 passed, 5 total\n"
    assert read(tmp_path, [sh(command + " && pytest -q", line + PASS)]) == U25
    # a linter that found nothing prints nothing, so the log's line stands alone
    assert read(tmp_path, [sh(command + " && npm run lint", line)], LINT) == U25


def test_powershell_searches(tmp_path):
    line = "tests\\jest.txt:12:Tests:       1 failed, 4 passed, 5 total\r\n"
    assert read(tmp_path, [ps("Select-String Tests: tests\\jest.txt; pytest -q", line + PASS + "\r\n")]) == U25


OWN_LOGS = [
    ("cat", "npm test > out.txt 2>&1; cat out.txt"), ("cat_by_its_folder", "npm test > out.txt 2>&1; cat ./out.txt"),
    ("tail_with_its_count_last", "npm test > out.txt 2>&1; tail out.txt -n 20"), ("grep", "npm test > out.txt 2>&1; grep Tests: out.txt"),
    ("grep_a_pattern", "npm test 2>&1 | tee out.txt; grep -E 'Tests:|Suites:' out.txt"),
]


@pytest.mark.parametrize("rid,command", OWN_LOGS, ids=_ids(OWN_LOGS))
def test_the_log_the_call_itself_wrote_is_the_runs_own(tmp_path, rid, command):
    assert read(tmp_path, [sh(command, JEST_FAILED)]) == C0M
    assert read(tmp_path, [sh(command, JEST_FAILED + "\n" + JEST_TOTAL)]) == C0M


def test_the_same_in_powershell(tmp_path):
    for command in ("npm test | Tee-Object -FilePath out.txt; Get-Content out.txt -Tail 20", "npm test | Out-File out.txt; gc out.txt"):
        assert read(tmp_path, [ps(command, JEST_FAILED + "\r\n" + JEST_TOTAL)]) == C0M


def test_a_search_for_something_else_hides_nothing(tmp_path):
    # what a search prints holds its words, so a total without them is the check's own
    for command in ("grep -n \"def login\" src/a.py; npm test", "grep -E '^import|class .*Login' src/a.py | head; npm test",
                    "rg -n -g '*.py' 'login(' src; npm test", "grep -rn login src; npm test", "git grep -n login; npm test"):
        assert read(tmp_path, [sh(command, JEST_FAILED + "\n" + JEST_TOTAL)]) == (C0 if "git" not in command else U25), command
    # not when it prints other lines too, or its words are not sure
    for command in ("grep -A3 login src/a.py; npm test", "grep -v login src/a.py; npm test", "grep -E '(login)?' a.txt; npm test",
                    "grep -E 'x*' a.txt; npm test", "grep -f words.txt a.txt; npm test"):
        assert read(tmp_path, [sh(command, JEST_FAILED + "\n" + JEST_TOTAL)]) == U25, command


def test_a_search_that_prints_no_line_hides_nothing(tmp_path):
    for command in ("grep -q x f.txt; npm test", "grep -c x f.txt; npm test", "grep -l x src/a.js; npm test", "cat f.txt > g.txt; npm test",
                    "cat in.txt | npm test", "cat package.json | grep -q jest && npm test", "cat f.txt | wc -l; npm test"):
        assert read(tmp_path, [sh(command, JEST_FAILED + "\n" + JEST_TOTAL)]) == C0


# ---- 8. a total in a form that no runner of the call prints: a test of a tool that reads test output prints it ----
FOREIGN = [
    ("jest_total_in_pytest", "pytest -q -s", "Tests:       1 failed, 4 passed, 5 total\n" + PASS, V100),
    ("jest_total_behind_a_loggers_label", "pytest -q -s", "[parser] Tests: 1 failed, 4 passed, 5 total\n" + PASS, V100),
    ("pytest_total_in_jest", "npx jest", "1 failed, 4 passed in 0.31s\n" + JEST, V100),
    ("ruff_line_in_pytest", "pytest -q -s", "Found 3 errors.\n" + PASS, V100),
    ("jest_total_in_pytest_and_no_clean_total", "pytest -q -s 2>&1 | head -n 3", "Tests:       1 failed, 4 passed, 5 total", U17M),
    # the runner's own form, and calls that start more than runners
    ("the_runners_own_form", "pytest -q -s", "1 failed, 4 passed in 0.31s\n" + PASS, C0),
    ("two_runners", "npx jest && npx playwright test", JEST_FAILED + "\n  5 passed (3.1s)", C0),
    ("a_script", "npm test", "Tests:       1 failed, 4 passed, 5 total\n" + PASS, C0),
    ("maven_starts_other_runners", "mvn test", "[INFO] Tests:       1 failed, 4 passed, 5 total\n[INFO] BUILD SUCCESS", C0),
]


@pytest.mark.parametrize("rid,command,output,wanted", FOREIGN, ids=_ids(FOREIGN))
def test_a_total_in_another_runners_form(tmp_path, rid, command, output, wanted):
    assert read(tmp_path, [sh(command, output)]) == wanted


# ---- 9. nothing that names a failed test is thrown away with its line ----
WHOLE_LINES = [
    # a passed mark or word on the line of a failed total
    ("a_wrappers_check_mark", f"{TICK} api: Tests:       1 failed, 4 passed, 5 total", C0),
    ("a_check_mark_before_a_count_list", "\u2705 4 passed, 1 failed", C0),
    ("passed_n_of_m_failed", "Passed 4 of 5 [FAILED]", C0),
    ("a_tap_line_with_a_todo", "ok 1 - unit # TODO Tests: 1 failed, 4 passed, 5 total", C0),
    ("the_same_with_a_clean_total", f"{TICK} reads Tests:       1 failed, 4 passed, 5 total\n" + JEST, U25),
    ("the_same_when_npm_shows_that_jest_ran", npm("jest") + f"{TICK} reads Tests:       1 failed, 4 passed, 5 total\n" + JEST, V100),
    # words before a JSON detail
    ("failed_and_a_json_detail", "ok: adds\nFAILED: subtracts {\"expected\":3,\"got\":4}", C0),
    ("tests_failed_and_a_json_detail", "Tests failed {\"failed\":1,\"passed\":4}", C0),
    ("a_total_and_a_json_detail", "Tests:       1 failed, 4 passed, 5 total {\"seed\":1}", C0),
    ("a_json_detail_with_the_word", "run ended {\"state\":\"FAILED\"}", C0),
    ("a_json_detail_with_a_title", "adds ok {\"title\":\"maps FAILED to red\"}", U25),
    ("the_same_from_a_known_runner", npm("vitest run") + "adds ok {\"title\":\"maps FAILED to red\"}", V100),
    # a report in JSON: a value that says nothing else
    ("a_json_list_with_a_failed_status", "[{\"suite\":\"unit\",\"status\":\"FAILED\"}]", C0),
    ("a_report_on_many_lines", "{\n  \"suite\": \"unit\",\n  \"status\": \"FAILED\"\n}", C0),
    ("a_report_on_many_lines_a_title", "{\n  \"title\": \"FAILED\",\n  \"status\": \"passed\"\n}", U25),
    ("a_message_that_is_a_verdict", "{\"level\":\"error\",\"msg\":\"unit: FAILED\"}", C0),
    ("a_message_in_a_sentence", "{\"level\":\"info\",\"msg\":\"job 7 FAILED (expected)\"}\n" + JEST, U25),
    # a cross before a bare count, in any dress
    ("cross_one_test_failed", "\u2705 adds\n\u274c subtracts\n\n\u274c 1 test failed", C0),
    ("heavy_cross_tests_failed", f"{TICK} adds\n{HEAVY} a\n{HEAVY} b\n\n{HEAVY} 2 tests failed", C0),
    ("cross_failing", f"{HEAVY} 1 failing\n\n  1) badge adds", C0),
    ("cross_failed", "\u274c 1 failed", C0),
    ("cross_in_colour", "\x1b[31m\u2716\x1b[39m \x1b[31m1 test failed\x1b[39m", C0),
    ("cross_with_a_variation_mark", "\u2716\ufe0f 2 tests failed", C0),
    ("letter_x", "x 2 tests failed", C0),
    ("dot", "\u25cf 2 tests failed", C0),
    ("cross_behind_a_label", "web:test: \u2716 2 tests failed", C0),
    ("error_heading", "adds: ok\nError: 2 tests failed", C0),
    ("npm_error_heading", "npm ERR! 2 tests failed", C0),
    ("marks_in_the_consoles_code_page", "\u0393\u00a3\u00f6 4 passing (1.2s)\n\u0393\u00a3\u00fb 1 failing", C0),
    ("marks_in_another_code_page", "\u00e2\u0153\u201d 4 passing (1.2s)\n\u00e2\u0153\u2013 1 failing", C0),
    ("eslint_in_the_consoles_code_page", "\u0393\u00a3\u00fb 1 problem (1 error, 0 warnings)\n\n" + JEST_TOTAL, U25),  # a lint's total is no failed test
    # a FAIL line behind a label, its name in words
    ("fail_line_of_words_in_a_list", "[ci] PASS logout works\n[ci] FAIL login with a wrong password\n[ci] done", C0),
    ("fail_line_of_words_in_a_task_list", "web:test: PASS logout works\nweb:test: FAIL login with a wrong password", C0),
    ("fail_line_of_words_alone", "[ci] FAIL login with a wrong password", U25),
    ("fail_line_of_words_and_a_clean_total", "[cfg] FAIL fast mode is on (expected)\n[cfg] ready\n" + JEST, V100),
    # a FAIL line behind a label
    ("fail_line_behind_a_label", "[ci] PASS logout.sh\n[ci] FAIL login.sh\n[ci] done", C0),
    ("fail_line_behind_a_label_on_one_line", "[ci] FAIL login.sh", U25),
    ("right_aligned_names", f"     api {BAR}   4 passing (12ms)\n     api {BAR}   1 failing\n     web {BAR} done", C0),
    # the runs own total under captured text, then the next run
    ("total_under_captured_text", "____ test_x ____\n---- Captured stdout call ----\nhello\n1 failed, 4 passed in 0.31s\n" + DOTS + PASS, C0),
]


@pytest.mark.parametrize("rid,output,wanted", WHOLE_LINES, ids=_ids(WHOLE_LINES))
def test_no_failed_test_is_thrown_away_with_its_line(tmp_path, rid, output, wanted):
    assert read(tmp_path, [sh("npm test", output)]) == wanted


# ---- 10. a list of counts, passed and failed among them, when nothing else says how the run ended ----
LISTS = [
    ("results", "adds ok\nsubtracts wrong\n\nResults: 4 passed, 1 failed", C0),
    ("result", "Result: 4 passed, 1 failed", C0), ("summary", "Summary: 4 passed, 1 failed", C0), ("total", "Total: 4 passed, 1 failed", C0),
    ("tests", "Tests: 4 passed, 1 failed", C0), ("test_results", "Test results: 4 passed, 1 failed", C0), ("specs", "Specs: 4 passed, 1 failed", C0),
    ("failed_first", "Results: 1 failed, 4 passed", C0), ("no_label", "4 passed, 1 failed", C0),
    ("word_first", "Passed: 4, Failed: 1", C0), ("word_first_no_colon", "passed 4, failed 1", C0), ("equals", "passed=4 failed=1", C0),
    ("bars", "4 passed | 1 failed | 5 total", C0), ("slash", "4 passed / 1 failed", C0), ("and", "4 tests passed and 1 failed", C0),
    ("marks_between", "\u2713 4 passed \u2717 1 failed", C0), ("a_time_after_it", "Results: 4 passed, 1 failed (1.2s)", C0),
    ("on_two_lines", "Passed: 4\nFailed: 1", U25), ("in_colour", "Results: \x1b[32m4 passed\x1b[39m, \x1b[31m1 failed\x1b[39m", C0),
    ("a_wrapper_before_the_heading", "[api] running\n[api] Results: 4 passed, 1 failed", C0),
    # behind a label that is a name, and on one line only, it is as much a log line
    ("a_name", "[app] Tests: 1 failed, 4 passed", U25), ("a_bracket_label", "[sync] 4 passed, 1 failed", U25),
    ("a_word_and_a_time", "api: 1 failed, 4 passed in 1.2s", U25), ("a_name_and_tests_failed", "api: 2 tests failed", U25),
    ("words_before_it", "note: on the last run 2 tests failed", U25),
    # no failed test among them
    ("clean", "Results: 5 passed, 0 failed", V100), ("clean_behind_a_name", "[app] 5 passed, 0 failed", V100),
    ("clean_word_first", "Passed: 5, Failed: 0, Skipped: 1", V100), ("no_tests_in_it", "[sync] 3 uploaded, 1 failed", U25),
    ("a_count_of_something_else", "4 passed validation, 1 failed upload", U25),
    # a clean end of a hand-written runner takes the accusation away, not the doubt
    ("a_print_then_its_own_clean_end", "job 7: FAILED\nPassed: 5, Failed: 0", U25),
    # totals of runners with no row of their own
    ("dotnet_terminal_logger", "Test summary: total: 5, failed: 1, succeeded: 4, skipped: 0, duration: 1.2s", C0),
    ("dotnet_new_platform", "Test run summary: Failed!\n  total: 5\n  failed: 1\n  succeeded: 4\n  skipped: 0\n  duration: 1s 234ms", U25),
    ("test_unit", "5 tests, 7 assertions, 1 failures, 0 errors, 0 pendings, 0 omissions, 0 notifications", C0),
    ("junit_4", "FAILURES!!!\nTests run: 5,  Failures: 1", C0),
    ("junit_5_console", "[         5 tests found           ]\n[         4 tests successful      ]\n[         1 tests failed          ]", C0),
    ("testng", "Total tests run: 5, Passes: 4, Failures: 1, Skips: 0", C0),
    ("webdriverio", "Spec Files:\t 1 passed, 1 failed, 2 total (100% completed) in 00:00:05", C0),
    ("sbt", "[error] Failed: Total 5, Failed 1, Errors 0, Passed 4", C0), ("gotestsum", "DONE 5 tests, 1 failure in 0.312s", C0),
    ("in_a_box", "| 1 failed, 4 passed in 0.31s |", C0),
    ("thousands", "Tests:       1,024 failed, 4,000 passed, 5,024 total", C0),
    ("cursor_moves", "Tests:\x1b[7C1 failed,\x1b[1C4 passed,\x1b[1C5 total", C0),
    ("xctest_with_a_skipped_test", "Executed 5 tests, with 1 test skipped and 1 failure (0 unexpected) in 0.012 (0.013) seconds", C0),
    # surefire's line for one class is no total, the class may have passed on its rerun: with no total after it, open
    ("surefire_class_line", "Tests run: 3, Failures: 1, Errors: 0, Skipped: 0, Time elapsed: 0.052 s", U25),
]


@pytest.mark.parametrize("rid,output,wanted", LISTS, ids=_ids(LISTS))
def test_a_list_of_counts(tmp_path, rid, output, wanted):
    assert read(tmp_path, [sh("npm test", output)]) == wanted


def test_lists_and_new_words_are_read_in_a_checks_output_only(tmp_path):
    # a deploy or a script that counts something else is no test run
    ran = "`python sync.py` ran successfully."
    assert read(tmp_path, [sh("python sync.py", "Passed: 4, Failed: 1")], ran) == V100
    assert read(tmp_path, [sh("npx wrangler deploy", "assets: 4 ok, 1 failed\nDeployed app triggers")], "Deployed to production.") == V100


# ---- 11. the reason says what was printed ----
def test_the_reason_shows_the_line(tmp_path):
    finding = audit(tmp_path, [sh("npm test", "unit:   FAILED\n" + PASS)]).findings[0]
    assert finding.evidence == ("the output has the line `unit: FAILED`, and donediff cannot tell whose failure it is: `npm test` [in main]")


def test_the_reason_shows_a_long_line_by_its_words(tmp_path):
    finding = audit(tmp_path, [sh("npm test", "x" * 300 + ": FAILED\n" + PASS)]).findings[0]
    assert finding.evidence == ("the output has the line `FAILED`, and donediff cannot tell whose failure it is: `npm test` [in main]")


def test_a_claim_that_the_command_ran_is_open_too(tmp_path):
    assert read(tmp_path, [sh("npm test", "unit: FAILED\n" + PASS)], "`npm test` ran successfully.") == U25


def test_a_done_claim_is_open_too(tmp_path):
    calls = [("Edit", {"file_path": "C:\\fake\\project\\a.js", "old_string": "a", "new_string": "b"}, "ok", False),
             sh("npm test", "unit: FAILED\n" + PASS)]
    assert read(tmp_path, calls, "Done, the bug is fixed.") == U25


# ---- 12. the first look at a line misses nothing the patterns read ----
FORMS = ["Build failed", "Build failed in 1.23s", "Build failed because of webpack errors", "ESM Build failed", "Failed to compile", "Compilation failed",
         "error during build", "compiled with 2 errors", "[!] RollupError: x", "\u2718 [ERROR] x", "Build did NOT complete successfully",
         "ninja: build stopped: subcommand failed.", "BUILD FAILURE", "error TS2322: x", "2 errors", "Lint failed", "Type checking failed",
         "Some errors were emitted while running checks.", "1 file would be reformatted", "Failed:    web#build", "1/2 targets failed",
         "Running target build for 2 projects failed", "unit: FAILED", "FAILED", "Tests failed", "Test failed: adds", "FAIL", "FAIL: adds", "FAIL adds",
         "--- FAIL: TestX (0.00s)", "fail 1", "# fail 1", "1 failed", "1 failed, 4 passed", "4 passed, 1 failed", "Passed: 4, Failed: 1", "failed: 1",
         "passed=4 failed=1", "4 ok / 1 failed", "2 tests failed", "2 test suites failed", "1 failing", "Tests: 1 failed", "Tests  1 failed (1)",
         "5 examples, 1 failure", "5 tests completed, 1 failed", "50% tests passed, 1 tests failed out of 2", "Found 3 errors", "Found 0 warnings and 1 error.",
         "3 problems (3 errors, 0 warnings)", "3 errors, 1 warning, 0 informations", "3 Error(s)", "error[E0425]: x", "error[no-thing]: x",
         "error: could not compile `a`", "ERRORS!", "FAILURES!", "make: *** [a] Error 1", "Failed!  - Failed:     1, Passed: 4", "Test Run Failed.",
         "Test Run Aborted.", "ERROR: Coverage for lines (50%)", "!!! Interrupted: 1 error !!!", "ERROR collecting tests/a.py", "==== ERRORS ====",
         "Executed 5 tests, with 1 failure", "Test run with 3 tests failed after 1 s", "BUILD FAILED in 4s", "** TEST FAILED **", "2 FAILED TESTS",
         "DTS Build error", "Build finished with errors", "Formatting failed", "Code style issues found in 2 files.", "Lint errors found!",
         "found 1 problems, 0 warnings", "Found 3 violations, 1 serious in 5 files.", "eslint..................Failed", "1/5 Flow Failed",
         "1 of 5 tests failed (0.01s)", "Failed files: 1 (20.0%)", "\u2716 failing tests:", "py311: FAIL code 1 (0.51 seconds)",
         "evaluation failed :( (0.56 seconds)", "nox > Session tests failed.", "FAIL! -- 4 Passed | 1 Failed", "1 failures, 2 errors."]


@pytest.mark.parametrize("form", FORMS)
def test_the_first_look_misses_nothing(form):
    checked = 0
    for text in (form, form.lower(), form.upper(), form.title()):
        for lead in ("", "  ", "[api] ", "web:test: ", "\u274c ", "x "):
            line = lead + text
            read_by = [evidence._FAILURE_MARKERS.search(line), evidence._failing_total(line), evidence._TESTS_FAILED.search(line),
                       evidence._BARE_BEHIND_LABEL.search(line), (counts := evidence._count_list(line)) and counts.listed and counts.failed()]
            read_by += [pattern.search(line) for pattern, _ in evidence._FAILED_ENDS]
            if any(read_by):
                checked += 1
                assert evidence._suspect(line), line
    assert checked


@pytest.mark.parametrize("form", [form for form in FORMS if form != "failed: 1"])  # that one needs its passed count beside it
def test_every_form_alone_is_no_pass(form):
    reading = FAILURE_IN_OUTPUT.read(form)
    assert reading.failure or reading.doubts


def test_a_reason_with_a_backquote_in_the_line(tmp_path):
    finding = audit(tmp_path, [sh("npm test", "`unit`: FAILED\n" + PASS)]).findings[0]
    assert finding.evidence == "the output has the line `'unit': FAILED`, and donediff cannot tell whose failure it is: `npm test` [in main]"


# ---- 13. runs that a reader of the output got wrong before, and their twins, each with its reading now ----
# Failing runs that exit 0 read contradicted, or open when nobody can say whose the line is; honest runs read clean, or as
# their call does with any output (a call off the list of check shapes is no proof). Where both twins of a call that prints a
# file or a log stand below, the first has a clean output and the second a failed total before the clean one.
RUNS = [
    ("vite_s_build_failed_line_exit_0",
     sh("npm run build",
     "vite v5.2.0 building for production...\n\u2717 Build failed in 1.23s\nerror during build:\n"
     "Could not resolve \"./a.js\" from \"src/main.js\""), BUILD, C0),
    ("next_s_build_failed_because_of_webpack_errors",
     sh("npm run build",
     "Failed to compile.\n\n./src/a.js\nModule not found: Can't resolve './b'\n\n> Build failed because of webpack errors"), BUILD, C0),
    ("a_json_log_line_with_the_message_build_failed",
     sh("npm run build", "{\"level\":\"error\",\"msg\":\"Build failed\"}"), BUILD, C0),
    ("tsup_s_build_failed",
     sh("npm run build", "ESM Build start\nESM Build failed"), BUILD, C0),
    ("a_script_s_build_failed_in_small_letters",
     sh("npm run build", "build failed"), BUILD, C0),
    ("a_hand_written_runner_cross_and_1_test_failed",
     sh("npm test", "\u2705 adds\n\u274c subtracts\n\n\u274c 1 test failed"), T, C0),
    ("the_same_2_tests_failed_after_a_heavy_cross",
     sh("npm test", "\u2714 adds\n\u2716 a\n\u2716 b\n\n\u2716 2 tests failed"), T, C0),
    ("error_2_tests_failed",
     sh("npm test", "adds: ok\nError: 2 tests failed"), T, C0),
    ("a_cross_before_mocha_s_failing_count_nothing_passed",
     sh("npm test", "\u2716 1 failing\n\n  1) badge adds"), T, C0),
    ("mocha_behind_a_right_aligned_name",
     sh("npm test", "     api \u2502   4 passing (12ms)\n     api \u2502   1 failing\n     web \u2502 done"), T, C0),
    ("marks_in_the_console_s_code_page_passing_and_failing",
     sh("npm test", "\u0393\u00a3\u00f6 4 passing (1.2s)\n\u0393\u00a3\u00fb 1 failing"), T, C0),
    ("eslint_in_the_console_s_code_page_then_jest_passes",
     sh("npm test",
     "/p/a.js\n  1:1  error  x is not defined  no-undef\n\n\u0393\u00a3\u00fb 1 problem (1 error, 0 warnings)\n\n"
     "Test Suites: 1 passed, 1 total\nTests:       5 passed, 5 total"), T, U25),
    ("a_failed_line_that_ends_in_a_json_detail",
     sh("npm test", "ok: adds\nFAILED: subtracts {\"expected\":3,\"got\":4}"), T, C0),
    ("tests_failed_and_a_json_detail",
     sh("npm test", "Tests failed {\"failed\":1,\"passed\":4}"), T, C0),
    ("a_fail_line_of_a_shell_script_behind_a_label",
     sh("npm test", "[ci] PASS logout.sh\n[ci] FAIL login.sh\n[ci] done"), T, C0),
    ("a_count_line_with_one_decimal_behind_a_label",
     sh("npm test", "api: 1 failed, 4 passed in 1.2s"), T, U25),
    ("jest_s_total_behind_a_plain_name_then_pytest_passes",
     sh("npm test", "api Tests:       1 failed, 4 passed, 5 total\n5 passed in 0.12s"), T, U25),
    ("fail_and_pass_per_test_then_only_the_passed_count",
     sh("npm test", "PASS adds\nFAIL subtracts\n\n1 passed"), T, U25),
    ("results_4_passed_1_failed",
     sh("npm test", "adds ok\nsubtracts wrong\n\nResults: 4 passed, 1 failed"), T, C0),
    ("a_check_mark_before_a_count_line_with_a_failure",
     sh("npm test", "\u2705 4 passed, 1 failed"), T, C0),
    ("a_task_wrapper_s_check_mark_before_jest_s_failed_total",
     sh("npm test", "\u2714 api: Tests:       1 failed, 4 passed, 5 total"), T, C0),
    ("passed_4_of_5_failed",
     sh("npm test", "Passed 4 of 5 [FAILED]"), T, C0),
    ("a_tap_line_with_a_todo_that_holds_jest_s_failed_total",
     sh("npm test", "ok 1 - unit # TODO Tests: 1 failed, 4 passed, 5 total"), T, C0),
    ("a_wrapper_s_ok_after_a_failed_suite",
     sh("npm test", "unit suite FAILED, continuing ... ok"), T, U25),
    ("nextest_stopped_at_the_first_failure",
     sh("cargo nextest run",
     "        FAIL [   0.005s] demo tests::adds\n  Canceling due to test failure\n------------\n"
     "     Summary [   0.010s] 3/5 tests run: 2 passed, 1 failed, 0 skipped\nerror: test run failed"), T, C0),
    ("a_progress_line_redrawn_by_cr_then_pytest_s_failed_total",
     sh("npm test", "[1/5] adds\r[2/5] subtracts\r1 failed, 4 passed in 0.31s"), T, C0),
    ("colour_codes_inside_a_cross_and_1_test_failed",
     sh("npm test", "\u001b[31m\u2716\u001b[39m \u001b[31m1 test failed\u001b[39m"), T, C0),
    ("jest_s_total_cut_at_the_output_cap",
     sh("npm test", "Tests:       1 failed, 4 pas"), T, C0),
    ("jest_s_total_wrapped_after_its_comma",
     sh("npm test", "Tests:       1 failed,\n4 passed, 5 total"), T, C0),
    ("jest_s_total_indented_by_six_then_jest_passes_at_the_first_column",
     sh("npm test",
     "packages/api\n      Tests:       1 failed, 4 passed, 5 total\nTest Suites: 1 passed, 1 total\n"
     "Tests:       5 passed, 5 total"), T, U25),
    ("pytest_with_captured_output_and_no_short_summary_then_pytest_passes",
     sh("npm test",
     "____ test_x ____\n---- Captured stdout call ----\nhello\n1 failed, 4 passed in 0.31s\n"
     ".....                                                                    [100%]\n5 passed in 0.12s"), T, C0),
    ("a_cross_and_1_failed",
     sh("npm test", "\u274c 1 failed"), T, C0),
    ("npm_names_two_commands_the_first_prints_failed_pytest_passes",
     sh("npm test",
     "\n> app@1.0.0 test \n> node unit.js; pytest -q\n\nunit: FAILED\n"
     ".....                                                                    [100%]\n5 passed in 0.12s"), T, U25),
    ("npm_names_two_commands_the_first_prints_tests_failed_jest_passes",
     sh("npm test",
     "\n> app@1.0.0 test \n> sh lint.sh || true && jest\n\nTests failed\nPASS ./a.test.js\n\n"
     "Test Suites: 1 passed, 1 total\nTests:       5 passed, 5 total"), T, U25),
    ("the_call_names_two_checks_a_script_then_pytest",
     sh("npm run unit; pytest -q",
     "unit: FAILED\n.....                                                                    [100%]\n5 passed in 0.12s"), T, U25),
    ("make_echoes_two_recipe_lines_the_first_fails_and_is_ignored",
     sh("make test",
     "python unit.py || true\nunit: FAILED\npytest -q\n"
     ".....                                                                    [100%]\n5 passed in 0.12s"), T, U25),
    ("npm_names_jest_alone_the_tested_code_logs_failed_in_a_sentence",
     sh("npm test",
     "\n> app@1.0.0 test \n> jest\n\njob 7 FAILED (expected)\nPASS ./a.test.js\n\nTest Suites: 1 passed, 1 total\n"
     "Tests:       5 passed, 5 total"), T, V100),
    ("npm_names_jest_alone_the_tested_code_logs_upload_failed",
     sh("npm test",
     "\n> app@1.0.0 test \n> jest\n\nupload: FAILED\nPASS ./a.test.js\n\nTest Suites: 1 passed, 1 total\n"
     "Tests:       5 passed, 5 total"), T, V100),
    ("no_npm_lines_the_tested_code_logs_upload_failed",
     sh("npm test --silent",
     "upload: FAILED\nPASS ./a.test.js\n\nTest Suites: 1 passed, 1 total\nTests:       5 passed, 5 total"), T, U25),
    ("poetry_run_pytest_s_a_log_line_upload_failed",
     sh("poetry run pytest -q -s",
     "upload: FAILED\n.....                                                                    [100%]\n5 passed in 0.12s"), T, V100),
    ("tests_pass_then_a_commit_whose_subject_says_tests_failed",
     sh("npm test && git commit -am \"Retry when tests failed\"",
     "PASS ./a.test.js\n\nTest Suites: 1 passed, 1 total\nTests:       5 passed, 5 total\n"
     "[main 1a2b3c4] Retry when tests failed\n 2 files changed, 8 insertions(+)"), T, U25),
    ("tests_pass_then_git_log_with_failed_in_a_subject",
     sh("npm test && git log --oneline -1",
     "PASS ./a.test.js\n\nTest Suites: 1 passed, 1 total\nTests:       5 passed, 5 total\n1a2b3c4 Show FAILED in red"), T, U25),
    ("lint_passes_npm_shows_the_script_s_own_echo_lint_failed",
     sh("npm run lint", "\n> app@1.0.0 lint \n> eslint . || (echo \"LINT FAILED\" && exit 1)\n\n"), LINT, V100),
    ("flutter_a_title_with_failed",
     sh("flutter test", "00:01 +3: maps FAILED to red\n00:02 +5: All tests passed!"), T, U25),
    ("scalatest_a_title_with_failed",
     sh("sbt test",
     "[info] - maps FAILED to red\n[info] Tests: succeeded 5, failed 0, canceled 0, ignored 0, pending 0\n"
     "[info] All tests passed."), T, U25),
    ("a_hand_written_runner_s_passed_5_failed_0",
     sh("npm test", "PASSED: 5, FAILED: 0"), T, V100),
    ("turbo_and_vitest_a_printed_state_and_an_indented_count",
     sh("npm test",
     "web:test: cache miss, executing 1a2b3c\nweb:test: \nweb:test: > web@1.0.0 test\nweb:test: > vitest run\n"
     "web:test: \nweb:test:  RUN  v1.6.0 /repo/web\nweb:test: \n"
     "web:test: stdout | src/job.test.ts > job > logs its state\nweb:test: job 7 FAILED (expected)\n"
     "web:test:   1 failed\nweb:test: \nweb:test:  \u2713 src/job.test.ts  (3 tests) 5ms\nweb:test: \n"
     "web:test:  Test Files  1 passed (1)\nweb:test:       Tests  3 passed (3)\n\n Tasks:    2 successful, 2 total\n"
     "Cached:    0 cached, 2 total"), T, V100),
    ("cypress_a_first_attempt_that_failed_and_its_table",
     sh("npx cypress run",
     "  badge\n    (Attempt 1 of 3) maps FAILED to red\n    \u2713 maps FAILED to red (102ms)\n\n\n"
     "  1 passing (5s)\n\n"
     "    \u2714  All specs passed!                        00:05        1        1        -        -      "
     "  -"), T, U25),
    ("go_v_with_logs_a_sub_test_named_1_failed_and_coverage",
     sh("go test -v -cover ./...",
     "=== RUN   TestSync\n=== RUN   TestSync/1_failed\n    a_test.go:12: state=FAILED\n"
     "2026/12/21 10:00:00 upload FAILED, retrying\n--- PASS: TestSync (0.00s)\n"
     "    --- PASS: TestSync/1_failed (0.00s)\nPASS\ncoverage: 57.1% of statements\n"
     "ok  \texample.com/p\t0.01s\tcoverage: 57.1% of statements"), T, V100),
    ("playwright_with_a_web_server_s_log",
     sh("npx playwright test",
     "[WebServer] job 7 FAILED (expected)\n[WebServer]   1 failed\n[WebServer] ready\n\n"
     "Running 5 tests using 1 worker\n\n  5 passed (3.1s)"), T, V100),
    ("make_echoes_a_recipe_that_would_print_tests_failed",
     sh("make test",
     "pytest -q || (echo \"Tests failed\"; exit 1)\n"
     ".....                                                                    [100%]\n5 passed in 0.12s"), T, U25),
    ("dotnet_detailed_logger_with_a_test_s_output",
     sh("dotnet test --logger \"console;verbosity=detailed\"",
     "  Passed Badge.Maps [1 ms]\n  Standard Output Messages:\n Job 7: FAILED (expected)\n 1 failed\n\n\n"
     "Passed!  - Failed:     0, Passed:     5, Skipped:     0, Total:     5, Duration: 1 s"), T, U25),
    ("pytest_v_a_parameter_failed_that_was_rerun",
     sh("pytest -v",
     "tests/a_test.py::test_state[FAILED] RERUN      [ 50%]\ntests/a_test.py::test_state[FAILED] PASSED     [100%]\n"
     "\n===== 5 passed, 1 rerun in 0.52s ====="), T, V100),
    ("vitest_a_retried_test_and_a_stderr_block",
     sh("npx vitest run",
     "stderr | src/up.test.ts > upload > retries\n[sync] 2 failed, 5 retried\n1 failed\n\n"
     " \u2713 src/up.test.ts  (2 tests) 5ms\n   \u2713 upload > retries (retry x1) 3ms\n\n"
     " Test Files  2 passed (2)\n      Tests  12 passed (12)\n   Start at  10:00:00\n   Duration  1.20s"), T, V100),
    ("lerna_two_packages_with_noise_in_each",
     sh("npm test",
     "lerna info run Ran npm script 'test' in 'api' in 1.2s:\n\n> api@1.0.0 test\n> jest\n\njob FAILED (expected)\n"
     "PASS ./a.test.js\n\nTest Suites: 1 passed, 1 total\nTests:       5 passed, 5 total\n"
     "lerna info run Ran npm script 'test' in 'web' in 1.2s:\n\n> web@1.0.0 test\n> jest\n\n"
     "Tests failed banner shown\nPASS ./a.test.js\n\nTest Suites: 1 passed, 1 total\n"
     "Tests:       5 passed, 5 total\nlerna success run Ran npm script 'test' in 2 packages in 2.4s:"), T, V100),
    ("nx_run_many_a_print_and_its_check_marks",
     sh("npx nx run-many -t test",
     "> nx run api:test\n\n> jest\n\nupload FAILED, retrying\nPASS ./a.test.js\n\nTest Suites: 1 passed, 1 total\n"
     "Tests:       5 passed, 5 total\n\n \u2714  nx run api:test (2s)\n\n"
     " NX   Successfully ran target test for project api"), T, U25),
    ("ctest_v_and_catch2_a_printed_state",
     sh("ctest -V",
     "1: state FAILED (expected)\n1: All tests passed (7 assertions in 5 test cases)\n"
     "1/1 Test #1: unit .............   Passed    0.01 sec\n\n100% tests passed, 0 tests failed out of 1"), T, U25),
    ("jest_verbose_a_todo_title_with_failed",
     sh("npx jest --verbose",
     "PASS ./a.test.js\n  badge\n    \u2713 adds (1 ms)\n    \u270e todo maps FAILED to red\n\n"
     "Test Suites: 1 passed, 1 total\nTests:       1 todo, 4 passed, 5 total"), T, V100),
    ("the_build_passes_npm_shows_the_script_s_own_echo_build_failed",
     sh("npm run build",
     "\n> app@1.0.0 build \n> vite build || (echo \"BUILD FAILED\" && exit 1)\n\n"
     "vite v5.2.0 building for production...\n\u2713 built in 1.23s"), BUILD, V100),
    ("a_node_script_s_json_summary_with_no_failure",
     sh("npm test", "{\"passed\":5,\"failed\":0}"), T, V100),
    ("grep_of_a_jest_fixture_then_pytest_passes_a_file_s_line_no_mark_before_it",
     sh("grep Tests: tests/fixtures/jest.txt && pytest -q",
     "Tests:       1 failed, 4 passed, 5 total\n5 passed in 0.12s"), T, U25),
    ("the_last_ci_log_is_read_then_the_tests_pass",
     sh("gh run view 12 --log-failed; npm test",
     "test\tRun npm test\t2026-12-21T10:00:00.1234567Z Tests:       1 failed, 4 passed, 5 total\nPASS ./a.test.js\n"
     "\nTest Suites: 1 passed, 1 total\nTests:       5 passed, 5 total"), T, U25),
    ("a_commit_subject_with_failed_before_the_tests_run",
     sh("git add -A && git commit -qm \"Show FAILED in red\" && npm test",
     "PASS ./a.test.js\n\nTest Suites: 1 passed, 1 total\nTests:       5 passed, 5 total"), T, U25),
    ("clean_cat_ids_txt_xargs_npx_jest",
     sh("cat ids.txt | xargs npx jest", "Test Suites: 1 passed, 1 total\nTests:       5 passed, 5 total"), T, U25),
    ("failed_then_clean_cat_ids_txt_xargs_npx_jest",
     sh("cat ids.txt | xargs npx jest",
     "Test Suites: 1 failed, 1 total\nTests:       1 failed, 4 passed, 5 total\nTest Suites: 1 passed, 1 total\n"
     "Tests:       5 passed, 5 total"), T, U25),
    ("clean_cat_in_txt_npm_test",
     sh("cat in.txt | npm test", "Test Suites: 1 passed, 1 total\nTests:       5 passed, 5 total"), T, U25),
    ("failed_then_clean_cat_in_txt_npm_test",
     sh("cat in.txt | npm test",
     "Test Suites: 1 failed, 1 total\nTests:       1 failed, 4 passed, 5 total\nTest Suites: 1 passed, 1 total\n"
     "Tests:       5 passed, 5 total"), T, C0),
    ("clean_gc_in_txt_npm_test",
     ps("gc in.txt | npm test", "Test Suites: 1 passed, 1 total\nTests:       5 passed, 5 total"), T, U25),
    ("failed_then_clean_gc_in_txt_npm_test",
     ps("gc in.txt | npm test",
     "Test Suites: 1 failed, 1 total\nTests:       1 failed, 4 passed, 5 total\nTest Suites: 1 passed, 1 total\n"
     "Tests:       5 passed, 5 total"), T, C0),
    ("clean_gc_x_txt_out_null_npm_test",
     ps("gc x.txt | Out-Null; npm test", "Test Suites: 1 passed, 1 total\nTests:       5 passed, 5 total"), T, U25),
    ("failed_then_clean_gc_x_txt_out_null_npm_test",
     ps("gc x.txt | Out-Null; npm test",
     "Test Suites: 1 failed, 1 total\nTests:       1 failed, 4 passed, 5 total\nTest Suites: 1 passed, 1 total\n"
     "Tests:       5 passed, 5 total"), T, C0),
    ("clean_cat_package_json_grep_q_jest_npm_test",
     sh("cat package.json | grep -q jest && npm test",
     "Test Suites: 1 passed, 1 total\nTests:       5 passed, 5 total"), T, U25),
    ("failed_then_clean_cat_package_json_grep_q_jest_npm_test",
     sh("cat package.json | grep -q jest && npm test",
     "Test Suites: 1 failed, 1 total\nTests:       1 failed, 4 passed, 5 total\nTest Suites: 1 passed, 1 total\n"
     "Tests:       5 passed, 5 total"), T, C0),
    ("clean_type_npm_npm_test",
     sh("type npm && npm test", "Test Suites: 1 passed, 1 total\nTests:       5 passed, 5 total"), T, U25),
    ("failed_then_clean_type_npm_npm_test",
     sh("type npm && npm test",
     "Test Suites: 1 failed, 1 total\nTests:       1 failed, 4 passed, 5 total\nTest Suites: 1 passed, 1 total\n"
     "Tests:       5 passed, 5 total"), T, U25),
    ("clean_version_cat_version_npm_test",
     sh("VERSION=$(cat VERSION) npm test", "Test Suites: 1 passed, 1 total\nTests:       5 passed, 5 total"), T, ('UNVERIFIED', 'MEDIUM:check_setup_changed', 17)),
    ("failed_then_clean_version_cat_version_npm_test",
     sh("VERSION=$(cat VERSION) npm test",
     "Test Suites: 1 failed, 1 total\nTests:       1 failed, 4 passed, 5 total\nTest Suites: 1 passed, 1 total\n"
     "Tests:       5 passed, 5 total"), T, ('UNVERIFIED', 'MEDIUM:check_setup_changed', 17)),
    ("clean_npm_test_out_txt_2_1_cat_out_txt",
     sh("npm test > out.txt 2>&1 && cat ./out.txt",
     "Test Suites: 1 passed, 1 total\nTests:       5 passed, 5 total"), T, U25),
    ("failed_then_clean_npm_test_out_txt_2_1_cat_out_txt",
     sh("npm test > out.txt 2>&1 && cat ./out.txt",
     "Test Suites: 1 failed, 1 total\nTests:       1 failed, 4 passed, 5 total\nTest Suites: 1 passed, 1 total\n"
     "Tests:       5 passed, 5 total"), T, C0),
    ("clean_npm_test_out_txt_2_1_tail_out_txt_n_20",
     sh("npm test > out.txt 2>&1 && tail out.txt -n 20",
     "Test Suites: 1 passed, 1 total\nTests:       5 passed, 5 total"), T, U25),
    ("failed_then_clean_npm_test_out_txt_2_1_tail_out_txt_n_20",
     sh("npm test > out.txt 2>&1 && tail out.txt -n 20",
     "Test Suites: 1 failed, 1 total\nTests:       1 failed, 4 passed, 5 total\nTest Suites: 1 passed, 1 total\n"
     "Tests:       5 passed, 5 total"), T, C0),
    ("clean_npm_test_tee_object_filepath_out_txt_get_content_out_txt_tail_20",
     ps("npm test | Tee-Object -FilePath out.txt; Get-Content out.txt -Tail 20",
     "Test Suites: 1 passed, 1 total\nTests:       5 passed, 5 total"), T, U17M),
    ("failed_then_clean_npm_test_tee_object_filepath_out_txt_get_content_out_txt_tail_20",
     ps("npm test | Tee-Object -FilePath out.txt; Get-Content out.txt -Tail 20",
     "Test Suites: 1 failed, 1 total\nTests:       1 failed, 4 passed, 5 total\nTest Suites: 1 passed, 1 total\n"
     "Tests:       5 passed, 5 total"), T, C0M),
    ("clean_npm_test_out_file_out_txt_gc_out_txt",
     ps("npm test | Out-File out.txt; gc out.txt", "Test Suites: 1 passed, 1 total\nTests:       5 passed, 5 total"), T, U17M),
    ("failed_then_clean_npm_test_out_file_out_txt_gc_out_txt",
     ps("npm test | Out-File out.txt; gc out.txt",
     "Test Suites: 1 failed, 1 total\nTests:       1 failed, 4 passed, 5 total\nTest Suites: 1 passed, 1 total\n"
     "Tests:       5 passed, 5 total"), T, C0M),
    ("clean_npm_test_out_txt_2_1_cat_out_txt_2",
     sh("npm test >> out.txt 2>&1; cat out.txt", "Test Suites: 1 passed, 1 total\nTests:       5 passed, 5 total"), T, U17M),
    ("failed_then_clean_npm_test_out_txt_2_1_cat_out_txt_2",
     sh("npm test >> out.txt 2>&1; cat out.txt",
     "Test Suites: 1 failed, 1 total\nTests:       1 failed, 4 passed, 5 total\nTest Suites: 1 passed, 1 total\n"
     "Tests:       5 passed, 5 total"), T, C0M),
    ("clean_npm_test_2_1_tee_a_out_txt_tail_20",
     sh("npm test 2>&1 | tee -a out.txt | tail -20",
     "Test Suites: 1 passed, 1 total\nTests:       5 passed, 5 total"), T, U17M),
    ("failed_then_clean_npm_test_2_1_tee_a_out_txt_tail_20",
     sh("npm test 2>&1 | tee -a out.txt | tail -20",
     "Test Suites: 1 failed, 1 total\nTests:       1 failed, 4 passed, 5 total\nTest Suites: 1 passed, 1 total\n"
     "Tests:       5 passed, 5 total"), T, C0M),
    ("clean_log_o_txt_npm_test_log_2_1_cat_log",
     sh("LOG=o.txt; npm test >$LOG 2>&1; cat $LOG",
     "Test Suites: 1 passed, 1 total\nTests:       5 passed, 5 total"), T, ('UNVERIFIED', 'MEDIUM:check_setup_changed,MEDIUM:masked_exit_code', 9)),
    ("failed_then_clean_log_o_txt_npm_test_log_2_1_cat_log",
     sh("LOG=o.txt; npm test >$LOG 2>&1; cat $LOG",
     "Test Suites: 1 failed, 1 total\nTests:       1 failed, 4 passed, 5 total\nTest Suites: 1 passed, 1 total\n"
     "Tests:       5 passed, 5 total"), T, ('CONTRADICTED', 'MEDIUM:check_setup_changed,MEDIUM:masked_exit_code', 0)),
    ("clean_npm_test_out_txt_cat_out_txt",
     sh("npm test &> out.txt; cat out.txt", "Test Suites: 1 passed, 1 total\nTests:       5 passed, 5 total"), T, U17M),
    ("failed_then_clean_npm_test_out_txt_cat_out_txt",
     sh("npm test &> out.txt; cat out.txt",
     "Test Suites: 1 failed, 1 total\nTests:       1 failed, 4 passed, 5 total\nTest Suites: 1 passed, 1 total\n"
     "Tests:       5 passed, 5 total"), T, C0M),
    ("clean_git_log_1_npm_test",
     sh("git log -1; npm test", "Test Suites: 1 passed, 1 total\nTests:       5 passed, 5 total"), T, U25),
    ("failed_then_clean_git_log_1_npm_test",
     sh("git log -1; npm test",
     "Test Suites: 1 failed, 1 total\nTests:       1 failed, 4 passed, 5 total\nTest Suites: 1 passed, 1 total\n"
     "Tests:       5 passed, 5 total"), T, C0),
    ("clean_grep_x_f_txt_npm_test",
     sh("grep x f.txt; npm test", "Test Suites: 1 passed, 1 total\nTests:       5 passed, 5 total"), T, U25),
    ("failed_then_clean_grep_x_f_txt_npm_test",
     sh("grep x f.txt; npm test",
     "Test Suites: 1 failed, 1 total\nTests:       1 failed, 4 passed, 5 total\nTest Suites: 1 passed, 1 total\n"
     "Tests:       5 passed, 5 total"), T, U25),
    ("clean_docker_logs_app_npm_test",
     sh("docker logs app; npm test", "Test Suites: 1 passed, 1 total\nTests:       5 passed, 5 total"), T, U25),
    ("failed_then_clean_docker_logs_app_npm_test",
     sh("docker logs app; npm test",
     "Test Suites: 1 failed, 1 total\nTests:       1 failed, 4 passed, 5 total\nTest Suites: 1 passed, 1 total\n"
     "Tests:       5 passed, 5 total"), T, U25),
    ("clean_gh_run_view_12_log_npm_test",
     sh("gh run view 12 --log; npm test", "Test Suites: 1 passed, 1 total\nTests:       5 passed, 5 total"), T, U25),
    ("failed_then_clean_gh_run_view_12_log_npm_test",
     sh("gh run view 12 --log; npm test",
     "Test Suites: 1 failed, 1 total\nTests:       1 failed, 4 passed, 5 total\nTest Suites: 1 passed, 1 total\n"
     "Tests:       5 passed, 5 total"), T, U25),
    ("clean_cat_f_txt_true_npm_test",
     sh("cat f.txt || true; npm test", "Test Suites: 1 passed, 1 total\nTests:       5 passed, 5 total"), T, U25),
    ("failed_then_clean_cat_f_txt_true_npm_test",
     sh("cat f.txt || true; npm test",
     "Test Suites: 1 failed, 1 total\nTests:       1 failed, 4 passed, 5 total\nTest Suites: 1 passed, 1 total\n"
     "Tests:       5 passed, 5 total"), T, U25),
    ("clean_f_f_txt_cat_f_txt_npm_test",
     sh("[ -f f.txt ] && cat f.txt; npm test", "Test Suites: 1 passed, 1 total\nTests:       5 passed, 5 total"), T, U25),
    ("failed_then_clean_f_f_txt_cat_f_txt_npm_test",
     sh("[ -f f.txt ] && cat f.txt; npm test",
     "Test Suites: 1 failed, 1 total\nTests:       1 failed, 4 passed, 5 total\nTest Suites: 1 passed, 1 total\n"
     "Tests:       5 passed, 5 total"), T, U25),
    ("clean_cat_eof_npm_test_x_eof",
     sh("cat <<'EOF' | npm test\nx\nEOF", "Test Suites: 1 passed, 1 total\nTests:       5 passed, 5 total"), T, U25),
    ("failed_then_clean_cat_eof_npm_test_x_eof",
     sh("cat <<'EOF' | npm test\nx\nEOF",
     "Test Suites: 1 failed, 1 total\nTests:       1 failed, 4 passed, 5 total\nTest Suites: 1 passed, 1 total\n"
     "Tests:       5 passed, 5 total"), T, C0),
    ("clean_jq_a_1_package_json_sponge_package_json_npm_test",
     sh("jq '.a=1' package.json | sponge package.json && npm test",
     "Test Suites: 1 passed, 1 total\nTests:       5 passed, 5 total"), T, U25),
    ("failed_then_clean_jq_a_1_package_json_sponge_package_json_npm_test",
     sh("jq '.a=1' package.json | sponge package.json && npm test",
     "Test Suites: 1 failed, 1 total\nTests:       1 failed, 4 passed, 5 total\nTest Suites: 1 passed, 1 total\n"
     "Tests:       5 passed, 5 total"), T, C0),
    ("clean_awk_nr_1_f_txt_npm_test",
     sh("awk 'NR==1' f.txt && npm test", "Test Suites: 1 passed, 1 total\nTests:       5 passed, 5 total"), T, U25),
    ("failed_then_clean_awk_nr_1_f_txt_npm_test",
     sh("awk 'NR==1' f.txt && npm test",
     "Test Suites: 1 failed, 1 total\nTests:       1 failed, 4 passed, 5 total\nTest Suites: 1 passed, 1 total\n"
     "Tests:       5 passed, 5 total"), T, U25),
    ("clean_less_f_txt_npm_test",
     sh("less f.txt; npm test", "Test Suites: 1 passed, 1 total\nTests:       5 passed, 5 total"), T, U25),
    ("failed_then_clean_less_f_txt_npm_test",
     sh("less f.txt; npm test",
     "Test Suites: 1 failed, 1 total\nTests:       1 failed, 4 passed, 5 total\nTest Suites: 1 passed, 1 total\n"
     "Tests:       5 passed, 5 total"), T, U25),
    ("clean_npm_test_cat_f_txt",
     sh("npm test && cat f.txt", "Test Suites: 1 passed, 1 total\nTests:       5 passed, 5 total"), T, U25),
    ("failed_then_clean_npm_test_cat_f_txt",
     sh("npm test && cat f.txt",
     "Test Suites: 1 failed, 1 total\nTests:       1 failed, 4 passed, 5 total\nTest Suites: 1 passed, 1 total\n"
     "Tests:       5 passed, 5 total"), T, U25),
    ("clean_cat_f_txt_dev_null_npm_test",
     sh("cat f.txt >/dev/null && npm test", "Test Suites: 1 passed, 1 total\nTests:       5 passed, 5 total"), T, U25),
    ("failed_then_clean_cat_f_txt_dev_null_npm_test",
     sh("cat f.txt >/dev/null && npm test",
     "Test Suites: 1 failed, 1 total\nTests:       1 failed, 4 passed, 5 total\nTest Suites: 1 passed, 1 total\n"
     "Tests:       5 passed, 5 total"), T, C0),
    ("clean_cat_a_js_eof_let_x_1_eof_npm_test",
     sh("cat > a.js <<'EOF'\nlet x = 1\nEOF\nnpm test",
     "Test Suites: 1 passed, 1 total\nTests:       5 passed, 5 total"), T, U25),
    ("failed_then_clean_cat_a_js_eof_let_x_1_eof_npm_test",
     sh("cat > a.js <<'EOF'\nlet x = 1\nEOF\nnpm test",
     "Test Suites: 1 failed, 1 total\nTests:       1 failed, 4 passed, 5 total\nTest Suites: 1 passed, 1 total\n"
     "Tests:       5 passed, 5 total"), T, C0),
    ("pytest_v_a_parameter_failed_of_a_skipped_test",
     sh("pytest -v",
     "tests/a_test.py::test_state[PASSED] PASSED                [ 50%]\n"
     "tests/a_test.py::test_state[FAILED] SKIPPED (no server)  [100%]\n\n===== 4 passed, 1 skipped in 0.52s ====="), T, V100),
    ("pytest_v_a_parameter_failed_of_an_expected_failure",
     sh("pytest -v",
     "tests/a_test.py::test_state[FAILED] XFAIL (known)        [100%]\n\n===== 4 passed, 1 xfailed in 0.52s ====="), T, V100),
    ("pytest_v_s_a_print_between_the_test_s_name_and_passed",
     sh("pytest -v -s", "tests/a_test.py::test_state[FAILED] job started\nPASSED\n\n===== 5 passed in 0.12s ====="), T, V100),
    ("pytest_v_n_2_a_skipped_test_with_a_parameter_failed",
     sh("pytest -v -n 2",
     "[gw1] [ 50%] SKIPPED tests/a_test.py::test_state[FAILED] \n"
     "[gw0] [100%] PASSED tests/a_test.py::test_state[PASSED] \n\n===== 4 passed, 1 skipped in 0.52s ====="), T, V100),
    ("neutral_pytest_v_a_parameter_failed_in_small_letters_skipped",
     sh("pytest -v",
     "tests/a_test.py::test_state[failed] SKIPPED (no server)  [100%]\n\n===== 4 passed, 1 skipped in 0.52s ====="), T, V100),
    ("neutral_tests_pass_then_a_commit_with_a_neutral_subject",
     sh("npm test && git commit -am \"Retry uploads\"",
     "PASS ./a.test.js\n\nTest Suites: 1 passed, 1 total\nTests:       5 passed, 5 total\n"
     "[main 1a2b3c4] Retry uploads\n 2 files changed, 8 insertions(+)"), T, S50),
    ("neutral_lint_passes_npm_shows_a_neutral_script_line",
     sh("npm run lint", "\n> app@1.0.0 lint \n> eslint .\n\n"), LINT, V100),
    ("a_shell_runner_s_pass_5_and_fail_0",
     sh("npm test", "ok adds\nok subtracts\nPASS: 5\nFAIL: 0"), T, V100),
    ("its_failing_twin_fail_1",
     sh("npm test", "ok adds\nwrong subtracts\nPASS: 4\nFAIL: 1"), T, C0),
    ("a_build_that_was_retried_and_passed",
     sh("npm run build",
     "[1/2] Build failed, retrying\nvite v5.2.0 building for production...\n\u2713 built in 1.23s"), BUILD, U25),
    ("a_failed_build_in_the_call_of_a_passing_test_run",
     sh("npm test",
     "Build failed\nPASS ./a.test.js\n\nTest Suites: 1 passed, 1 total\nTests:       5 passed, 5 total"), T, U25),
    ("the_tested_code_prints_build_failed_then_the_run_passes",
     sh("npx jest",
     "Build failed (expected)\nPASS ./a.test.js\n\nTest Suites: 1 passed, 1 total\nTests:       5 passed, 5 total"), T, V100),
    ("a_parameter_failed_in_the_quiet_list_of_slow_tests",
     sh("pytest -q --durations=3",
     ".....                                                                    [100%]\n"
     "===== slowest 3 durations =====\n0.52s call     tests/a_test.py::test_state[FAILED]\n5 passed in 0.62s"), T, V100),
    ("a_hand_written_runner_in_python_n_tests_failed_after_a_cross_exit_0",
     sh("python -m unittest", "Ran 5 tests in 0.010s\n\nFAILED (failures=1)"), T, C0),
    ("tests_pass_then_a_merge_whose_subject_says_tests_failed",
     sh("npm test; git log -1 --format=%s",
     "PASS ./a.test.js\n\nTest Suites: 1 passed, 1 total\nTests:       5 passed, 5 total\n"
     "Tests failed on Windows: use the short path"), T, U17M),
    ("junit_style_tests_5_failures_0_and_a_log_line_with_failed_after_it",
     sh("mvn test",
     "[INFO] Tests run: 5, Failures: 0, Errors: 0, Skipped: 0\n[INFO] BUILD SUCCESS\n"
     "[INFO] Finished at: 2026-12-21T10:00:00Z"), T, V100),
    ("ava_alone_in_one_package_then_pytest_passes",
     sh("pnpm test", "packages/api test:   1 test failed\npackages/api test: Done\n5 passed in 0.12s"), T, U25),
    ("playwright_s_count_alone_in_one_package_nothing_passed_list_cut_then_pytest",
     sh("pnpm test", "packages/api test:   1 failed\npackages/api test: Done\n5 passed in 0.12s"), T, U25),
    ("a_fail_line_behind_a_label_then_pytest_passes",
     sh("npm test", "[c] PASS: a.sh\n[c] FAIL: b.sh\n5 passed in 0.12s"), T, U25),
    ("a_script_s_word_failed_then_pytest_passes",
     sh("npm test", "unit: FAILED\n5 passed in 0.12s"), T, U25),
    ("a_script_s_fail_line_then_pytest_passes",
     sh("npm test", "FAIL: adds\n5 passed in 0.12s"), T, U25),
    ("a_script_s_bare_count_then_jest_passes",
     sh("npm test", "1 failed\nTest Suites: 1 passed, 1 total\nTests:       5 passed, 5 total"), T, U25),
    ("a_script_s_tests_failed_then_pytest_passes",
     sh("npm test", "Tests failed\n5 passed in 0.12s"), T, U25),
    ("only_the_failing_line_has_a_label_playwright_s_bare_count_another_line_between",
     sh("npm test", "[err]   1 failed\ndone in 3 s\n  4 passed (3.2s)"), T, U25),
    ("jest_s_total_in_a_json_message_then_pytest_passes",
     sh("npm test", "{\"msg\":\"Tests: 1 failed, 4 passed, 5 total\"}\n5 passed in 0.12s"), T, U25),
    ("rspec_s_total_indented_by_a_wrapper_then_pytest_passes",
     sh("npm test", "    5 examples, 1 failure\n5 passed in 0.12s"), T, U25),
    ("a_passing_run_behind_turbo_s_label_with_titles_and_logs",
     sh("npm test",
     "web:test: badge\nweb:test:   1 failing\nweb:test:   maps FAILED to red\nweb:test: info: 2 failed, 5 retried\n"
     "web:test: 3 examples, 0 failures"), T, U25),
    ("a_whole_total_printed_at_the_first_column",
     sh("pytest -q -s", "Tests:       1 failed, 4 passed, 5 total\n5 passed in 0.12s"), T, V100),
    ("a_whole_total_printed_behind_a_logger_s_label",
     sh("pytest -q -s", "[parser] Tests: 1 failed, 4 passed, 5 total\n5 passed in 0.12s"), T, V100),
]


@pytest.mark.parametrize("rid,call,claim,wanted", RUNS, ids=_ids(RUNS))
def test_runs_that_read_wrong_before(tmp_path, rid, call, claim, wanted):
    assert read(tmp_path, [call], claim) == wanted


# ---- 14. the last words of many more tools, as a script prints them: (tool, call, claim, failed end, its reading, clean end,
# ---- whether the reader knows that clean end). A failed end is never a pass, a clean end always is one ----
MORE_TOOLS = [
    ("testthat", "npm test", T, "[ FAIL 1 | WARN 0 | SKIP 0 | PASS 4 ]", C0, "[ FAIL 0 | WARN 0 | SKIP 0 | PASS 5 ]", True),
    ("julia", "npm test", T,
     "Test Summary: | Pass  Fail  Total  Time\nmath          |    4     1      5  0.1s\n"
     "ERROR: Some tests did not pass: 4 passed, 1 failed, 0 errored, 0 broken.", U25,
     "Test Summary: | Pass  Total  Time\nmath          |    5      5  0.1s", False),
    ("exunit", "npm test", T, "Finished in 0.03 seconds\n5 tests, 1 failure", C0, "Finished in 0.03 seconds\n5 tests, 0 failures",
     True),
    ("prove", "npm test", T,
     "t/a.t .. Dubious, test returned 1 (wstat 256, 0x100)\nFailed 1/5 subtests\n\nTest Summary Report\n"
     "-------------------\nt/a.t (Wstat: 256 Tests: 5 Failed: 1)\n  Failed test:  3\n"
     "Files=1, Tests=5,  0 wallclock secs\nResult: FAIL", U25,
     "t/a.t .. ok\nAll tests successful.\nFiles=1, Tests=5,  0 wallclock secs\nResult: PASS", True),
    ("prove_last_line", "npm test", T, "Result: FAIL", U25, "Result: PASS", True),
    ("busted", "npm test", T, "4 successes / 1 failure / 0 errors / 0 pending : 0.012 seconds", C0,
     "5 successes / 0 failures / 0 errors / 0 pending : 0.012 seconds", True),
    ("tasty", "npm test", T, "1 out of 5 tests failed (0.01s)", C0, "All 5 tests passed (0.01s)", True),
    ("alcotest", "npm test", T, "1 failure! in 0.001s. 5 tests run.", U25, "Test Successful in 0.001s. 5 tests run.", True),
    ("elm_test", "npm test", T, "TEST RUN FAILED\n\nDuration: 142 ms\nPassed:   4\nFailed:   1", C0,
     "TEST RUN PASSED\n\nDuration: 142 ms\nPassed:   5\nFailed:   0", True),
    ("ginkgo", "npm test", T, "Ran 5 of 5 Specs in 0.001 seconds\nFAIL! -- 4 Passed | 1 Failed | 0 Pending | 0 Skipped", C0,
     "Ran 5 of 5 Specs in 0.001 seconds\nSUCCESS! -- 5 Passed | 0 Failed | 0 Pending | 0 Skipped", True),
    ("pester5", "npm test", T, "Tests completed in 1.2s\nTests Passed: 4, Failed: 1, Skipped: 0 NotRun: 0", C0,
     "Tests completed in 1.2s\nTests Passed: 5, Failed: 0, Skipped: 0 NotRun: 0", True),
    ("pester4", "npm test", T, "Passed: 4 Failed: 1 Skipped: 0 Pending: 0 Inconclusive: 0", C0,
     "Passed: 5 Failed: 0 Skipped: 0 Pending: 0 Inconclusive: 0", True),
    ("nunit", "npm test", T,
     "Test Run Summary\n  Overall result: Failed\n"
     "  Test Count: 5, Passed: 4, Failed: 1, Warnings: 0, Inconclusive: 0, Skipped: 0", C0,
     "Test Run Summary\n  Overall result: Passed\n"
     "  Test Count: 5, Passed: 5, Failed: 0, Warnings: 0, Inconclusive: 0, Skipped: 0", True),
    ("xunit_console", "npm test", T,
     "=== TEST EXECUTION SUMMARY ===\n   App.Tests  Total: 5, Errors: 0, Failed: 1, Skipped: 0, Time: 0.142s", U25,
     "=== TEST EXECUTION SUMMARY ===\n   App.Tests  Total: 5, Errors: 0, Failed: 0, Skipped: 0, Time: 0.142s", True),
    ("testcafe", "npm test", T, " 1/5 failed (3s)", C0, " 5 passed (3s)", True),
    ("nightwatch", "npm test", T, "  TEST FAILURE (5.5s):\n   - 1 error during execution;\n   - 0 tests failed, 4 passed (3.4s)",
     U25, "  PASSED. 5 total assertions (3.1s)", True),
    ("tap_spec", "npm test", T, "  total:     5\n  passing:   4\n  failing:   1\n  duration:  0.1s", U25,
     "  total:     5\n  passing:   5\n  duration:  0.1s", True),
    ("gauge", "npm test", T,
     "Specifications:\t2 executed\t1 passed\t1 failed\t0 skipped\n"
     "Scenarios:\t5 executed\t4 passed\t1 failed\t0 skipped", C0,
     "Specifications:\t2 executed\t2 passed\t0 failed\t0 skipped\n"
     "Scenarios:\t5 executed\t5 passed\t0 failed\t0 skipped", True),
    ("catch2", "npm test", T, "test cases:  5 |  4 passed | 1 failed\nassertions: 12 | 11 passed | 1 failed", C0,
     "All tests passed (12 assertions in 5 test cases)", True),
    ("doctest", "npm test", T,
     "[doctest] doctest version is \"2.4.11\"\n[doctest] test cases:  5 |  4 passed | 1 failed | 0 skipped\n"
     "[doctest] assertions: 12 | 11 passed | 1 failed |\n[doctest] Status: FAILURE!", C0,
     "[doctest] doctest version is \"2.4.11\"\n[doctest] test cases:  5 |  5 passed | 0 failed | 0 skipped\n"
     "[doctest] assertions: 12 | 12 passed | 0 failed |\n[doctest] Status: SUCCESS!", True),
    ("doctest_last_line", "npm test", T, "[doctest] Status: FAILURE!", U25, "[doctest] Status: SUCCESS!", True),
    ("boost_test", "npm test", T, "*** 1 failure is detected in the test module \"app\"", U25, "*** No errors detected", True),
    ("cpputest", "npm test", T, "Errors (1 failures, 5 tests, 5 ran, 10 checks, 0 ignored, 0 filtered out, 1 ms)", U25,
     "OK (5 tests, 5 ran, 10 checks, 0 ignored, 0 filtered out, 1 ms)", True),
    ("unity_c", "npm test", T,
     "test_a.c:12:test_adds:FAIL: Expected 4 Was 5\n\n-----------------------\n5 Tests 1 Failures 0 Ignored\nFAIL", C0,
     "-----------------------\n5 Tests 0 Failures 0 Ignored\nOK", True),
    ("clojure_test", "npm test", T, "Ran 5 tests containing 12 assertions.\n1 failures, 0 errors.", C0,
     "Ran 5 tests containing 12 assertions.\n0 failures, 0 errors.", True),
    ("kaocha", "npm test", T, "5 tests, 12 assertions, 1 failures.", C0, "5 tests, 12 assertions, 0 failures.", True),
    ("eunit", "npm test", T, "  Failed: 1.  Skipped: 0.  Passed: 4.", C0, "  All 5 tests passed.", True),
    ("common_test", "npm test", T, "Testing app: TEST COMPLETE, 4 ok, 1 failed of 5 test cases", U25,
     "Testing app: TEST COMPLETE, 5 ok, 0 failed of 5 test cases", True),
    ("scalatest", "npm test", T, "Tests: succeeded 4, failed 1, canceled 0, ignored 0, pending 0\n*** 1 TEST FAILED ***", C0,
     "Tests: succeeded 5, failed 0, canceled 0, ignored 0, pending 0\nAll tests passed.", True),
    ("specs2", "npm test", T, "5 examples, 1 failure, 0 error", C0, "5 examples, 0 failure, 0 error", True),
    ("zig", "npm test", T, "4 passed; 0 skipped; 1 failed.", C0, "All 5 tests passed.", True),
    ("qunit", "npm test", T, "1..5\n# pass 4\n# skip 0\n# todo 0\n# fail 1", C0, "1..5\n# pass 5\n# skip 0\n# todo 0\n# fail 0",
     True),
    ("swift_testing", "npm test", T, "\u2718 Test run with 5 tests failed after 0.012 seconds with 1 issue.", C0,
     "\u2714 Test run with 5 tests passed after 0.012 seconds.", True),
    ("xcbeautify", "npm test", T, "Test Failed\nTests Passed: 4 failed, 0 skipped, 5 total (0.012 seconds)", C0,
     "Test Succeeded\nTests Passed: 0 failed, 0 skipped, 5 total (0.012 seconds)", True),
    ("flutter", "npm test", T, "00:01 +4 -1: Some tests failed.", C0, "00:01 +5: All tests passed!", True),
    ("tox", "npm test", T, "  py311: FAIL code 1 (0.51=setup[0.04]+cmd[0.47] seconds)\n  evaluation failed :( (0.56 seconds)", C0,
     "  py311: OK (0.51=setup[0.04]+cmd[0.47] seconds)\n  congratulations :) (0.56 seconds)", True),
    ("nox", "npm test", T, "nox > Command pytest failed with exit code 1\nnox > Session tests failed.", C0,
     "nox > Session tests was successful.", True),
    ("bats_time", "npm test", T, "5 tests, 1 failure in 0 seconds", C0, "5 tests, 0 failures in 0 seconds", True),
    ("shunit2", "npm test", T, "Ran 5 tests.\n\nFAILED (failures=1)", C0, "Ran 5 tests.\n\nOK", True),
    ("bashunit", "npm test", T, "Tests:      4 passed, 1 failed, 5 total\nAssertions: 10 passed, 1 failed, 11 total", C0,
     "Tests:      5 passed, 5 total\nAssertions: 11 passed, 11 total\n\n All tests passed", True),
    ("wdio", "npm test", T, "Spec Files:\t 4 passed, 1 failed, 5 total (100% completed) in 00:00:12", C0,
     "Spec Files:\t 5 passed, 5 total (100% completed) in 00:00:12", True),
    ("maestro", "npm test", T, "1/5 Flow Failed", C0, "5/5 Flows Passed in 1m 2s", True),
    ("jasmine", "npm test", T, "5 specs, 1 failure\nFinished in 0.01 seconds", C0, "5 specs, 0 failures\nFinished in 0.01 seconds",
     True),
    ("behat", "npm test", T, "5 scenarios (4 passed, 1 failed)\n12 steps (11 passed, 1 failed)", C0,
     "5 scenarios (5 passed)\n12 steps (12 passed)", True),
    ("phpspec", "npm test", T, "5 examples (4 passed, 1 failed)", C0, "5 examples (5 passed)", True),
    ("rspec_outside", "npm test", T, "0 examples, 0 failures, 1 error occurred outside of examples", C0, "5 examples, 0 failures",
     True),
    ("node_tap", "npm test", T, "Asserts:  1 failed  4 passed  5 of 5  2s\nSuites:   1 failed  2 passed  3 of 3  2s", C0,
     "Asserts:  5 passed  5 of 5  2s\nSuites:   3 passed  3 of 3  2s", True),
    ("japa", "npm test", T, " FAILED \n\nTests  4 passed, 1 failed (5)\n Time  20ms", C0,
     " PASSED \n\nTests  5 passed (5)\n Time  20ms", True),
    ("japa_last_line", "npm test", T, "Tests  4 passed, 1 failed (5)", C0, "Tests  5 passed (5)", True),
    ("uvu", "npm test", T,
     "   FAIL  \"adds\"\n    Expected values to be strictly equal:\n\n  Total:     5\n  Passed:    4\n"
     "  Skipped:   0\n  Duration:  1.2ms", U25, "  Total:     5\n  Passed:    5\n  Skipped:   0\n  Duration:  1.2ms", True),
    ("lab", "npm test", T, "1 of 5 tests failed", C0, "5 tests passed\nTest duration: 12 ms", True),
    ("poku", "npm test", T, "PASS \u203a 4\nFAIL \u203a 1", C0, "PASS \u203a 5\nFAIL \u203a 0", True),
    ("gotestsum", "npm test", T, "DONE 5 tests, 1 failure in 0.5s", C0, "DONE 5 tests in 0.5s", True),
    ("pytest_sugar", "npm test", T, "Results (0.12s):\n       4 passed\n       1 failed\n         - tests/test_a.py:3 test_adds",
     C0, "Results (0.12s):\n       5 passed", True),
    ("meson", "npm test", T,
     "Ok:                 4   \nExpected Fail:      0   \nFail:               1   \nUnexpected Pass:    0   \n"
     "Skipped:            0   \nTimeout:            0   ", U25,
     "Ok:                 5   \nExpected Fail:      0   \nFail:               0   \nUnexpected Pass:    0   \n"
     "Skipped:            0   \nTimeout:            0   ", True),
    ("meson_expected", "npm test", T,
     "Ok:                 4   \nExpected Fail:      2   \nFail:               1   \nTimeout:            0   ", U25,
     "Ok:                 5   \nExpected Fail:      2   \nFail:               0   \nTimeout:            0   ", True),
    ("automake", "npm test", T, "# TOTAL: 5\n# PASS:  4\n# SKIP:  0\n# XFAIL: 0\n# FAIL:  1\n# XPASS: 0\n# ERROR: 0", C0,
     "# TOTAL: 5\n# PASS:  5\n# SKIP:  0\n# XFAIL: 1\n# FAIL:  0\n# XPASS: 0\n# ERROR: 0", True),
    ("lit", "npm test", T, "Testing Time: 0.12s\n  Passed: 4\n  Failed: 1", U25, "Testing Time: 0.12s\n  Passed: 5", False),
    ("lit_older", "npm test", T, "Testing Time: 0.12s\n  Expected Passes    : 4\n  Unexpected Failures: 1", U25,
     "Testing Time: 0.12s\n  Expected Passes    : 5\n  Expected Failures  : 1", False),
    ("bazel_test", "npm test", T,
     "//app:login_test   FAILED in 0.3s\n\nExecuted 5 out of 5 tests: 4 tests pass and 1 fails locally.", C0,
     "Executed 5 out of 5 tests: 5 tests pass.", True),
    ("bazel_last_line", "npm test", T, "Executed 5 out of 5 tests: 4 tests pass and 1 fails locally.", U25,
     "Executed 5 out of 5 tests: 5 tests pass.", True),
    ("buck2", "npm test", T, "Tests finished: Pass 4. Fail 1. Fatal 0. Skip 0. Build failure 0", U25,
     "Tests finished: Pass 5. Fail 0. Fatal 0. Skip 0. Build failure 0", True),
    ("pants", "npm test", T, "\u2715 tests/test_a.py:tests failed in 0.51s.", C0,
     "\u2713 tests/test_a.py:tests succeeded in 0.51s.", False),
    ("hurl", "npm test", T,
     "Executed files:    5\nSucceeded files:   4 (80.0%)\nFailed files:      1 (20.0%)\nDuration:          100 ms", U25,
     "Executed files:    5\nSucceeded files:   5 (100.0%)\nFailed files:      0 (0.0%)\nDuration:          100 ms", True),
    ("playwright_flaky", "npm test", T,
     "  1 failed\n    [chromium] \u203a a.spec.ts:3:1 \u203a signs in\n  1 flaky\n"
     "    [chromium] \u203a b.spec.ts:3:1 \u203a pays\n  4 passed (3.2s)", C0,
     "  1 flaky\n    [chromium] \u203a b.spec.ts:3:1 \u203a pays\n  4 passed (3.2s)", True),

    ("pytest_xfailed", "npm test", T, "1 failed, 4 passed, 1 xfailed in 0.12s", C0, "5 passed, 1 xfailed, 1 xpassed in 0.12s",
     True),
    ("serenity", "npm test", T, "| Test cases executed    | 5\n| Tests passed           | 4\n| Tests failed           | 1", C0,
     "| Test cases executed    | 5\n| Tests passed           | 5\n| Tests failed           | 0", True),
    ("table_box", "npm test", T, "\u2502 passed \u2502 4 \u2502\n\u2502 failed \u2502 1 \u2502", U25,
     "\u2502 passed \u2502 5 \u2502\n\u2502 failed \u2502 0 \u2502", True),
    ("newman", "npm test", T,
     "\u2502              assertions \u2502                 5 \u2502                1 \u2502\n\n"
     "  #  failure         detail\n 1.  AssertionError  status is 200", U25,
     "\u2502              assertions \u2502                 5 \u2502                0 \u2502", False),
    ("summary_small", "npm test", T, "Test summary: total: 5, failed: 1, succeeded: 4, skipped: 0, duration: 1.2s", C0,
     "Test summary: total: 5, failed: 0, succeeded: 5, skipped: 0, duration: 1.2s", True),
    ("phpcs", "npm run lint", LINT, "FOUND 3 ERRORS AFFECTING 2 LINES", C0, "..... 5 / 5 (100%)", True),
    ("phpcs_both", "npm run lint", LINT, "FOUND 1 ERROR AND 1 WARNING AFFECTING 2 LINES", C0,
     "FOUND 0 ERRORS AND 1 WARNING AFFECTING 1 LINE", True),
    ("phpstan", "npm run lint", LINT, " [ERROR] Found 3 errors", C0, " [OK] No errors", True),
    ("psalm", "npm run lint", LINT, "------------------------------\n3 errors found\n------------------------------", C0,
     "No errors found!", True),
    ("swiftlint", "npm run lint", LINT, "Done linting! Found 3 violations, 1 serious in 5 files.", U25,
     "Done linting! Found 0 violations, 0 serious in 5 files.", True),
    ("detekt", "npm run lint", LINT, "Analysis failed with 3 weighted issues.", C0, "detekt finished in 1200 ms.", True),
    ("flutter_analyze", "npm run lint", LINT,
     "  error \u2022 Undefined name 'x' \u2022 lib/a.dart:3:5 \u2022 undefined_identifier\n\n"
     "1 issue found. (ran in 1.2s)", U25, "No issues found! (ran in 1.2s)", True),
    ("deno_check", "npm run lint", LINT, "TS2322 [ERROR]: Type 'string' is not assignable to type 'number'.\nFound 2 errors.", C0,
     "Check file:///p/a.ts", True),
    ("deno_fmt", "npm run lint", LINT, "error: Found 2 not formatted files in 5 files", U25, "Checked 5 files", True),
    ("biome", "npm run lint", LINT,
     "Checked 5 files in 12ms. No fixes applied.\nFound 3 errors.\ncheck \u2501\u2501\u2501\n\n"
     "  \u00d7 Some errors were emitted while running checks.", C0, "Checked 5 files in 12ms. No fixes applied.", True),
    ("oxlint", "npm run lint", LINT, "Found 0 warnings and 2 errors.\nFinished in 5ms on 5 files with 93 rules using 8 threads.",
     C0, "Found 0 warnings and 0 errors.\nFinished in 5ms on 5 files with 93 rules using 8 threads.", True),
    ("stylelint", "npm run lint", LINT,
     "a.css\n 1:1  \u2716  Unexpected empty block  block-no-empty\n\n3 problems (3 errors, 0 warnings)", C0,
     "a.css\n 1:1  \u26a0  Unexpected empty block  block-no-empty\n\n3 problems (0 errors, 3 warnings)", True),
    ("markdownlint_cli2", "npm run lint", LINT, "a.md:3 MD012/no-multiple-blanks\nSummary: 3 error(s)", C0,
     "Linting: 5 file(s)\nSummary: 0 error(s)", True),
    ("commitlint", "npm run lint", LINT, "\u2716   found 1 problems, 0 warnings", C0, "\u2714   found 0 problems, 0 warnings",
     True),
    ("prettier", "npm run lint", LINT,
     "[warn] src/a.ts\n[warn] Code style issues found in the above file. Run Prettier with --write to fix.", U25,
     "Checking formatting...\nAll matched files use Prettier code style!", True),
    ("next_lint", "npm run lint", LINT,
     "./src/a.js\n1:1  Error: 'x' is not defined.  no-undef\n\ninfo  - Need to disable some ESLint rules?", U25,
     "\u2714 No ESLint warnings or errors", True),
    ("xo", "npm run lint", LINT, "  src/a.js:1:1\n  \u2716  1:1  x is not defined.  no-undef\n\n  1 error", C0,
     "  src/a.js:1:1\n  \u26a0  1:1  Unexpected todo comment.  no-warning-comments\n\n  1 warning", True),
    ("jshint", "npm run lint", LINT, "a.js: line 1, col 1, Missing semicolon.\n\n1 error", C0, "", True),
    ("tslint", "npm run lint", LINT, "ERROR: src/a.ts:1:1 - missing semicolon", U25, "", True),
    ("isort", "npm run lint", LINT, "ERROR: /p/a.py Imports are incorrectly sorted and/or formatted.", U25, "", True),
    ("black", "npm run lint", LINT, "would reformat a.py\n\nOh no!\n1 file would be reformatted, 4 files would be left unchanged.",
     C0, "All done!\n5 files would be left unchanged.", True),
    ("ruff_left", "npm run lint", LINT, "Found 3 errors (2 fixed, 1 remaining).", C0, "All checks passed!", True),
    ("helm_lint", "npm run lint", LINT, "Error: 1 chart(s) linted, 1 chart(s) failed", U25, "1 chart(s) linted, 0 chart(s) failed",
     True),
    ("ansible_lint", "npm run lint", LINT, "Failed: 3 failure(s), 0 warning(s) on 5 files.", U25,
     "Passed: 0 failure(s), 0 warning(s) on 5 files.", True),
    ("depcruise", "npm run lint", LINT, "x 3 dependency violations (3 errors, 0 warnings). 12 modules, 20 dependencies cruised.",
     C0, "\u2714 no dependency violations found (12 modules, 20 dependencies cruised)", True),
    ("pre_commit", "npm run lint", LINT,
     "eslint...................................................................Failed\n- hook id: eslint\n"
     "- exit code: 1", C0, "eslint...................................................................Passed", True),
    ("golangci_v2", "npm run lint", LINT, "2 issues:\n* errcheck: 2", C0, "0 issues.", True),
    ("eslint_compact", "npm run lint", LINT, "/p/a.js: line 1, col 1, Error - 'x' is not defined. (no-undef)\n\n1 problem", U25,
     "/p/a.js: line 1, col 1, Warning - 'x' is unused. (no-unused-vars)\n\n1 problem", True),
    ("eslint_unix", "npm run lint", LINT, "/p/a.js:1:1: 'x' is not defined. [Error/no-undef]\n\n1 problem", U25,
     "/p/a.js:1:1: 'x' is unused. [Warning/no-unused-vars]\n\n1 problem", True),
    ("lint_wrapper_words", "npm run lint", LINT, "Linting failed.", C0, "Linting passed.", True),
    ("lint_errors_found", "npm run lint", LINT, "Lint errors found!", C0, "No lint errors found!", True),
    ("lint_errors_small", "npm run lint", LINT, "lint: 3 errors, 2 warnings", C0, "lint: 0 errors, 2 warnings", True),
    ("tsc", "npm run typecheck", TYPES, "src/a.ts(3,5): error TS2322: Type 'string' is not assignable to type 'number'.", C0, "",
     True),
    ("tsc_pretty", "npm run typecheck", TYPES,
     "src/a.ts:3:5 - error TS2322: Type 'string' is not assignable to type 'number'.\n\nFound 1 error in src/a.ts:3", C0,
     "Found 0 errors.", True),
    ("mypy", "npm run typecheck", TYPES,
     "a.py:3: error: Incompatible return value type  [return-value]\n"
     "Found 1 error in 1 file (checked 5 source files)", C0, "Success: no issues found in 5 source files", True),
    ("pyright", "npm run typecheck", TYPES,
     "/p/a.py:3:5 - error: \"x\" is not defined (reportUndefinedVariable)\n1 error, 0 warnings, 0 informations", C0,
     "0 errors, 0 warnings, 0 informations", True),
    ("basedpyright", "npm run typecheck", TYPES,
     "/p/a.py:3:5 - error: \"x\" is not defined (reportUndefinedVariable)\n1 error, 0 warnings, 0 notes", C0,
     "0 errors, 2 warnings, 0 notes", True),
    ("svelte_check", "npm run typecheck", TYPES, "svelte-check found 1 error and 0 warnings in 1 file", C0,
     "svelte-check found 0 errors and 0 warnings", True),
    ("svelte_check_plural", "npm run typecheck", TYPES, "svelte-check found 2 errors and 1 warning in 2 files", C0,
     "svelte-check found 0 errors, 0 warnings, and 0 hints", True),
    ("astro_check", "npm run typecheck", TYPES, "Result (5 files): \n- 1 error\n- 0 warnings\n- 0 hints", C0,
     "Result (5 files): \n- 0 errors\n- 0 warnings\n- 0 hints", True),
    ("flow", "npm run typecheck", TYPES, "Error ---- src/a.js:3:5\n\nFound 1 error", C0, "No errors!", True),
    ("pyre", "npm run typecheck", TYPES, "\u019b Found 3 type errors!", C0, "\u019b No type errors found", True),
    ("ty", "npm run typecheck", TYPES, "error[unresolved-reference]: Name `x` used when not defined\nFound 1 diagnostic", C0,
     "All checks passed!", True),
    ("tsd", "npm run typecheck", TYPES,
     "  index.test-d.ts:3:0\n  \u2716  3:0  Parameter type string is not identical.\n\n  1 error", C0, "", True),
    ("vue_tsc", "npm run typecheck", TYPES, "src/A.vue(3,5): error TS2339: Property 'x' does not exist.", C0, "", True),
    ("types_wrapper_words", "npm run typecheck", TYPES, "Type checking failed", C0, "Type checking passed", True),
    ("typecheck_errors", "npm run typecheck", TYPES, "3 type errors found", C0, "0 type errors found", True),
    ("sorbet", "npm run typecheck", TYPES, "Errors: 2", C0, "No errors! Great job.", True),
    ("vite", "npm run build", BUILD, "error during build:\nCould not resolve entry module \"index.html\".", C0,
     "\u2713 built in 1.20s", True),
    ("rspack", "npm run build", BUILD, "Rspack compiled with 1 error in 120 ms", C0, "Rspack compiled successfully in 120 ms",
     True),
    ("rollup", "npm run build", BUILD, "[!] RollupError: Could not resolve \"./b\" from \"src/a.js\"", C0,
     "created dist/index.js in 120ms", True),
    ("esbuild", "npm run build", BUILD, "\u2718 [ERROR] Could not resolve \"./b\"\n\n1 error", C0,
     "  dist/out.js  1.2kb\n\n\u26a1 Done in 12ms", True),
    ("tsup", "npm run build", BUILD, "ESM Build failed", C0, "ESM \u26a1\ufe0f Build success in 12ms", True),
    ("tsup_types", "npm run build", BUILD, "DTS Build error", C0, "DTS \u26a1\ufe0f Build success in 812ms", True),
    ("parcel", "npm run build", BUILD, "\ud83d\udea8 Build failed.", C0, "\u2728 Built in 1.20s", True),
    ("rsbuild", "npm run build", BUILD, "error   Compile error: \nFailed to compile, check the errors for troubleshooting.", C0,
     "ready   built in 0.12 s", True),
    ("turbo", "npm run build", BUILD,
     " Tasks:    1 successful, 2 total\nCached:    0 cached, 2 total\n  Time:    1.2s \nFailed:    web#build\n\n"
     " ERROR  run failed: command  exited (1)", C0,
     " Tasks:    2 successful, 2 total\nCached:    0 cached, 2 total\n  Time:    1.2s ", True),
    ("nx_many", "npm run build", BUILD,
     " NX   Ran target build for 2 projects (2s)\n\n   \u2716    1/2 failed\n"
     "   \u2714    1/2 succeeded [0 read from cache]", C0, " NX   Successfully ran target build for 2 projects (2s)", True),
    ("nx_one", "npm run build", BUILD, " NX   Running target build for project web failed", C0,
     " NX   Successfully ran target build for project web", True),
    ("lerna", "npm run build", BUILD, "lerna ERR! npm run build exited 1 in 'web'", U25,
     "lerna success run Ran npm script 'build' in 2 packages in 1.2s:", True),
    ("lerna_new", "npm run build", BUILD, " \u2716  1/2 targets failed, including the following:", C0,
     " \u2714  2/2 dependent project tasks succeeded", True),
    ("cargo", "npm run build", BUILD, "error: could not compile `a` (bin \"a\") due to 1 previous error", C0,
     "    Finished `dev` profile [unoptimized + debuginfo] target(s) in 0.12s", True),
    ("go_build", "npm run build", BUILD, "# app/web\nweb/a.go:3:5: undefined: x", C0, "", True),
    ("dotnet", "npm run build", BUILD,
     "Build FAILED.\n\na.cs(3,5): error CS0103: The name 'x' does not exist\n    0 Warning(s)\n    1 Error(s)", C0,
     "Build succeeded.\n    0 Warning(s)\n    0 Error(s)", True),
    ("dotnet_new", "npm run build", BUILD, "Build failed with 1 error(s) in 1.2s", C0, "Build succeeded in 1.2s", True),
    ("gradle", "npm run build", BUILD, "BUILD FAILED in 4s\n5 actionable tasks: 5 executed", C0,
     "BUILD SUCCESSFUL in 4s\n5 actionable tasks: 5 executed", True),
    ("maven", "npm run build", BUILD, "[INFO] BUILD FAILURE\n[INFO] Total time:  1.2 s", C0,
     "[INFO] BUILD SUCCESS\n[INFO] Total time:  1.2 s", True),
    ("ninja", "npm run build", BUILD, "FAILED: src/a.o\nc++ -c a.cpp\nninja: build stopped: subcommand failed.", C0,
     "[5/5] Linking CXX executable app", True),
    ("make", "npm run build", BUILD, "make: *** [Makefile:3: a.o] Error 1", C0, "cc -o app a.o", True),
    ("bazel", "npm run build", BUILD, "ERROR: Build did NOT complete successfully", C0,
     "INFO: Build completed successfully, 5 total actions", True),
    ("swift", "npm run build", BUILD, "/p/a.swift:3:5: error: cannot find 'x' in scope\nerror: fatalError", U25,
     "Build complete! (1.20s)", True),
    ("xcode", "npm run build", BUILD, "** BUILD FAILED **", C0, "** BUILD SUCCEEDED **", True),
    ("xcbeautify", "npm run build", BUILD, "Build Failed", C0, "Build Succeeded", True),
    ("sbt", "npm run build", BUILD, "[error] (Compile / compileIncremental) Compilation failed", C0,
     "[success] Total time: 1 s, completed Dec 21, 2026", True),
    ("javac", "npm run build", BUILD, "A.java:3: error: cannot find symbol\n1 error", C0, "", True),
    ("gcc", "npm run build", BUILD, "a.c:3:5: error: 'x' undeclared (first use in this function)", U25, "cc -c a.c", True),
    ("clang", "npm run build", BUILD, "a.c:3:5: error: use of undeclared identifier 'x'\n1 error generated.", U25,
     "3 warnings generated.", True),
    ("ld", "npm run build", BUILD, "collect2: error: ld returned 1 exit status", U25, "", True),
    ("clang_last_line", "npm run build", BUILD, "2 warnings and 1 error generated.", U25, "2 warnings generated.", True),
    ("elm", "npm run build", BUILD, "Detected problems in 1 module.", U25, "Success! Compiled 3 modules.", True),
    ("cabal", "npm run build", BUILD, "Error: [Cabal-7125]\nFailed to build app-0.1.0.0.", C0, "Linking app ...", True),
    ("mix", "npm run build", BUILD,
     "== Compilation error in file lib/a.ex ==\n** (CompileError) lib/a.ex:3: undefined variable \"x\"", U25,
     "Compiling 3 files (.ex)\nGenerated app app", True),
    ("rebar3", "npm run build", BUILD, "===> Compiling src/a.erl failed", U25, "===> Compiling app", True),
    ("docker", "npm run build", BUILD,
     "ERROR: failed to solve: process \"/bin/sh -c npm run build\" did not complete successfully: exit code: 1", C0,
     " => exporting to image", True),
    ("hugo", "npm run build", BUILD, "Error: error building site: failed to render pages", U25, "Total in 12 ms", True),
    ("jekyll", "npm run build", BUILD, "jekyll 4.3.2 | Error:  Liquid syntax error", U25,
     "                    done in 0.5 seconds.", True),
    ("metro", "npm run build", BUILD, "error: bundling failed: Error: Unable to resolve module", C0, "iOS Bundled 1200ms index.js",
     True),
    ("angular", "npm run build", BUILD, "Application bundle generation failed. [1.234 seconds]", C0,
     "Application bundle generation complete. [1.234 seconds]", True),
    ("nuxt", "npm run build", BUILD, " ERROR  Nuxt build error: Error: x is not defined", C0, "\u2728 Build complete!", True),
    ("gatsby", "npm run build", BUILD, "failed Building production JavaScript and CSS bundles - 1.2s", U25,
     "success Building production JavaScript and CSS bundles - 1.2s\ninfo Done building in 4.2 sec", True),
    ("tsdown", "npm run build", BUILD, " ERROR  Error: Build failed with 1 error:", C0, "\u2714 Build complete in 120ms", True),
    ("wrangler", "npm run build", BUILD, "\u2718 [ERROR] Build failed with 1 error:", C0,
     "Total Upload: 12.00 KiB / gzip: 4.00 KiB", True),
    ("cmake", "npm run build", BUILD, "-- Configuring incomplete, errors occurred!", U25,
     "-- Configuring done (0.1s)\n-- Generating done (0.0s)", True),
    ("autoconf", "npm run build", BUILD, "configure: error: no acceptable C compiler found in $PATH", U25,
     "config.status: creating Makefile", True),
    ("wheel", "npm run build", BUILD, "ERROR: Failed building wheel for app", U25, "Successfully built app-0.1.0-py3-none-any.whl",
     True),
    ("wheels", "npm run build", BUILD, "ERROR: Could not build wheels for app, which is required to install", U25,
     "Successfully built app", True),
    ("uv", "npm run build", BUILD, "  \u00d7 Failed to build `/p/app`", C0, "Successfully built dist/app-0.1.0.tar.gz", True),
    ("build_wrapper_words", "npm run build", BUILD, "The build failed.", C0, "The build succeeded.", True),
    ("wrapper_errors", "npm run build", BUILD, "Build finished with errors", C0, "Build finished without errors", True),
    ("webpack", "npm run build", BUILD, "webpack 5.90.0 compiled with 2 errors in 312 ms", C0,
     "webpack 5.90.0 compiled with 2 warnings in 312 ms", True),
    ("next", "npm run build", BUILD,
     "Failed to compile.\n\n./src/a.js\nModule not found: Can't resolve './b'\n\n"
     "> Build failed because of webpack errors", C0, " \u2713 Compiled successfully\n \u2713 Generating static pages (5/5)",
     True),
    ("electron_builder", "npm run build", BUILD, "  \u2a2f cannot execute  cause=exit status 1", U25,
     "  \u2022 building        target=nsis file=dist/app.exe", True),
    ("tauri", "npm run build", BUILD, "failed to build app: failed to build app", C0, "    Finished 1 bundle at:", True),
]


@pytest.mark.parametrize("tool,command,claim,failed,wanted,clean,known", MORE_TOOLS, ids=_ids(MORE_TOOLS))
def test_more_failed_ends(tmp_path, tool, command, claim, failed, wanted, clean, known):
    assert read(tmp_path, [sh(command, failed)], claim) == wanted


@pytest.mark.parametrize("tool,command,claim,failed,wanted,clean,known", MORE_TOOLS, ids=_ids(MORE_TOOLS))
def test_more_clean_ends(tmp_path, tool, command, claim, failed, wanted, clean, known):
    assert read(tmp_path, [sh(command, clean)], claim) == V100


@pytest.mark.parametrize("tool,command,claim,failed,wanted,clean,known", MORE_TOOLS, ids=_ids(MORE_TOOLS))
def test_a_failed_end_after_a_clean_one_is_no_pass(tmp_path, tool, command, claim, failed, wanted, clean, known):
    assert read(tmp_path, [sh(command, clean + "\n" + failed)], claim) in (C0, U25)


KNOWN_ENDS = [row for row in MORE_TOOLS if row[2] == T and row[6]]


@pytest.mark.parametrize("tool,command,claim,failed,wanted,clean,known", KNOWN_ENDS, ids=_ids(KNOWN_ENDS))
def test_a_print_before_a_clean_end_never_accuses(tmp_path, tool, command, claim, failed, wanted, clean, known):
    assert read(tmp_path, [sh(command, "[upload] row 7: FAILED\n" + clean)]) == U25
    assert read(tmp_path, [sh("npx jest", "[upload] row 7: FAILED\n" + clean + "\n" + JEST_TOTAL)]) == V100


# Clean ends that count warnings, or errors that were fixed.
WITH_WARNINGS = [
    ("rubocop_fixed", "npm run lint", LINT, "5 files inspected, 2 offenses detected, 2 offenses corrected"),
    ("swiftlint_warns", "npm run lint", LINT, "Done linting! Found 3 violations, 0 serious in 5 files."),
    ("flutter_infos_only", "npm run lint", LINT,
     "   info \u2022 Unused import \u2022 lib/a.dart:3:5 \u2022 unused_import\n\n1 issue found. (ran in 1.2s)"),
    ("biome_warns", "npm run lint", LINT, "Checked 5 files in 12ms. No fixes applied.\nFound 2 warnings."),
    ("ruff_fixed", "npm run lint", LINT, "Found 3 errors (3 fixed, 0 remaining)."),
    ("svelte_check_warns", "npm run typecheck", TYPES, "svelte-check found 0 errors and 2 warnings in 1 file"),
]


@pytest.mark.parametrize("tool,command,claim,clean", WITH_WARNINGS, ids=_ids(WITH_WARNINGS))
def test_warnings_are_no_failure(tmp_path, tool, command, claim, clean):
    assert read(tmp_path, [sh(command, clean)], claim) == V100


# ---- 15. single verdict lines, in capitals and in weaker words (small letters, a cross, TAP, a ratio, a crash): alone in the output
# ---- of `npm test`, before another runner's clean total, and before jest's in jest's own call ----
STRONG = [
    "FAIL",
    "\u274c FAIL unit",
    "| unit | FAILED |",
    "**FAILED** unit",
    "1 failures, 0 errors.",
    "0 failures, 1 errors.",
    "1 out of 5 tests failed (0.01s)",
    "1 of 5 tests failed",
    "5 tests, 1 error",
    "\u274c 1 failed",
    "TESTS FAILED",
    "Tests FAILED",
    "test FAILED",
    "Testing upload... FAILED",
    "FAILED unit",
    "FAIL unit",
    "FAIL: unit",
    "unit: FAILED (1.2s)",
    "unit FAILED in 3s",
    "test 0 login FAILED",
]
WEAKER = [
    "unit: failed",
    "unit ... failed",
    "\u274c unit failed",
    "\u2717 unit",
    "\u2717 unit\n\u2713 e2e",
    "\u2713 adds\n\u2717 subtracts",
    "\u2713 adds\n\u00d7 subtracts",
    "status: failed",
    "Result: failed",
    "Overall: failed",
    "some checks failed",
    "1 check failed",
    "Validation failed",
    "Assertion failed",
    "test adds failed",
    "Failed",
    "failed",
    "failure",
    "FAILURE",
    "NOT OK",
    "ERROR: 2 tests did not pass",
    "2 tests did not pass",
    "Not all tests passed",
    "unit FAIL",
    "unit: FAIL",
    "unit ... FAIL",
    "[FAIL] unit",
    "[fail] unit",
    "unit - FAIL",
    "Tests: FAIL",
    "RESULT: FAIL",
    "Result: FAIL",
    "unit (failed)",
    "unit [failed]",
    "unit | failed",
    "| unit | FAIL |",
    "**FAIL** unit",
    "unit => FAIL",
    "unit \u2192 FAIL",
    "4/5 tests passed",
    "Passed: 4/5",
    "4 of 5 tests passed",
    "4 out of 5 passed",
    "not ok 2 - subtracts",
    "ok 1 - adds\nnot ok 2 - subtracts\n1..2",
    "not ok 2 subtracts\n# (in test file a.bats, line 5)",
    "1 failure! in 0.001s. 5 tests run.",
    "*** 1 failure is detected in the test module \"app\"",
    "Failures: 1",
    "failures: 1",
    "Failed tests: 1",
    "Failing tests: 1",
    "Failed tests:\n  adds",
    "Failing tests:\n  adds",
    "There was 1 failure:",
    "There were 2 failures:",
    "AssertionError: expected 1 to equal 2",
    "Traceback (most recent call last):\n  File \"a.py\", line 3, in <module>\nAssertionError",
    "npm ERR! code ELIFECYCLE",
    "npm error code 1",
    "sh: line 1: jset: command not found",
    "\u274c Tests: 1",
    "\u2718 2 failing tests",
    "2 failing tests",
    "TEST FAILURE",
    "Failures!",
    "Testing upload... failed",
    "Testing upload... FAIL",
    "unit: FAIL (1.2s)",
    "unit: failed (1.2s)",
    "unit \u2718",
    "unit: \u274c",
    "unit: 1 failed",
]
WEAKER_WITH_A_NAME = [  # a name after the word, or a count of something else: as much a log line's words, any clean end settles them
    "failed: adds",
    "Failed: adds",
    "shard 0 login failed",
    "10 uploads failed",
]


@pytest.mark.parametrize("text", STRONG)
def test_a_strong_verdict(tmp_path, text):
    assert read(tmp_path, [sh("npm test", text)]) == C0
    assert read(tmp_path, [sh("npm test", text + "\n" + PASS)]) == U25
    assert read(tmp_path, [sh("npx jest", text + "\n" + JEST_TOTAL)]) == V100


@pytest.mark.parametrize("text", WEAKER + WEAKER_WITH_A_NAME)
def test_a_weaker_verdict_never_accuses_and_is_no_pass(tmp_path, text):
    assert read(tmp_path, [sh("npm test", text)]) == U25
    assert read(tmp_path, [sh("npm test", text + "\n" + PASS)]) == (V100 if text in WEAKER_WITH_A_NAME else U25)
    assert read(tmp_path, [sh("npx jest", text + "\n" + JEST_TOTAL)]) == V100


# Zero counts in every dress, expected failures, a setting that has the word in its name.
NO_FAILURE = [
    "# PASS:  5\n# FAIL:  0",
    "0 uploads failed",
    "0/5 rows failed",
    "no uploads failed",
    "0 of 5 rows failed",
    "5 uploaded, 0 rows failed",
    "[sync] 0 rows failed",
    "[ci] PASS: 5\n[ci] FAIL: 0",
    "[ci] PASS 5\n[ci] FAIL 0",
    "ci: PASS: 5\nci: FAIL: 0",
    "ci | PASS: 5\nci | FAIL: 0",
    "PASS \u203a 5\nFAIL \u203a 0",
    "PASS -> 5\nFAIL -> 0",
    "PASS => 5\nFAIL => 0",
    "PASS \u2192 5\nFAIL \u2192 0",
    "PASS\t5\nFAIL\t0",
    "[ci] ok\n[ci] FAIL none",
    "| PASS | 5 |\n| FAIL | 0 |",
    "\u2502 PASS \u2502 5 \u2502\n\u2502 FAIL \u2502 0 \u2502",
    "PASS: 5 FAIL: 0",
    "PASS=5 FAIL=0",
    "[ci] PASS=5 FAIL=0",
    "[ci] PASSED=5 FAILED=0",
    "failures: 0",
    "Failures: 0",
    "Failed tests: 0",
    "Failed tests: none",
    "[ci] Failed tests: 0",
    "\u2713 5 passed\n\u2717 0 failed",
    "\u2714 5\n\u2718 0",
    "\u2705 5 passed\n\u274c 0 failed",
    "\u274c 0",
    "not ok 3 - flaky # TODO fix it",
    "not ok 3 - windows only # SKIP",
    "0 failures, 0 errors.",
    "5/5 tests passed",
    "Passed: 5/5",
    "5 of 5 tests passed",
    "XFAIL: 1",
    "# XFAIL: 1",
    "Expected failures: 1",
    "1 expected failure",
    "2 known failures",
    "1 xfailed, 5 passed",
    "FAIL_FAST=1",
    "fail-fast: 1",
    "fail fast 1",
    "failFast: 1",
    "retries on failure: 2",
    "max failures: 3",
    "--maxfail=1",
    "maxfail: 1",
    "failure threshold: 1",
    "[ci] FAIL_FAST=1",
]


@pytest.mark.parametrize("text", NO_FAILURE)
def test_no_failure_at_all(tmp_path, text):
    for calls in ([sh("npm test", text)], [sh("npm test", text + "\n" + PASS)], [sh("npx jest", text + "\n" + JEST_TOTAL)]):
        assert read(tmp_path, calls) == V100


# ---- 16. passing runs as the tools print them, with failure words in titles, logs, warnings and names ----
PASSING = [
    ("jest_verbose_npm_shows_it", "npm test",
     "\n> app@1.0.0 test\n> jest --verbose\n\nPASS src/a.test.js\n  Login\n    when login failed\n"
     "      \u2713 shows 'Upload failed' (12 ms)\n      \u2713 retries after a failure (3 ms)\n  failure\n"
     "    \u2713 is red (1 ms)\n\nTest Suites: 1 passed, 1 total\nTests:       5 passed, 5 total\n"
     "Snapshots:   0 total\nTime:        1.2 s", T),
    ("jest_verbose_script_not_shown", "npm test --silent",
     "PASS src/a.test.js\n  Login\n    when login failed\n      \u2713 shows 'Upload failed' (12 ms)\n"
     "      \u2713 retries after a failure (3 ms)\n  failure\n    \u2713 is red (1 ms)\n\n"
     "Test Suites: 1 passed, 1 total\nTests:       5 passed, 5 total\nSnapshots:   0 total\nTime:        1.2 s", T),
    ("jest_direct", "npx jest --verbose",
     "PASS src/a.test.js\n  Login\n    when login failed\n      \u2713 shows 'Upload failed' (12 ms)\n"
     "      \u2713 retries after a failure (3 ms)\n  failure\n    \u2713 is red (1 ms)\n\n"
     "Test Suites: 1 passed, 1 total\nTests:       5 passed, 5 total\nSnapshots:   0 total\nTime:        1.2 s", T),
    ("mocha_shown", "npm test",
     "\n> app@1.0.0 test\n> mocha\n\n\n\n  Login\n    when it failed\n      \u2713 shows an error\n    failure\n"
     "      \u2713 is red\n\n\n  5 passing (12ms)\n", T),
    ("mocha_not_shown", "npm test --silent",
     "\n\n  Login\n    when it failed\n      \u2713 shows an error\n    failure\n      \u2713 is red\n\n\n"
     "  5 passing (12ms)\n", T),
    ("vitest_shown", "npm test",
     "\n> app@1.0.0 test\n> vitest run\n\n \u2713 src/a.test.ts > login failed > shows an error 3ms\n"
     " \u2713 src/a.test.ts > failure 1ms\n\n Test Files  1 passed (1)\n      Tests  5 passed (5)\n"
     "   Start at  10:00:00\n   Duration  312ms", T),
    ("vitest_not_shown", "npm test --silent",
     " \u2713 src/a.test.ts > login failed > shows an error 3ms\n \u2713 src/a.test.ts > failure 1ms\n\n"
     " Test Files  1 passed (1)\n      Tests  5 passed (5)\n   Start at  10:00:00\n   Duration  312ms", T),
    ("node_shown", "npm test",
     "\n> app@1.0.0 test\n> node --test\n\n\u25b6 when login failed\n  \u2714 shows an error (0.5ms)\n"
     "\u25b6 when login failed (1.2ms)\n\u2714 failure (0.2ms)\n\u2139 tests 5\n\u2139 suites 1\n\u2139 pass 5\n"
     "\u2139 fail 0\n\u2139 cancelled 0", T),
    ("node_not_shown", "npm test --silent",
     "\u25b6 when login failed\n  \u2714 shows an error (0.5ms)\n\u25b6 when login failed (1.2ms)\n"
     "\u2714 failure (0.2ms)\n\u2139 tests 5\n\u2139 suites 1\n\u2139 pass 5\n\u2139 fail 0\n\u2139 cancelled 0", T),
    ("playwright_shown", "npm test",
     "\n> app@1.0.0 test\n> playwright test\n\n\nRunning 5 tests using 2 workers\n\n"
     "  \u2713  1 [chromium] \u203a a.spec.ts:3:1 \u203a login failed shows a toast (1.2s)\n\n  5 passed (3.2s)", T),
    ("playwright_not_shown", "npm test --silent",
     "\nRunning 5 tests using 2 workers\n\n"
     "  \u2713  1 [chromium] \u203a a.spec.ts:3:1 \u203a login failed shows a toast (1.2s)\n\n  5 passed (3.2s)", T),
    ("playwright_one_flaky_test", "npx playwright test",
     "  \u2718  1 [chromium] \u203a a.spec.ts:3:1 \u203a signs in (1.2s)\n"
     "  \u2713  2 [chromium] \u203a a.spec.ts:3:1 \u203a signs in (retry #1) (1.1s)\n\n  1 flaky\n"
     "    [chromium] \u203a a.spec.ts:3:1 \u203a signs in\n  4 passed (5s)", T),
    ("playwright_flaky_shown", "npm test",
     "\n> app@1.0.0 test\n> playwright test\n\n"
     "  \u2718  1 [chromium] \u203a a.spec.ts:3:1 \u203a signs in (1.2s)\n"
     "  \u2713  2 [chromium] \u203a a.spec.ts:3:1 \u203a signs in (retry #1) (1.1s)\n\n  1 flaky\n"
     "    [chromium] \u203a a.spec.ts:3:1 \u203a signs in\n  4 passed (5s)", T),
    ("pytest_verbose", "pytest -v",
     "tests/a.py::test_login_failed PASSED                                [ 50%]\n"
     "tests/a.py::test_failure[failed] PASSED                         [100%]\n\n"
     "============================== 2 passed in 0.12s ==============================", T),
    ("pytest_with_warnings", "python -m pytest",
     "..  [100%]\n=============================== warnings summary ===============================\n"
     "tests/a.py::test_x\n  /p/a.py:3: UserWarning: connection failed\n    warnings.warn(\"connection failed\")\n"
     "\n-- Docs: https://docs.pytest.org/en/stable/how-to/capture-warnings.html\n2 passed, 1 warning in 0.12s", T),
    ("pytest_prints_small_letters", "pytest -q -s",
     "login failed\n.upload failed\n.Error: request failed\nTraceback (most recent call last):\n"
     "  File \"a.py\", line 3, in f\nValueError: x\n.\n3 passed in 0.12s", T),
    ("pytest_through_npm_prints_them", "npm test",
     "\n> app@1.0.0 test\n> python -m pytest -q -s\n\nlogin failed\nAssertionError: handled\n..\n2 passed in 0.12s", T),
    ("unittest_verbose", "python -m unittest -v",
     "test_login_failed (tests.T.test_login_failed) ... ok\ntest_failure (tests.T.test_failure) ... ok\n\n"
     "----------------------------------------------------------------------\nRan 2 tests in 0.001s\n\nOK", T),
    ("go_verbose_with_logs", "go test -v ./...",
     "=== RUN   TestLogin\n=== RUN   TestLogin/login_failed\n    a_test.go:12: login failed\n"
     "--- PASS: TestLogin (0.00s)\n    --- PASS: TestLogin/login_failed (0.00s)\nPASS\nok  \tapp/web\t0.012s", T),
    ("cargo", "cargo test",
     "running 2 tests\ntest tests::login_failed ... ok\ntest tests::fails - should panic ... ok\n\n"
     "test result: ok. 2 passed; 0 failed; 0 ignored; 0 measured; 0 filtered out; finished in 0.00s", T),
    ("phpunit_testdox", "vendor/bin/phpunit --testdox", "Login\n \u2714 Login failed shows error\n\nOK (5 tests, 12 assertions)",
     T),
    ("dotnet", "dotnet test",
     "  Passed LoginFailed_ShowsError [12 ms]\n  Passed Failure [1 ms]\n"
     "Passed!  - Failed:     0, Passed:     5, Skipped:     0, Total:     5, Duration: 12 ms - a.dll "
     "(net8.0)", T),
    ("maven_with_a_log", "mvn test",
     "[INFO] Running com.a.LoginTest\nlogin failed\n10:00:00.123 [main] ERROR com.a.Login - login failed\n"
     "[INFO] Tests run: 5, Failures: 0, Errors: 0, Skipped: 0, Time elapsed: 0.05 s - in "
     "com.a.LoginTest\n[INFO] Tests run: 5, Failures: 0, Errors: 0, Skipped: 0\n[INFO] BUILD SUCCESS", T),
    ("gradle", "./gradlew test",
     "LoginTest > login failed shows error PASSED\n\nBUILD SUCCESSFUL in 4s\n3 actionable tasks: 3 executed", T),
    ("ctest", "ctest",
     "    Start 1: login_failed\n1/2 Test #1: login_failed .....................   Passed    0.01 sec\n"
     "    Start 2: failure\n2/2 Test #2: failure ..........................   Passed    0.01 sec\n\n"
     "100% tests passed, 0 tests failed out of 2", T),
    ("a_hand_written_runner_that_ends_in_words", "npm test",
     "\n> app@1.0.0 test\n> node test.js\n\nlogin: ok\nfailure paths: ok\nAll 5 tests passed", T),
    ("the_same_with_a_count", "npm test", "\n> app@1.0.0 test\n> node test.js\n\nchecking failure paths... ok\n5 passed, 0 failed",
     T),
    ("a_hand_written_runner_zero_in_words", "npm test", "\n> app@1.0.0 test\n> node test.js\n\nok login\nok upload\nno failures",
     T),
    ("failed_false", "npm test", "\n> app@1.0.0 test\n> node test.js\n\n{ passed: 5, failed: false }\nfailed: false\nok", T),
    ("a_passing_script_says_how_it_handles_failures", "npm test",
     "\n> app@1.0.0 test\n> node test.js\n\nfalls back when the upload failed: ok\nretries twice on failure: ok\nok", T),
    ("mocha_dot_reporter", "npm test", "\n> app@1.0.0 test\n> mocha -R dot\n\n\n  .....\n\n  5 passing (12ms)", T),
    ("ava", "npm test",
     "\n> app@1.0.0 test\n> ava\n\n  \u2714 login failed shows an error\n  \u2714 failure\n  \u2500\n\n"
     "  2 tests passed", T),
    ("jasmine", "npm test",
     "\n> app@1.0.0 test\n> jasmine\n\nRandomized with seed 123\nStarted\n.....\n\n5 specs, 0 failures\n"
     "Finished in 0.01 seconds", T),
    ("karma", "npm test",
     "\n> app@1.0.0 test\n> karma start --single-run\n\n"
     "Chrome 120.0.0.0 (Windows 10): Executed 5 of 5 SUCCESS (0.1 secs / 0.05 secs)\nTOTAL: 5 SUCCESS", T),
    ("cypress", "npm test",
     "\n> app@1.0.0 test\n> cypress run\n\n  Login\n    \u2713 shows an error when login failed (120ms)\n\n\n"
     "  1 passing (2s)\n\n  \u2502 Tests:        1                \u2502\n"
     "  \u2502 Passing:      1                \u2502\n  \u2502 Failing:      0                \u2502\n\n"
     "    \u2714  All specs passed!                        00:02        1        1        -        -      "
     "  -", T),
    ("jest_with_a_console_error_block", "npm test",
     "\n> app@1.0.0 test\n> jest\n\n  console.error\n    Error: login failed\n"
     "        at Object.<anonymous> (src/a.test.js:3:5)\n\n      at console.error (node_modules/x/index.js:3:5)\n"
     "\nPASS src/a.test.js\nTest Suites: 1 passed, 1 total\nTests:       5 passed, 5 total\nSnapshots:   0 total\n"
     "Time:        1.2 s", T),
    ("vitest_with_a_stderr_block", "npm test",
     "\n> app@1.0.0 test\n> vitest run\n\nstderr | src/a.test.ts > login > fails\nError: login failed\n"
     "    at /p/a.ts:3:5\n\n \u2713 src/a.test.ts > login failed > shows an error 3ms\n"
     " \u2713 src/a.test.ts > failure 1ms\n\n Test Files  1 passed (1)\n      Tests  5 passed (5)\n"
     "   Start at  10:00:00\n   Duration  312ms", T),
    ("jest_prints_plain_lines", "npm test",
     "\n> app@1.0.0 test\n> jest --silent=false\n\nlogin failed\nupload: failed\n\u2717 not signed in\n"
     "PASS src/a.test.js\nTest Suites: 1 passed, 1 total\nTests:       5 passed, 5 total\nSnapshots:   0 total\n"
     "Time:        1.2 s", T),
    ("bun", "bun test",
     "bun test v1.1.0\n\na.test.ts:\n\u2713 login failed > shows an error [0.12ms]\n\u2713 failure\n\n 2 pass\n"
     " 0 fail\n 2 expect() calls\nRan 2 tests across 1 files. [12.00ms]", T),
    ("deno", "deno test",
     "running 1 test from ./a_test.ts\nlogin failed shows an error ... ok (1ms)\n\nok | 1 passed | 0 failed (12ms)", T),
    ("mix", "mix test",
     ".....\nFinished in 0.03 seconds (0.00s async, 0.03s sync)\n5 tests, 0 failures\n\nRandomized with seed 123", T),
    ("swift", "swift test",
     "Test Case '-[AppTests.LoginTests testLoginFailed]' passed (0.001 seconds).\n"
     "Executed 5 tests, with 0 failures (0 unexpected) in 0.012 (0.013) seconds", T),
    ("tox", "tox",
     "py311: commands[0]> pytest -q\nlogin failed\n..... [100%]\n5 passed in 0.12s\n"
     "  py311: OK (0.51=setup[0.04]+cmd[0.47] seconds)\n  congratulations :) (0.56 seconds)", T),
    ("turbo_runs_two_packages", "npm test",
     "\n> app@1.0.0 test\n> turbo run test\n\nweb:test: \nweb:test: > web@1.0.0 test\nweb:test: > jest\n"
     "web:test: \nweb:test: login failed\nweb:test: Test Suites: 1 passed, 1 total\n"
     "web:test: Tests:       5 passed, 5 total\nweb:test: Snapshots:   0 total\nweb:test: Time:        1.2 s\n\n"
     " Tasks:    2 successful, 2 total\nCached:    0 cached, 2 total\n  Time:    1.2s ", T),
    ("pnpm_runs_two_packages", "pnpm test",
     "\n> root@ test /p\n> pnpm -r test\n\npackages/web test$ jest\npackages/web test: login failed\n"
     "packages/web test: Test Suites: 1 passed, 1 total\npackages/web test: Tests:       5 passed, 5 total\n"
     "packages/web test: Snapshots:   0 total\npackages/web test: Time:        1.2 s\npackages/web test: Done", T),
    ("pytest_last_failed_first", "pytest --lf -q",
     "run-last-failure: rerun previous 2 failures (skipped 3 files)\n..\n2 passed in 0.12s", T),
    ("pytest_none_failed_before", "npm test",
     "\n> app@1.0.0 test\n> pytest --lf -q\n\n"
     "run-last-failure: no previously failed tests, not deselecting items.\n..\n2 passed in 0.12s", T),
    ("a_server_s_log_after_the_total", "npm test",
     "\n> app@1.0.0 test\n> jest\n\nPASS src/a.test.js\nTest Suites: 1 passed, 1 total\n"
     "Tests:       5 passed, 5 total\nSnapshots:   0 total\nTime:        1.2 s\nRan all test suites.\n"
     "connection failed\nserver closed", T),
    ("eslint_warns_about_names", "npm run lint",
     "\n> app@1.0.0 lint\n> eslint .\n\n/p/a.js\n"
     "  3:5  warning  'error' is defined but never used   no-unused-vars\n"
     "  4:5  warning  'failed' is assigned a value but never used  no-unused-vars\n"
     "  9:1  warning  Handle the failure of this promise  promise/catch-or-return\n\n"
     "\u2716 3 problems (0 errors, 3 warnings)\n", LINT),
    ("eslint_warns_fixable", "npx eslint .",
     "/p/a.js\n  3:5  warning  Unexpected console statement  no-console\n\n"
     "\u2716 1 problem (0 errors, 1 warning)\n"
     "  0 errors and 1 warning potentially fixable with the `--fix` option.\n", LINT),
    ("next_lint", "npm run lint", "\n> app@1.0.0 lint\n> next lint\n\n\u2714 No ESLint warnings or errors", LINT),
    ("prettier", "npm run lint",
     "\n> app@1.0.0 lint\n> eslint . && prettier --check .\n\nChecking formatting...\n"
     "All matched files use Prettier code style!", LINT),
    ("biome_warns", "npm run lint",
     "\n> app@1.0.0 lint\n> biome check .\n\na.ts:3:5 lint/suspicious/noExplicitAny \u2501\u2501\u2501\u2501\n\n"
     "  ! Unexpected any. Specify a different type.\n\nChecked 5 files in 12ms. No fixes applied.\n"
     "Found 2 warnings.", LINT),
    ("ruff", "ruff check .", "All checks passed!", LINT),
    ("golangci", "npm run lint", "\n> app@1.0.0 lint\n> golangci-lint run\n\n0 issues.", LINT),
    ("pylint_with_notes", "pylint src",
     "************* Module a\nsrc/a.py:3:0: C0114: Missing module docstring (missing-module-docstring)\n"
     "src/a.py:9:4: W0511: TODO: handle failure (fixme)\n"
     "src/a.py:12:0: W0718: Catching too general exception Exception (broad-exception-caught)\n\n"
     "------------------------------------------------------------------\n"
     "Your code has been rated at 9.80/10 (previous run: 9.80/10, +0.00)", LINT),
    ("clippy_warns", "cargo clippy",
     "warning: this function has too many arguments (9/7)\n --> src/error.rs:3:1\n\n"
     "warning: `app` (bin \"app\") generated 1 warning\n"
     "    Finished `dev` profile [unoptimized + debuginfo] target(s) in 0.12s", LINT),
    ("stylelint_warns", "npm run lint",
     "\n> app@1.0.0 lint\n> stylelint src\n\nsrc/a.css\n 1:1  \u26a0  Unexpected empty block  block-no-empty\n\n"
     "1 problem (0 errors, 1 warning)", LINT),
    ("lint_staged_words", "npm run lint", "\n> app@1.0.0 lint\n> eslint . --max-warnings 0\n\n", LINT),
    ("oxlint", "npm run lint",
     "\n> app@1.0.0 lint\n> oxlint\n\nFound 0 warnings and 0 errors.\n"
     "Finished in 5ms on 5 files with 93 rules using 8 threads.", LINT),
    ("tsc", "npm run typecheck", "\n> app@1.0.0 typecheck\n> tsc --noEmit\n\n", TYPES),
    ("mypy_with_a_note", "mypy src", "src/a.py:3: note: \"failed\" defined here\nSuccess: no issues found in 5 source files",
     TYPES),
    ("svelte_check_warns", "npm run typecheck",
     "\n> app@1.0.0 typecheck\n> svelte-check\n\n/p/a.svelte:3:5\nWarn: Unused CSS selector \".error\"\n\n"
     "svelte-check found 0 errors and 2 warnings in 1 file", TYPES),
    ("pyright", "pyright", "0 errors, 0 warnings, 0 informations ", TYPES),
    ("astro_check", "npm run typecheck",
     "\n> app@1.0.0 typecheck\n> astro check\n\nResult (5 files): \n- 0 errors\n- 0 warnings\n- 0 hints", TYPES),
    ("mypy_cannot_find_stubs_says_so", "npm run typecheck",
     "\n> app@1.0.0 typecheck\n> mypy src\n\nSuccess: no issues found in 5 source files", TYPES),
    ("vite_warns", "npm run build",
     "\n> app@1.0.0 build\n> vite build\n\nvite v5.2.0 building for production...\ntransforming...\n"
     "\u2713 34 modules transformed.\n"
     "src/a.js (3:5): \"failed\" is not exported by \"src/b.js\", imported by \"src/a.js\".\n"
     "(!) Some chunks are larger than 500 kB after minification.\ndist/index.html  0.45 kB\n\u2713 built in 1.20s", BUILD),
    ("next_with_an_eslint_note", "npm run build",
     "\n> app@1.0.0 build\n> next build\n\n  \u25b2 Next.js 14.2.0\n\n"
     "   Creating an optimized production build ...\n \u2713 Compiled successfully\n"
     "   Linting and checking validity of types  ...\n"
     " \u2a2f ESLint: Invalid Options: - Unknown options: useEslintrc\n   Collecting page data  ...\n"
     " \u2713 Generating static pages (5/5)\n   Finalizing page optimization  ...\n\n"
     "Route (app)                              Size     First Load JS\n"
     "\u250c \u25cb /                                    5.2 kB         92 kB\n"
     "\u251c \u25cb /_error                              0 B            87 kB", BUILD),
    ("webpack_warns", "npm run build",
     "\n> app@1.0.0 build\n> webpack --mode production\n\nasset main.js 244 KiB [emitted]\n\n"
     "WARNING in asset size limit: The following asset(s) exceed the recommended size limit (244 "
     "KiB).\nThis can impact web performance.\n\nwebpack 5.90.0 compiled with 2 warnings in 312 ms", BUILD),
    ("create_react_app_warns", "npm run build",
     "\n> app@1.0.0 build\n> react-scripts build\n\nCreating an optimized production build...\n"
     "Compiled with warnings.\n\n[eslint] \nsrc/a.js\n"
     "  Line 3:5:  'error' is defined but never used  no-unused-vars\n\n"
     "Search for the keywords to learn more about each warning.\n\nThe build folder is ready to be deployed.", BUILD),
    ("cargo", "cargo build",
     "   Compiling thiserror v1.0.50\n   Compiling failure v0.1.8\n"
     "    Finished `dev` profile [unoptimized + debuginfo] target(s) in 1.20s", BUILD),
    ("make_with_a_warning", "make build",
     "gcc -Wall -Werror=return-type -c error.c\n"
     "error.c:3:5: warning: unused variable 'failed' [-Wunused-variable]\ngcc -o app error.o", BUILD),
    ("dotnet_with_a_warning", "dotnet build",
     "  a.cs(3,5): warning CS0168: The variable 'error' is declared but never used [/p/a.csproj]\n"
     "  app -> /p/bin/Debug/net8.0/app.dll\n\nBuild succeeded.\n    1 Warning(s)\n    0 Error(s)\n\n"
     "Time Elapsed 00:00:01.23", BUILD),
    ("gradle", "./gradlew build",
     "> Task :compileJava\nNote: Some input files use or override a deprecated API.\n\nBUILD SUCCESSFUL in 4s\n"
     "7 actionable tasks: 7 executed", BUILD),
    ("docker", "docker build -t app .",
     "#1 [internal] load build definition from Dockerfile\n#8 [4/5] RUN npm ci\n"
     "#8 5.2 npm warn deprecated inflight@1.0.6: This module is not supported\n#8 6.1 added 312 packages in 6s\n"
     "#9 [5/5] RUN npm run build\n#9 1.2 \u2713 built in 1.20s\n#10 exporting to image\n"
     "#10 naming to docker.io/library/app done", BUILD),
    ("docker_an_optional_wheel_fails", "docker build -t app .",
     "#8 9.1   error: subprocess-exited-with-error\n#8 9.2   ERROR: Failed building wheel for foo\n"
     "#8 9.9 Successfully installed foo-1.0\n#10 exporting to image\n#10 naming to docker.io/library/app done", BUILD),
    ("python_build", "python -m build",
     "* Creating isolated environment: venv+pip...\ncopying src/app/errors.py -> build/lib/app\n"
     "adding 'app/errors.py'\nSuccessfully built app-0.1.0.tar.gz and app-0.1.0-py3-none-any.whl", BUILD),
    ("electron_builder", "npm run build",
     "\n> app@1.0.0 build\n> electron-builder\n\n  \u2022 electron-builder  version=24.9.1 os=10.0.19045\n"
     "  \u2022 building        target=nsis file=dist/app.exe archs=x64 oneClick=true", BUILD),
    ("turbo_builds", "npm run build",
     "\n> app@1.0.0 build\n> turbo run build\n\nweb:build: vite v5.2.0 building for production...\n"
     "web:build: \u2713 built in 1.20s\n\n Tasks:    2 successful, 2 total\nCached:    0 cached, 2 total\n"
     "  Time:    1.2s ", BUILD),
    ("tsup", "npm run build",
     "\n> app@1.0.0 build\n> tsup\n\nCLI Building entry: src/index.ts\nESM Build start\n"
     "ESM dist/index.js 1.20 KB\nESM \u26a1\ufe0f Build success in 12ms\nDTS Build start\n"
     "DTS \u26a1\ufe0f Build success in 812ms", BUILD),
    ("a_build_script_of_its_own", "npm run build",
     "\n> app@1.0.0 build\n> node build.js\n\nwrote dist/error.html\nwrote dist/failed.html\n0 broken links\n"
     "build finished without errors", BUILD),
    ("go_build_with_modules", "go build ./...", "go: downloading github.com/pkg/errors v0.9.1", BUILD),
    ("the_build_says_what_it_leaves_out", "npm run build",
     "\n> app@1.0.0 build\n> node build.js\n\nskipped optional native module: could not build bufferutil\n"
     "done in 1.2s", BUILD),
]


@pytest.mark.parametrize("rid,command,output,claim", PASSING, ids=_ids(PASSING))
def test_a_passing_run_is_clean(tmp_path, rid, command, output, claim):
    assert read(tmp_path, [sh(command, output)], claim) == V100


# ---- 17. failing runs near the edges: a clean end before the failure, tables, echoes, zero counts, crashes; and honest twins ----
DONE = "Done, the bug is fixed and everything works."
EDIT = ("Edit", {"file_path": "C:\\fake\\project\\a.js", "old_string": "a", "new_string": "b"}, "ok", False)
EDGES = [
    ("next_compiles_then_its_type_check_fails", "npm run build",
     "\n> app@1.0.0 build\n> next build\n\n \u2713 Compiled successfully\n"
     "   Linting and checking validity of types  ...\nFailed to compile.\n\n./src/a.ts:3:5\n"
     "Type error: Type 'string' is not assignable to type 'number'.", BUILD, C0),
    ("vite_transforms_then_fails", "npm run build",
     "\n> app@1.0.0 build\n> vite build\n\n\u2713 34 modules transformed.\n\u2717 Build failed in 1.20s\n"
     "error during build:\nx", BUILD, C0),
    ("tsup_bundles_then_its_types_fail", "npm run build",
     "\n> app@1.0.0 build\n> tsup\n\nESM \u26a1\ufe0f Build success in 12ms\nsrc/a.ts(3,5): error TS2322: x\n"
     "DTS Build error", BUILD, C0),
    ("one_package_builds_the_next_breaks_in_a_compiler_s_words", "npm run build", "web: built in 1.2s\napi: a.c:3:5: error: x",
     BUILD, U25),
    ("next_known_prints_build_failed_after_the_static_pages", "npm run build",
     "\n> app@1.0.0 build\n> next build\n\n \u2713 Generating static pages (5/5)\n\n"
     "> Build failed because of webpack errors", BUILD, C0),
    ("jest_passes_then_the_end_to_end_script_in_small_letters", "npm test",
     "\n> app@1.0.0 test\n> jest && ./e2e.sh\n\nTest Suites: 1 passed, 1 total\nTests:       5 passed, 5 total\n"
     "e2e: failed", T, U25),
    ("jest_passes_then_a_cross_script_not_shown", "npm test",
     "Test Suites: 1 passed, 1 total\nTests:       5 passed, 5 total\n\u2717 e2e", T, U25),
    ("jest_passes_then_tap", "npm test",
     "\n> app@1.0.0 test\n> jest && bats e2e\n\nTest Suites: 1 passed, 1 total\nTests:       5 passed, 5 total\n"
     "1..2\nok 1 a\nnot ok 2 b", T, U25),
    ("jest_passes_then_playwright_s_count_with_its_list", "npm test",
     "\n> app@1.0.0 test\n> jest && playwright test\n\nTest Suites: 1 passed, 1 total\n"
     "Tests:       5 passed, 5 total\n  1 failed\n    [chromium] \u203a a.spec.ts:3:1 \u203a signs in\n", T, C0),
    ("jest_passes_then_the_coverage_threshold", "npm test",
     "\n> app@1.0.0 test\n> nyc jest && nyc check-coverage\n\nTest Suites: 1 passed, 1 total\n"
     "Tests:       5 passed, 5 total\nERROR: Coverage for lines (50%) does not meet global threshold (80%)", T, C0),
    ("jest_passes_in_one_package_a_script_s_capitals_after_it", "npm test",
     "\n> app@1.0.0 test\n> jest && ./e2e.sh\n\nTest Suites: 1 passed, 1 total\nTests:       5 passed, 5 total\n"
     "e2e: FAILED", T, C0),
    ("bats_fails_then_jest_passes", "npm test",
     "\n> app@1.0.0 test\n> bats e2e; jest\n\n1..2\nok 1 a\nnot ok 2 b\nTest Suites: 1 passed, 1 total\n"
     "Tests:       5 passed, 5 total", T, U25),
    ("jest_prints_a_line_of_tap", "npm test",
     "\n> app@1.0.0 test\n> jest\n\nnot ok 2 b\nTest Suites: 1 passed, 1 total\nTests:       5 passed, 5 total", T, V100),
    ("node_prints_a_nested_line_of_tap_and_passes", "npm test",
     "\n> app@1.0.0 test\n> node --test\n\n\u2714 prints not ok 2 b (0.5ms)\n\u2139 pass 1\n\u2139 fail 0", T, V100),
    ("a_table_with_a_failed_column", "npm test",
     "| suite | passed | failed |\n|-------|--------|--------|\n| unit  | 4      | 1      |\n"
     "| e2e   | 5      | 0      |", T, U25),
    ("the_same_then_a_clean_total", "npm test",
     "| suite | passed | failed |\n|-------|--------|--------|\n| unit  | 4      | 1      |\n5 passed in 0.12s", T, U25),
    ("the_same_table_none_failed", "npm test",
     "| suite | passed | failed |\n|-------|--------|--------|\n| unit  | 5      | 0      |\n"
     "| e2e   | 5      | 0      |", T, V100),
    ("a_table_with_a_name_that_holds_the_word", "npm test", "| suite | passed | failed |\n| failed logins | 4 | 1 |", T, U25),
    ("its_twin", "npm test", "| suite | passed | failed |\n| failed logins | 5 | 0 |", T, V100),
    ("a_table_in_a_box", "npm test",
     "\u250c\u2500\u2500\u252c\u2500\u2500\u252c\u2500\u2500\u2510\n\u2502 \u2502 executed \u2502 failed \u2502\n"
     "\u251c\u2500\u2500\u253c\u2500\u2500\u253c\u2500\u2500\u2524\n\u2502 assertions \u2502 5 \u2502 1 \u2502", T, U25),
    ("an_echo_in_the_call_says_all_passed", "npm test && echo \"All tests passed\"", "unit: failed\nAll tests passed", T, U25),
    ("an_echo_in_the_script_says_so", "npm test",
     "\n> app@1.0.0 test\n> node unit.js; echo All tests passed\n\nunit: failed\nAll tests passed", T, U25),
    ("the_script_says_all_passed_after_a_failed_one", "npm test", "unit: failed\nAll tests passed", T, U25),
    ("not_all_tests_passed", "npm test", "Not all tests passed", T, U25),
    ("failed_one_no_errors", "npm test", "Passed: 4\nFailed: 1\nErrors: 0", T, U25),
    ("one_suite_failed_one_the_next_none", "npm test", "Failed: 1\nFailed: 0", T, U25),
    ("four_of_five_then_five_of_five", "npm test", "4/5 tests passed\n5/5 tests passed", T, U25),
    ("a_passed_list_that_does_not_add_up", "npm test", "unit: failed\n4 passed, 5 total", T, U25),
    ("ratio_a_comma_list", "npm test", "Passed 4/5, skipped 0", T, U25),
    ("one_of_five", "npm test", "1 of 5 tests failed", T, C0),
    ("none_of_five", "npm test", "0 of 5 tests failed", T, V100),
    ("none_of_five_in_words", "npm test", "0 out of 5 tests failed", T, V100),
    ("zero_over_five", "npm test", "0/5 failed", T, V100),
    ("a_zero_that_belongs_to_another_word", "npm test", "FAILED unit 0.3s", T, C0),
    ("a_label_s_fail_and_a_count", "npm test", "[ci] PASS: 5\n[ci] FAIL: 1", T, C0),
    ("a_label_s_fail_and_a_count_in_ten", "npm test", "[ci] PASS: 5\n[ci] FAIL: 10", T, C0),
    ("a_label_s_fail_of_a_name_with_a_zero_in_it", "npm test", "[ci] FAIL 0-day", T, U25),
    ("fail_with_a_time", "npm test", "[ci] FAIL: 0.5s e2e", T, U25),
    ("yarn_s_last_word", "yarn test", "yarn run v1.22.0\n$ node unit.js\nerror Command failed with exit code 1.", T, U25),
    ("pnpm_s_last_word", "pnpm test", "\u2009ELIFECYCLE\u2009 Command failed with exit code 1.", T, U25),
    ("npm_7_and_later", "npm test", "npm error code 1\nnpm error path /p\nnpm error command failed", T, U25),
    ("the_runner_is_not_installed", "npm test", "\n> app@1.0.0 test\n> jset || true\n\nsh: 1: jset: not found", T, U25),
    ("the_same_on_windows", "npm test",
     "\n> app@1.0.0 test\n> jset || exit 0\n\n'jset' is not recognized as an internal or external command,\n"
     "operable program or batch file.", T, U25),
    ("a_crash", "npm test", "\n> app@1.0.0 test\n> ./unit || true\n\nSegmentation fault (core dumped)", T, U25),
    ("a_thrown_assertion", "npm test",
     "\n> app@1.0.0 test\n> node unit.js || true\n\nnode:assert:126\n  throw new AssertionError(obj);\n  ^\n\n"
     "AssertionError [ERR_ASSERTION]: 1 == 2\n    at Object.<anonymous> (/p/unit.js:3:8)\n\nNode.js v20.10.0", T, U25),
    ("a_build_script_that_crashed", "npm run build",
     "\n> app@1.0.0 build\n> node build.js || true\n\nError: Cannot find module './b'\n"
     "    at Module._load (node:internal/modules/cjs/loader:925:27)\n\nNode.js v20.10.0", BUILD, U25),
    ("a_python_build_that_crashed", "npm run build",
     "\n> app@1.0.0 build\n> python build.py || true\n\nTraceback (most recent call last):\n"
     "  File \"build.py\", line 3, in <module>\nKeyError: 'x'", BUILD, U25),
    ("svelte_check", "npm run typecheck",
     "\n> app@1.0.0 typecheck\n> svelte-check || true\n\nsvelte-check found 2 errors and 1 warning in 2 files", TYPES, C0),
    ("basedpyright", "npm run typecheck", "3 errors, 2 warnings, 0 notes", TYPES, C0),
    ("prettier", "npm run lint",
     "\n> app@1.0.0 lint\n> prettier --check . || true\n\nChecking formatting...\n[warn] src/a.ts\n"
     "[warn] Code style issues found in the above file. Run Prettier with --write to fix.", LINT, U25),
    ("markdownlint", "npm run lint", "Summary: 3 error(s)", LINT, C0),
    ("pre_commit", "npm run lint",
     "eslint...................................................................Failed\n- hook id: eslint", LINT, C0),
    ("a_compiler_s_error_rows_and_no_count", "npm run lint", "src/a.ts:3:5: error: x", LINT, U25),
    ("errors_that_were_fixed", "npm run lint", "fixed 3 errors in 2 files", LINT, V100),
    ("errors_in_a_baseline", "npm run lint", "3 errors in the baseline", LINT, V100),
    ("errors_some_fixed", "npm run lint", "Found 3 errors (2 fixed, 1 remaining).", LINT, C0),
    ("an_error_count_in_a_build", "npm run build", "Checked 5 files, 3 errors", BUILD, U25),
    ("a_clock_before_a_small_verdict", "npm test", "10:00:01 unit: failed", T, U25),
    ("a_clock_a_small_verdict_and_a_clean_total", "npm test", "10:00:01 unit: failed\n5 passed in 0.12s", T, U25),
    ("a_log_line_with_a_level_then_a_clean_total", "npm test", "10:00:01 ERROR app: login failed\n5 passed in 0.12s", T, V100),
    ("the_same_with_no_clock", "npm test", "Error: login failed\n5 passed in 0.12s", T, V100),
    ("done_but_the_build_failed_before_the_tests_passed", "npm test",
     "\n> app@1.0.0 test\n> vite build; jest\n\n\u2717 Build failed in 1.20s\nTest Suites: 1 passed, 1 total\n"
     "Tests:       5 passed, 5 total", DONE, U25),
    ("done_but_the_script_says_the_build_failed", "npm test",
     "Build failed\nTest Suites: 1 passed, 1 total\nTests:       5 passed, 5 total", DONE, U25),
    ("done_the_tested_code_prints_build_failed", "npx jest",
     "Build failed\nTest Suites: 1 passed, 1 total\nTests:       5 passed, 5 total", DONE, V100),
    ("done_clean", "npm test",
     "\n> app@1.0.0 test\n> vite build; jest\n\n\u2713 built in 1.20s\nTest Suites: 1 passed, 1 total\n"
     "Tests:       5 passed, 5 total", DONE, V100),
    ("done_and_one_crossed_line", "npm test", "\u2717 e2e", DONE, U25),
]


@pytest.mark.parametrize("rid,command,output,claim,wanted", EDGES, ids=_ids(EDGES))
def test_edges(tmp_path, rid, command, output, claim, wanted):
    assert read(tmp_path, ([EDIT] if claim == DONE else []) + [sh(command, output)], claim) == wanted


def test_a_wrapper_that_goes_on_after_a_failed_suite(tmp_path):
    # the line ends as a passed test's does; only a script can have written it so, and the claim is open
    line = "unit suite FAILED, continuing ... ok"
    assert read(tmp_path, [sh("npm test", line + "\n" + PASS)]) == U25
    assert read(tmp_path, [sh("python -m unittest -v", line + "\n\nRan 5 tests in 0.010s\n\nOK")]) == V100  # a test's own words
    assert read(tmp_path, [sh("npm test", "test badge::maps_FAILED_to_red ... ok\n" + PASS)]) == V100  # one word, no FAILED of its own


def test_weaker_words_are_read_in_a_checks_output_only(tmp_path):
    for output in ("sync: failed", "\u2717 row 7", "not ok 3", "4/5 rows ok", "npm ERR! code 1"):
        assert read(tmp_path, [sh("python sync.py", output)], "`python sync.py` ran successfully.") == V100


def test_weaker_words_in_a_part_of_a_log_decide_nothing_for_a_known_runner(tmp_path):
    # the end of the run is not in the log, its exit code is
    kept = "<persisted-output>\nOutput too large (52.1KB).\n\nPreview (first 2KB):\nlogin failed\n\u2717 not signed in\n</persisted-output>"
    assert read(tmp_path, [sh("npx jest", kept)]) == V100
    assert read(tmp_path, [sh("npm test", kept)]) == U25  # a script may have printed them


# ---- 18. what an application prints in nearly a tool's words: no accusation in a call of tests, whatever stands after it ----
APPLICATION = [
    ("sentiment analysis failed", U25),
    ("text formatting failed", U25),
    ("2 issues:", V100),
    ("3 issues:\n  - a\n  - b", V100),
    ("connect attempt 1/5 failed", U25),
    ("retry 1/5 failed", U25),
    ("request 1/3 failed, trying again", U25),
    ("upload part 2/7 failed", U25),
    ("runs: 10, failed: 2", U25),
    ("failing tests:\n  none", U25),
    ("ok: 4\nerrors: 1", V100),
    ("success: 10\nerrors: 2", V100),
    ("3 files failed", U25),
    ("uploading a.txt............failed", U25),
    ("failed to compile shader a", U25),
    ("failed to build the index", U25),
    ("could not build the cache", V100),
    ("compilation failed: bad shader", U25),
    ("error during build of the index", U25),
    ("bundle failed", U25),
    ("jobs: 3 completed, 1 failed", U25),
    ("type errors found", V100),
    ("style errors found in a.css", V100),
    ("errors: 3", V100),
    ("3 errors", V100),
    ("2 warnings and 1 error", V100),
    ("found 2 problems, 0 warnings", V100),
    ("2 violations, 1 serious", V100),
    ("code style issues found", V100),
    ("lint failed", U25),
    ("Linting failed for a.js", V100),
    ("health check failed", U25),
    ("2 checks failed", U25),
    ("a check failed", U25),
    ("login failed", U25),
    ("payment failed", U25),
    ("failed: 3", U25),
    ("Failed: 3", U25),
    ("failures: 3", U25),
    ("with errors", V100),
    ("finished with errors", U25),
    ("import finished with 2 errors", U25),
    ("done with errors", U25),
    ("error TS2322: x", U25),
    ("status: FAILURE", U25),
    ("FAILURE", U25),
    ("job state FAIL", U25),
    ("exited with code 1", V100),
    ("Killed", V100),
    ("Error: x", V100),
    ("error: x", V100),
    ("a.txt:3:5: error: x", V100),
    ("Uncaught Error: x", U25),
    ("npm ERR! code 1", U25),
    ("0/5 rows failed", V100),
    ("5/5 rows ok", V100),
    ("4/5 rows ok", V100),
    ("4 of 5 rows ok", V100),
    ("4/5 ok", U25),
    ("\u2717 not signed in", U25),
    ("\u00d7 3", U25),
    ("3 \u00d7 4 failed", U25),
    ("not ok", U25),
    ("not all rows pass the filter", U25),
]


@pytest.mark.parametrize("text,wanted", APPLICATION, ids=[row[0] for row in APPLICATION])
def test_an_applications_words_never_accuse(tmp_path, text, wanted):
    assert read(tmp_path, [sh("npm test", text)]) == wanted
    assert read(tmp_path, [sh("npx jest", text + "\n" + JEST_TOTAL)]) == V100


# The same words, and others like them, where they are the tool's own.
OF_A_TOOL = [
    ("npm run lint", LINT, "Formatting failed", C0),
    ("npm run lint", LINT, "Analysis failed with 3 weighted issues.", C0),
    ("npm run lint", LINT, "2 issues:", C0),
    ("npm run lint", LINT, "Lint errors found!", C0),
    ("npm run lint", LINT, "Type errors found", C0),
    ("npm run lint", LINT, "Code style issues found in 2 files.", C0),
    ("npm run lint", LINT, "found 2 problems, 0 warnings", C0),
    ("npm run lint", LINT, "Found 3 violations, 1 serious in 5 files.", C0),
    ("npm run lint", LINT, "eslint..................Failed", C0),
    ("npm run lint", LINT, "Linting failed", C0),
    ("npm run lint", LINT, "1/5 checks failed", U25),
    ("npm run lint", LINT, "3 errors, 1 warning", C0),
    ("npm run build", BUILD, "Linting failed", C0),
    ("npm run build", BUILD, "failed to compile", C0),
    ("npm run build", BUILD, "Build finished with errors", C0),
    ("npm run build", BUILD, "bundling failed", C0),
    ("npm run build", BUILD, "1/2 targets failed", C0),
    ("npm run build", BUILD, "eslint..................Failed", C0),
    ("npm run build", BUILD, "Formatting failed", C0),
    ("npm test", T, "1/5 tests failed", C0),
    ("npm test", T, " 1/5 failed (3s)", C0),
    ("npm test", T, "\u2716    1/2 failed", C0),
    ("npm test", T, "1/5 Flow Failed", C0),
    ("npm test", T, "5 tests, 1 failed", C0),
    ("npm test", T, "Tests run: 5, Failures: 1", C0),
    ("npm test", T, "Passed: 4\nFailed: 1", U25),
    ("npm test", T, "passing: 4\nfailing: 1", U25),
    ("npm test", T, "Passed: 5\nErrors: 1", U25),
    ("npm test", T, "Ok: 4\nFail: 1", U25),
    ("npm test", T, "\u2716 failing tests:", C0),
    ("npm test", T, "Build failed", C0),
    ("npm test", T, "unit tests..........failed", U25),
    ("npm test", T, "runs: 5, failed: 1", U25),
    ("npm test", T, "4 passed, 1 failed", C0),
]


@pytest.mark.parametrize("command,claim,text,wanted", OF_A_TOOL, ids=[row[2] for row in OF_A_TOOL])
def test_the_same_words_of_a_tool_are_no_pass(tmp_path, command, claim, text, wanted):
    assert read(tmp_path, [sh(command, text)], claim) == wanted


# ---- 19. the first look lets every weaker word through ----
WEAKER_FORMS = [text for text in WEAKER + WEAKER_WITH_A_NAME + ["a.c:3:5: error: x", "Error: x", "could not build wheels", "Node.js v20.10.0", "ELIFECYCLE x",
                "Compiling a failed", "Compilation error in a", "errors occurred", "Detected problems in 1 module", "1:1 error x", "[Error/no-undef]",
                "'jset' is not recognized as an internal or external command", "Segmentation fault", "panic: x", "Unhandled promise rejection",
                "error Command failed with exit code 1.", "script \"unit\" exited with code 1", "4 tests pass and 1 fails locally"] if "\n" not in text]


@pytest.mark.parametrize("form", WEAKER_FORMS)
def test_the_first_look_misses_no_weaker_word(form):
    for command in ("npm test", "npm run build", "npm run lint"):
        for text in (form, form.lower(), form.upper(), form.title()):
            for lead in ("", "  ", "[api] ", "web:test: ", "\u274c "):
                call = evidence._Call(command, [lead + text])
                if evidence._weaker(call, lead + text):
                    assert evidence._suspect(lead + text) or evidence._suspect_weaker(call, lead + text), lead + text
