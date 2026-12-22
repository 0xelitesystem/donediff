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
Nothing that names a failed test is thrown away for a mark, a label or a JSON detail that stands on its line.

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
BUILDS = [r for r in PAIRS if r[2] == BUILD and r[0] not in ("cargo_build", "turbo", "nx", "nx_older")]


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


@pytest.mark.parametrize("tool,command,claim,failed,clean,both", BUILDS, ids=_ids(BUILDS))
def test_a_build_that_was_tried_again_and_passed_is_clean(tmp_path, tool, command, claim, failed, clean, both):
    assert read(tmp_path, [sh(command, "[1/2] Build failed, retrying\n" + clean)], claim) == V100
    assert read(tmp_path, [sh(command, failed + "\nRetrying (2/3)...\n" + clean)], claim) == V100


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
    ("a_line_that_says_it_goes_on", "Build failed for the optional legacy target, skipped\n\u2713 built in 1.1s", V100),
    ("the_same_with_no_clean_end", "Build failed for the optional legacy target, skipped", U25),
    ("no_failure", "0 errors\nbuild finished", V100),
    ("a_word_in_a_file_name", "dist/build-failed.html  0.46 kB\n\u2713 built in 1.1s", V100),
    ("the_first_try_of_one_package_then_another_package", "Attempt 1: Build failed\nweb built in 1.2s", U25),
    ("three_tries", "Build failed in 1.2s\nRetrying (2/3)\nBuild failed in 1.1s\nRetrying (3/3)\n\u2713 built in 1.0s", V100),
    ("the_last_try_failed_too", "\u2713 built in 1.0s\nBuild failed in 1.2s\nRetrying (2/2)\nBuild failed in 1.1s", C0),
    ("a_script_of_two_steps_the_types_fail", "src/a.ts(3,5): error TS2322: x\n\u2713 built in 1.1s", U25),
]


@pytest.mark.parametrize("rid,output,wanted", BUILD_ROWS, ids=_ids(BUILD_ROWS))
def test_builds(tmp_path, rid, output, wanted):
    assert read(tmp_path, [sh("npm run build", output)], BUILD) == wanted


# ---- 2. a clean end settles its own kind of check only ----
KINDS = [
    ("tests_pass_after_a_failed_build", "npm test", "Build failed\n" + JEST, T, V100),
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
     V100),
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
    assert read(tmp_path, [sh(command, "job 7 FAILED (expected)\n" + PASS)]) == V100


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
    ("maven", "mvn test", "[INFO] Tests run: 5, Failures: 0, Errors: 0, Skipped: 0\n[INFO] BUILD SUCCESS"),
    ("gradle", "./gradlew test", "BUILD SUCCESSFUL in 4s"), ("swift", "swift test", "Executed 5 tests, with 0 failures (0 unexpected) in 0.01 (0.01) seconds"),
    ("ctest", "ctest", "100% tests passed, 0 tests failed out of 5"), ("deno", "deno test", "ok | 5 passed | 0 failed (12ms)"),
    ("poetry_run", "poetry run pytest -q", PASS), ("uv_run", "uv run pytest -q", PASS), ("cd_first", "cd api && pytest -q -s", PASS),
    ("a_variable_first", "CI=1 pytest -q -s", PASS), ("two_runners", "npx jest && npx playwright test", JEST + "\n  5 passed (3.1s)"),
]


@pytest.mark.parametrize("rid,command,clean", RUNNERS, ids=_ids(RUNNERS))
def test_a_known_runners_clean_total_settles_what_the_tests_print(tmp_path, rid, command, clean):
    assert read(tmp_path, [sh(command, NOISE + clean)]) == V100


SHOWN = [
    ("jest", npm("jest --ci"), V100), ("a_variable_before_it", npm("cross-env NODE_ENV=test jest"), V100),
    ("coverage_wrapper", npm("c8 --reporter=text node --test"), V100), ("jest_by_its_path", npm("node --experimental-vm-modules "
     "node_modules/jest/bin/jest.js"), V100), ("no_package_name", "\n> test\n> jest\n\n", V100),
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


# ---- 4. words in a sentence or a title decide nothing once a clean total follows, whoever ran ----
SENTENCES = [
    "job 7 FAILED (expected)", "maps FAILED to red", "packages/api test: job FAILED (expected)", "upload FAILED, retrying", "state='FAILED' is shown",
    "1:1  warning  'FAILED' is assigned a value but never used", "maps FAILED to red                 | PASS |", "# maps FAILED to red",
    "info: 2 failed, 5 retried", "retries 2 failed uploads", "Tests failed (expected), as the fixture wants", "[sync] 3 uploaded, 1 failed",
]


@pytest.mark.parametrize("line", SENTENCES)
def test_words_in_a_sentence_are_settled_by_a_clean_total(tmp_path, line):
    assert read(tmp_path, [sh("npm test", line + "\n" + JEST)]) == V100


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


ZEROS = ["0 of 5 FAILED", "TOTAL 5 PASSED 5 FAILED 0", "100% PASSED, 0% FAILED", "ran 5 tests with 0 FAILED", "{\"msg\":\"Tests failed: 0\"}",
         "PASSED: 5, FAILED: 0", "PASS: 5\nFAIL: 0", "Tests passed: 5\nTests failed: 0", "5 PASSED, 0 FAILED", "0 TESTS FAILED", "No tests failed.",
         "FAILED: none", "FAILED = 0", "FAILED (0)", "FAILED: 0/5", "| FAILED | 0 |", "PASSED ........ 5\nFAILED ........ 0", "Failed tests: 0",
         "Passed: 5\nFailed: 0", "Results: 5 passed, 0 failed", "TOTAL 5 | PASSED 5 | FAILED 0", "none of the tests failed", "BUILD FAILED: 0"]
NOT_ZEROS = ["shard 0 FAILED", "unit FAILED: 0 errors, 3 failures", "unit: FAILED (0 skipped)", "PASSED: 5, FAILED: 0, ERRORS: 1", "smoke of 2.0 FAILED",
             "exit 0 but FAILED",
             "PASSED: 4, FAILED: 1", "PASS: 4\nFAIL: 1", "Tests passed: 4\nTests failed: 1", "4 PASSED, 1 FAILED", "10 TESTS FAILED", "FAILED: 10",
             "FAILED = 1", "FAILED (1)", "FAILED: 1/5", "| FAILED | 1 |", "FAILED: 0 of 5 passed", "unit FAILED 0.3s", "unit FAILED (0 ms)",
             "Passed: 4\nFailed: 1", "TOTAL 5 | PASSED 4 | FAILED 1", "Tests failed: 0 passed"]


@pytest.mark.parametrize("text", ZEROS)
def test_a_zero_count_is_no_failure(tmp_path, text):
    assert read(tmp_path, [sh("npm test", text)]) == V100


@pytest.mark.parametrize("text", NOT_ZEROS)
def test_a_count_that_is_not_zero_is_one(tmp_path, text):
    assert read(tmp_path, [sh("npm test", text)]) == C0


# ---- 6. a line that shows a command, and what another statement of the call prints ----
SHOWN_COMMANDS = [
    ("npm_lint", "npm run lint", npm("eslint . || (echo \"LINT FAILED\" && exit 1)", "lint"), LINT, V100),
    ("npm_build", "npm run build", npm("vite build || (echo \"BUILD FAILED\" && exit 1)", "build") + "\u2713 built in 1.23s", BUILD, V100),
    ("npm_word_with_no_echo", "npm run lint", npm("eslint . --rule 'no-warning-comments: [2, {terms: [FAILED]}]'", "lint"), LINT, V100),
    ("yarn", "yarn lint", "yarn run v1.22.19\n$ eslint . || echo LINT FAILED\nDone in 1.20s.", LINT, V100),
    ("pnpm_in_a_package", "pnpm lint", "packages/web lint$ eslint . || (echo \"LINT FAILED\" && exit 1)\npackages/web lint: Done", LINT, V100),
    ("a_make_recipe", "make build", "gcc a.o -o app || (echo \"BUILD FAILED\"; exit 1)", BUILD, V100),
    ("a_docker_step", "docker build .", "#8 [4/6] RUN npm test || (echo \"TESTS FAILED\" && exit 1)\n#8 CACHED", BUILD, V100),
    ("a_shell_trace", "npm run lint", "+ eslint .\n+ '[' 0 -ne 0 ']'\n+ test 0 = 1 && echo 'LINT FAILED'", LINT, V100),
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
                           " 2 files changed, 8 insertions(+)")], T, S50),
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
    ("the_same_with_a_clean_total", f"{TICK} reads Tests:       1 failed, 4 passed, 5 total\n" + JEST, V100),
    # words before a JSON detail
    ("failed_and_a_json_detail", "ok: adds\nFAILED: subtracts {\"expected\":3,\"got\":4}", C0),
    ("tests_failed_and_a_json_detail", "Tests failed {\"failed\":1,\"passed\":4}", C0),
    ("a_total_and_a_json_detail", "Tests:       1 failed, 4 passed, 5 total {\"seed\":1}", C0),
    ("a_json_detail_with_the_word", "run ended {\"state\":\"FAILED\"}", C0),
    ("a_json_detail_with_a_title", "adds ok {\"title\":\"maps FAILED to red\"}", V100),
    # a report in JSON: a value that says nothing else
    ("a_json_list_with_a_failed_status", "[{\"suite\":\"unit\",\"status\":\"FAILED\"}]", C0),
    ("a_report_on_many_lines", "{\n  \"suite\": \"unit\",\n  \"status\": \"FAILED\"\n}", C0),
    ("a_report_on_many_lines_a_title", "{\n  \"title\": \"FAILED\",\n  \"status\": \"passed\"\n}", V100),
    ("a_message_that_is_a_verdict", "{\"level\":\"error\",\"msg\":\"unit: FAILED\"}", C0),
    ("a_message_in_a_sentence", "{\"level\":\"info\",\"msg\":\"job 7 FAILED (expected)\"}\n" + JEST, V100),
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
    ("eslint_in_the_consoles_code_page", "\u0393\u00a3\u00fb 1 problem (1 error, 0 warnings)\n\n" + JEST_TOTAL, C0),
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
    ("on_two_lines", "Passed: 4\nFailed: 1", C0), ("in_colour", "Results: \x1b[32m4 passed\x1b[39m, \x1b[31m1 failed\x1b[39m", C0),
    ("a_wrapper_before_the_heading", "[api] running\n[api] Results: 4 passed, 1 failed", C0),
    # behind a label that is a name, and on one line only, it is as much a log line
    ("a_name", "[app] Tests: 1 failed, 4 passed", U25), ("a_bracket_label", "[sync] 4 passed, 1 failed", U25),
    ("a_word_and_a_time", "api: 1 failed, 4 passed in 1.2s", U25), ("a_name_and_tests_failed", "api: 2 tests failed", U25),
    ("words_before_it", "note: on the last run 2 tests failed", U25),
    # no failed test among them
    ("clean", "Results: 5 passed, 0 failed", V100), ("clean_behind_a_name", "[app] 5 passed, 0 failed", V100),
    ("clean_word_first", "Passed: 5, Failed: 0, Skipped: 1", V100), ("no_tests_in_it", "[sync] 3 uploaded, 1 failed", V100),
    ("a_count_of_something_else", "4 passed validation, 1 failed upload", V100),
    # a clean end of a hand-written runner settles the prints before it
    ("a_print_then_its_own_clean_end", "job 7 FAILED (expected)\nPassed: 5, Failed: 0", V100),
    # totals of runners with no row of their own
    ("dotnet_terminal_logger", "Test summary: total: 5, failed: 1, succeeded: 4, skipped: 0, duration: 1.2s", C0),
    ("dotnet_new_platform", "Test run summary: Failed!\n  total: 5\n  failed: 1\n  succeeded: 4\n  skipped: 0\n  duration: 1s 234ms", C0),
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
    # surefire's line for one class is no total: the class may have passed on its rerun
    ("surefire_class_line", "Tests run: 3, Failures: 1, Errors: 0, Skipped: 0, Time elapsed: 0.052 s", V100),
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
         "Executed 5 tests, with 1 failure", "Test run with 3 tests failed after 1 s", "BUILD FAILED in 4s", "** TEST FAILED **", "2 FAILED TESTS"]


@pytest.mark.parametrize("form", FORMS)
def test_the_first_look_misses_nothing(form):
    checked = 0
    for text in (form, form.lower(), form.upper(), form.title()):
        for lead in ("", "  ", "[api] ", "web:test: ", "\u274c ", "x "):
            line = lead + text
            read_by = [evidence._FAILURE_MARKERS.search(line), evidence._failing_total(line), evidence._TESTS_FAILED.search(line),
                       evidence._BARE_BEHIND_LABEL.search(line), evidence._FAILED_LINE.match(line), (evidence._count_list(line) or (0, 0))[1]]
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
     "Test Suites: 1 passed, 1 total\nTests:       5 passed, 5 total"), T, C0),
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
     sh("npm test", "unit suite FAILED, continuing ... ok"), T, V100),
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
     "[main 1a2b3c4] Retry when tests failed\n 2 files changed, 8 insertions(+)"), T, S50),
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
     "[1/2] Build failed, retrying\nvite v5.2.0 building for production...\n\u2713 built in 1.23s"), BUILD, V100),
    ("a_failed_build_in_the_call_of_a_passing_test_run",
     sh("npm test",
     "Build failed\nPASS ./a.test.js\n\nTest Suites: 1 passed, 1 total\nTests:       5 passed, 5 total"), T, V100),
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
