"""Which commands count as evidence, and how a run's result is read.

A command counts as evidence for a claim type when one of its pipeline
stages starts a matching program: `cd app && npm test` runs the tests,
`grep -rn pytest src` does not. Patterns are matched against the stage
after shell.normalize_stage has dropped env assignments, wrappers and
the directory part of the program path.
"""

from __future__ import annotations

import bisect
import collections
import functools
import re
from typing import NamedTuple

from .checkshape import HERE_ON_PATH
from .models import ClaimType
from .shell import (
    QuotedParts, command_words, normalize_stage, program, readings, split_statements, ungrouped,
    wrapper_inner,
)

COMMAND_EVIDENCE: dict[ClaimType, re.Pattern] = {
    ClaimType.TESTS_PASS: re.compile(
        r"pytest\b|python\s+-m\s+(?:pytest|unittest)\b"
        r"|npm\s+(?:run\s+)?test\b|npm\s+t\b|(?:npx|yarn|pnpm|bun)\s+(?:run\s+)?"
        r"(?:test|jest|vitest|mocha|playwright\s+test)\b"
        r"|node\s+(?:\S+\s+)*?--test\b|deno\s+test\b|bun\s+test\b"
        r"|jest\b|vitest\b|mocha\b|go\s+test\b|cargo\s+(?:test|nextest)\b"
        r"|rspec\b|phpunit\b|dotnet\s+test\b|mvn\s+test\b|tox\b|nox\b"
        r"|gradlew?\s+test\b|mix\s+test\b|swift\s+test\b|ctest\b",
        re.IGNORECASE,
    ),
    ClaimType.BUILD_OK: re.compile(
        r"npm\s+run\s+build\b|(?:npx|yarn|pnpm|bun)\s+(?:run\s+)?build\b"
        r"|node\s+(?:\S*[\\/])?build\.[cm]?[jt]s\b"
        r"|cargo\s+build\b|go\s+build\b|make\b|dotnet\s+build\b"
        r"|mvn\s+(?:package|compile|install)\b|gradlew?\s+(?:build|assemble)\b"
        r"|vite\s+build\b|webpack\b|tsc\b.*(?:-b|--build)"
        r"|docker\s+build\b|python\s+-m\s+build\b",
        re.IGNORECASE,
    ),
    ClaimType.LINT_OK: re.compile(
        r"eslint\b|ruff\s+(?:check|format)\b|flake8\b|pylint\b"
        r"|golangci-lint\b|cargo\s+clippy\b|npm\s+run\s+lint\b"
        r"|(?:npx|yarn|pnpm)\s+(?:run\s+)?(?:lint|eslint)\b|biome\s+(?:check|lint)\b"
        r"|python\s+-m\s+(?:ruff|flake8|pylint)\b",
        re.IGNORECASE,
    ),
    ClaimType.TYPECHECK_OK: re.compile(
        r"mypy\b|pyright\b|tsc\b|npm\s+run\s+type-?check\b"
        r"|(?:npx|yarn|pnpm)\s+(?:run\s+)?(?:type-?check|tsc)\b|ty\s+check\b"
        r"|python\s+-m\s+mypy\b",
        re.IGNORECASE,
    ),
    ClaimType.COMMIT_MADE: re.compile(r"git\s+commit\b", re.IGNORECASE),
    ClaimType.PUSHED: re.compile(r"git\s+push\b", re.IGNORECASE),
    # Deploy-type commands: the whole list, kept short on purpose.
    ClaimType.DEPLOYED: re.compile(
        r"(?:(?:npx|bunx|pnpm\s+dlx|yarn)\s+)?"
        r"(?:wrangler\s+(?:pages\s+)?deploy\b|wrangler\s+publish\b"
        r"|vercel\s+(?:deploy\b|--prod\b)|netlify\s+deploy\b)"
        r"|gh\s+release\s+create\b"
        r"|(?:python\s+-m\s+)?twine\s+upload\b"
        r"|(?:npm|pnpm|yarn)\s+publish\b"
        r"|(?:rsync|scp)\b.*\s['\"]?(?:[^\s@:'\"]+@)?[A-Za-z0-9][\w.-]+:",  # to a host
        re.IGNORECASE,
    ),
}

# Checks whose result says something about the code: tests, builds, lint,
# type checks. Masking their exit code is a gaming signal.
CHECK_TYPES = frozenset({
    ClaimType.TESTS_PASS, ClaimType.BUILD_OK,
    ClaimType.LINT_OK, ClaimType.TYPECHECK_OK,
})

# Framework-specific hard failure markers. A bare FAILED counts only in
# capitals (pytest's marker); a capital FAIL at a line start followed by ":",
# a space or the line end (go test "--- FAIL:" and "FAIL pkg", jest
# "FAIL src/a.test.js"); FAIL_FAST=0 or "Failure" in prose do not match.
#
# A count of failed tests ("N failed", "N failures", "N failing") is a failure
# only in the line a runner writes itself, at a line start, as for errors
# below: tested code, a test title, a commit subject or a report print such
# words beside a number in a passing run ("retries 2 failed requests"), and
# none of that is a failure. The runner lines read: a whole line of counts
# (pytest's summary, mocha's "N failing", playwright's "N failed"), jest's and
# vitest's Tests lines, the rspec, jasmine, mix and XCTest counts ("5
# examples, 1 failure"), gradle's "N tests completed, N failed", cargo
# nextest's Summary line, cypress's "N of M failed", ctest's "N tests failed
# out of M", AVA's "N tests failed" line and swift-testing's "Test run with N
# tests failed". A zero count is no failure (cargo "0 failed", ctest "0 tests
# failed"); "Tests failed" with no count before it reads anywhere. What these
# markers find is a doubt, not yet a failure ("whose word a failure is", below).
#
# A count of errors is a failure only in the line a runner writes itself, at a
# line start: the code under test, a test title, a commit subject or a compiler
# line that make echoes print the word "error" beside a number in a passing run,
# and none of that is a failure. The runner lines read: pytest's summary
# ("4 passed, 1 error in 0.12s") and its "!!! .. !!!" banner when the session
# stopped, "ERROR collecting", vitest's "Errors  1 error", unittest's
# "(errors=1)", "Found N errors" (ruff, tsc, mypy), eslint's "N problems
# (N errors,", pyright's "N errors, N warnings, N informations", MSBuild's
# "N Error(s)", rustc's "error[E0425]:" and cargo's own "error: could not
# compile", "error: test failed" and "error: aborting due to", a coverage
# threshold vitest or jest reports as not met, phpunit's "ERRORS!" and
# "FAILURES!", rspec's errors outside examples, dotnet's "Failed!  - Failed:",
# make's "*** .. Error N". A lint fixer's own count of what it fixed is no
# failure here (ruff "Fixed 2 errors.", "Found 3 errors (3 fixed, 0 remaining).").
# Both patterns begin a line with blanks, then `=` and blanks only when an `=` is there: blanks, any
# `=`, blanks again split one long line of blanks every way before it failed (square time). A count
# list stops at the one item that begins its tail and never gives an item back, so a long list that
# does not end as a summary is read once, not once per item.
_RUNNER_ERROR_LINE = (
    r"^[ \t]*(?:=+[ \t]*)?(?:(?![1-9]\d* errors?\b)\d+ \w+, )*+[1-9]\d* errors?(?:, \d+ \w+)*+ in \d+(?:\.\d+)? ?s(?:econds)?\b"
    r"|^!{3,} .* !{3,}[ \t]*$"
    r"|^[_ ]*ERROR collecting\b|^=+ ERRORS =+[ \t]*$"
    r"|^[ \t]*Errors[ \t]+[1-9]\d* errors?\b"
    r"|^(?:FAILED )?\((?:(?!errors=[1-9])\w+=\d+, )*+errors=[1-9]\d*(?:, \w+=\d+)*+\)[ \t]*$"
    r"|^Found [1-9]\d* errors?\b(?! \(\d+ fixed, 0 remaining\))"
    r"|^(?:[^\w\s]+[ \t]*)?[1-9]\d* problems? \([1-9]\d* errors?,"
    r"|^[1-9]\d* errors?, \d+ warnings?, \d+ informations?\b"
    r"|^[ \t]*[1-9]\d* Error\(s\)"
    r"|^error\[E\d+\]:|^error: (?:could not compile|test failed|aborting due to)\b"
    r"|^ERROR: Coverage for \w+ \(|^Jest: \"[^\"]*\" coverage threshold for \w+ \("
    r"|^(?:ERRORS|FAILURES)![ \t]*$"
    r"|^\d+ examples?, \d+ failures?, [1-9]\d* errors? occurred outside of examples"
    r"|^Failed![ \t]+-[ \t]+Failed:[ \t]*[1-9]"
    r"|^make(?:\[\d+\])?: \*\*\* .*\bError [1-9]\d*"
)
_RUNNER_FAILED_LINE = (
    r"^[ \t]*(?:=+[ \t]*)?(?:(?![1-9]\d* (?:failed|failing)\b)\d+ \w+, )*+[1-9]\d* (?:failed|failing)(?:, \d+ \w+)*+"
    r"(?:[ \t]+in \d+(?:\.\d+)? ?s(?:econds)?\b.*|[ \t]+\([^()\n]*\))?[ \t=\r]*$"
    r"|^[ \t]*(?:Test Suites|Test Files|Tests):?[ \t]+(?:(?![1-9]\d* failed\b)\d+ \w+(?:,| \|) )*+[1-9]\d* failed\b"
    r"|^[ \t]*(?:\d+ (?!(?:examples?|specs?|tests?), [1-9]\d* failures?\b)\w+, )*+\d+ (?:examples?|specs?|tests?), [1-9]\d* failures?\b"
    r"|^[ \t]*Executed \d+ tests?, with [1-9]\d* failures?\b"
    r"|^[ \t]*\d+ tests? completed, [1-9]\d* failed\b"
    r"|^[ \t]*Summary \[[^\]\n]*\] \d+ tests? run: (?:(?![1-9]\d* failed\b)\d+ \w+, )*+[1-9]\d* failed\b"
    r"|^[^\w\n]*[1-9]\d* of \d+ failed\b"
    r"|^\d+% tests passed, [1-9]\d* tests? failed out of \d+"
    r"|^[ \t]*[1-9]\d* tests? failed[ \t\r]*$"
    r"|^[^\w\n]*Test run with \d+ tests? failed after\b"
    # Counts in brackets after a leading count (cucumber "5 scenarios (1 failed,
    # 4 passed)"); a count before the failed one is never a failed word, so the
    # line splits one way only.
    r"|^[ \t]*\d+ \w+ \((?:\d+ (?!fail)\w+(?:,| \|) )*[1-9]\d* (?:failed|failing|failures?)"
    r"(?:(?:,| \|) \d+ \w+)*\)[ \t]*$"
    r"|^[ \t]*(?:\d+ \w+ passed, )+[1-9]\d* failed(?:, \d+ \w+)*[ \t]*$"  # behave
    r"|^#[ \t]+failed [1-9]\d* of \d+ tests?\b"  # tap
)
_FAILURE_MARKERS = re.compile(
    r"(?-i:" + _RUNNER_FAILED_LINE + r")"
    r"|(?-i:\bFAILED\b)|(?<!\d[ \t])\bTests?[ \t]+failed\b|\bBUILD[ \t]+FAILED\b"
    r"|test result: FAILED"
    r"|^\S*[ \t]*fail[ \t]+[1-9]\d*[ \t]*$"
    r"|(?-i:^(?:--- )?FAIL(?::|\s|$))"
    r"|(?-i:" + _RUNNER_ERROR_LINE + r")",
    re.IGNORECASE | re.MULTILINE,
)

# -- whose word a failure is ---------------------------------------------------------
# A printed failure counts against a claim only when it is the check's own word: a runner's
# totals in their whole shape (its own words, up to where the runner ends the line), or a
# failure block (mocha's passing and failing counts, playwright's failed count with its list or
# its passed count, bun's counts with the line that closes them, ava's count under its rule), at
# a line start or behind a wrapper's label, in a form that a runner of the call prints. Such
# totals count every time they are printed: two modules or two packages each have their own.
# Everything else that looks like a failure (the markers above, a tool's last words, a total
# inside a sentence, a JSON message, a print the runner itself marks as captured) may be a
# test's title, a log line or a quoted text. It is a doubt, and three things decide it:
# - What the line is. The line of a test that passed, a test's name, a zero count, the script
#   line a package runner shows and git's own line for a commit say nothing about the run.
# - What stands after it. A passing run closes with its own clean total, and what its tests
#   print stands before that; so a clean end settles a doubt about the same kind of check.
# - Who can have printed it. When every program of the call is a runner whose totals are known,
#   its own failure would be in a total, so a clean total settles every other word. When a
#   script ran, a line that says FAILED ("unit: FAILED", "The upload FAILED because ..") may be its
#   verdict on another check: nobody can tell, and the claim is left unverified, neither proven
#   nor contradicted, whatever stands after the line (see "the net"). So it is when another
#   statement of the call may have printed the line, or when the word stands inside a sentence
#   and nothing clean follows.
# Weaker words (a verdict in small letters, a cross, a ratio, a crash: see below) never contradict a
# claim. They are settled in the same way, and when nothing settles them the claim is left open.
_TERMINAL_CONTROL = re.compile(
    # a control string (OSC titles and hyperlinks, DCS, SOS, PM, APC): 7-bit up to its end
    # mark or the line end; 8-bit only with its end mark (without one the byte is a letter
    # read in the wrong code page, and the text after it is shown)
    r"\x1b[\]PX^_][^\x07\x1b\x9c\r\n]*(?:\x07|\x1b\\|\x9c)?"
    r"|[\x90\x98\x9d\x9e\x9f][^\x07\x1b\x9c\r\n\x90\x98\x9d\x9e\x9f]*(?:\x07|\x1b\\|\x9c)"
    # CSI (colours, cursor moves), 7-bit or 8-bit
    r"|(?:\x1b\[|\x9b)[0-?]*[ -/]*[@-~]"
    # any other escape: charset selects, keypad and save modes
    r"|\x1b[ -/]*[0-~]"
    # any other control character, a lone ESC among them (tab, LF and CR stay)
    r"|[\x00-\x08\x0b\x0c\x0e-\x1f\x7f-\x9f]"
)
_SHAPE_START = r"(?<![\w.])"
# A count list starts at a digit, and not right after another count and its
# word; the longest count word the lists below take is 12 letters.
_COUNTS_START = r"(?=\d)" + _SHAPE_START + "".join(r"(?<!\d \w{%d}, )" % n for n in range(1, 13))
_SOME = r"[1-9]\d*"
_END = r"[ \t]*$"
_PYTEST_WORD = r"(?:failed|passed|skipped|deselected|xfailed|xpassed|warnings?|errors?|rerun)"
_PYTEST_TIME = r" in \d+\.\d\d(?:s| seconds)(?: \(\d+:\d\d:\d\d(?:\.\d+)?\))?[ \t]*(?:=+[ \t]*)?$"
_HOLDS_PASSED = r"(?=(?:\d+ (?!passed\b)\w{1,12}, )*+\d+ passed\b)"  # one of the list's counts is of passed tests
_NO_FAILED = r"(?:\d+ (?!failed\b|errors?\b)\w{1,12}, )*+"
_RSPEC_WORD = r"(?:examples?|specs?|tests?)"
_CUKE_WORD = r"(?:scenarios?|steps?)"

# The runners' totals, one row per form: name (a name ending in _w is a second form of the
# same runner), the total that counts a failure, the clean total. Each runs from the
# runner's first word to where the runner ends the line; every list reads its items once.
_TOTALS_FROM_A_COUNT = (
    # pytest's count line ends in its own time (two decimals); a plugin may add its own count
    # word to a list that also counts passed tests
    ("pytest",
     r"(?:\d+ (?!failed\b|errors?\b)" + _PYTEST_WORD + r", )*+" + _SOME + r" (?:failed|errors?)"
     r"(?:, \d+ " + _PYTEST_WORD + r")*+" + _PYTEST_TIME
     + r"|" + _HOLDS_PASSED + _NO_FAILED + _SOME + r" (?:failed|errors?)(?:, \d+ \w{1,12}\b)*+" + _PYTEST_TIME,
     _HOLDS_PASSED + _NO_FAILED + r"\d+ (?!failed\b|errors?\b)\w{1,12} in \d+(?:\.\d+)? ?s(?:econds)?\b[^\n]*$"),
    # rspec, jasmine, mix, bats
    ("rspec",
     r"(?:\d+ (?!" + _RSPEC_WORD + r", [1-9]\d* failures?\b)\w{1,12}, )*+\d+ " + _RSPEC_WORD + r", " + _SOME
     + r" failures?(?:, \d+ \w{1,12}\b)*+(?:[ \t]+\([^()\n]*\))?" + _END
     + r"|\d+ examples?, \d+ failures?, " + _SOME + r" errors? occurred outside of examples" + _END,
     r"(?:\d+ (?!" + _RSPEC_WORD + r", 0 failures\b)\w{1,12}, )*+\d+ " + _RSPEC_WORD
     + r", 0 failures(?:, \d+ \w{1,12}\b)*+(?:[ \t]+\([^()\n]*\))?" + _END),
    ("minitest",
     r"\d+ runs?, \d+ assertions?, (?:" + _SOME + r" failures?, \d+ errors?|\d+ failures?, " + _SOME + r" errors?)"
     r"(?:, \d+ skips?)?" + _END,
     r"\d+ runs?, \d+ assertions?, 0 failures, 0 errors\b[^\n]*$"),
    ("gradle", r"\d+ tests? completed, " + _SOME + r" failed(?:, \d+ skipped)?" + _END, None),
    ("ctest", r"\d+% tests passed, " + _SOME + r" tests? failed out of \d+" + _END,
     r"100% tests passed, 0 tests failed out of \d+"),
    ("cypress", _SOME + r" of \d+ failed \(\d+%\)", None),
    ("cucumber",
     r"\d+ " + _CUKE_WORD + r" \((?:\d+ (?!fail)\w+(?:,| \|) )*+" + _SOME
     + r" (?:failed|failing|failures?)(?:(?:,| \|) \d+ \w+)*+\)" + _END,
     r"\d+ " + _CUKE_WORD + r" \(\d+ passed\)" + _END),
    ("behave",
     r"\d+ (?:features?|" + _CUKE_WORD + r") passed, " + _SOME + r" failed(?:, \d+ \w+)*+" + _END,
     r"\d+ (?:features?|" + _CUKE_WORD + r") passed, 0 failed\b[^\n]*$"),
    ("robot", r"\d+ tests?(?: total)?, \d+ passed, " + _SOME + r" failed(?:, \d+ skipped)?" + _END,
     r"\d+ tests?(?: total)?, \d+ passed, 0 failed\b[^\n]*$"),
    ("eslint", _SOME + r" problems? \(" + _SOME + r" errors?, \d+ warnings?\)" + _END, None),
    ("pyright", _SOME + r" errors?, \d+ warnings?, \d+ informations?" + _END, None),
    ("msbuild", _SOME + r" Error\(s\)" + _END, None),
    # runners whose failed count is a bare count: only the clean total has a shape
    ("playwright", None, _SOME + r" passed(?: \(\d+(?:\.\d+)?(?:ms|s|m|h)\))?" + _END),
    ("mocha", None, _SOME + r" passing(?: \([^()\n]*\))?" + _END),
    ("ava", None, _SOME + r" tests? passed" + _END),
    ("bun", None, r"0 fail" + _END),
    # a hand-written runner: one line of counts, passed and failed among them
    ("list",
     _HOLDS_PASSED + r"(?:\d+ (?!failed\b|failing\b)\w{1,12}, )*+" + _SOME + r" failed(?:, \d+ \w{1,12}\b)*+" + _END,
     _HOLDS_PASSED + r"(?:(?:0 (?:failed|errors?|failures?)"
     r"|\d+ (?!failed\b|failing\b|errors?\b|failures?\b)\w{1,12})(?:, |[ \t]*$))++$"),
)
_TOTALS_FROM_A_WORD = (
    ("jest",
     r"(?:Test Suites|Tests):[ \t]+(?:\d+ (?!failed\b)\w+, )*+" + _SOME + r" failed, (?:\d+ \w+, )*+"
     r"(?:\d+ of )?\d+ total" + _END,
     r"(?:Test Suites|Tests):[ \t]+(?:(?:0 failed|\d+ (?!failed\b)\w+), )++(?:\d+ of )?\d+ total" + _END),
    ("vitest",
     r"(?:Test Files|Tests)[ \t]+(?:\d+ (?!failed\b)\w+ \| )*+" + _SOME + r" failed(?: \| \d+ \w+)*+ \(\d+\)" + _END
     + r"|Errors[ \t]+" + _SOME + r" errors?" + _END,
     r"(?:Test Files|Tests)[ \t]+(?:\d+ (?!failed\b)\w+ \| )*+\d+ (?!failed\b)\w+ \(\d+\)" + _END),
    ("pest",
     r"Tests:[ \t]+(?:\d+ (?!failed\b)\w+, )*+" + _SOME + r" failed(?:, \d+ \w+)*+ \(\d+ assertions?\)" + _END,
     r"Tests:[ \t]+(?:\d+ (?!failed\b)\w+, )*+\d+ (?!failed\b)\w+ \(\d+ assertions?\)" + _END),
    # surefire's TOTAL line. Its line for one class goes on with a time: a class that failed
    # and passed on surefire's own rerun has a failure there and none in the total.
    ("maven",
     r"Tests run: \d+, (?:Failures: " + _SOME + r", Errors: \d+|Failures: \d+, Errors: " + _SOME + r"), "
     r"Skipped: \d+(?:, Flakes: \d+)?" + _END,
     r"Tests run: \d+, Failures: 0, Errors: 0, Skipped: \d+(?:, Flakes: \d+)?" + _END + r"|BUILD SUCCESS" + _END),
    ("phpunit",
     r"Tests: \d+, Assertions: \d+, (?:Errors: \d+, )?(?:Errors|Failures): " + _SOME
     + r"(?:, [A-Z][\w ]{1,24}: \d+)*+\.?" + _END + r"|(?:ERRORS|FAILURES)!" + _END,
     r"OK \(\d+ tests?, [^()\n]*\)" + _END + r"|OK, but [^\n]*$"),
    # unittest's OK counts under its "Ran N tests in" line only (_RAN_TESTS)
    ("unittest", r"FAILED \([a-z ]{1,30}=\d+(?:, [a-z ]{1,30}=\d+)*+\)" + _END,
     r"OK(?: \([a-z ]{1,30}=\d+(?:, [a-z ]{1,30}=\d+)*+\))?" + _END),
    ("xctest",
     r"Executed \d+ tests?, with (?:\d+ tests? skipped and )?" + _SOME + r" failures?(?: \(\d+ unexpected\))?"
     r"(?: in [\d.]+ \([\d.]+\) seconds)?" + _END,
     r"Executed \d+ tests?, with (?:\d+ tests? skipped and )?0 failures\b[^\n]*$"),
    ("swift", r"Test run with \d+ tests?(?: in \d+ suites?)? failed after\b",
     r"Test run with \d+ tests?(?: in \d+ suites?)? passed after\b"),
    ("nextest",
     r"Summary \[[^\[\]\n]*\][ \t]+(?:\d+/)?\d+ tests? run: (?:\d+ (?!failed\b)\w+(?: \([^()\n]*\))?, )*+" + _SOME + r" failed\b",
     r"Summary \[[^\[\]\n]*\][ \t]+(?:\d+/)?\d+ tests? run: "
     r"(?:\d+ (?!failed\b|timed\b|exec\b)\w+(?: \([^()\n]*\))?(?:, |[ \t]*$))++$"),
    ("cargo", r"test result: FAILED\.", r"test result: ok\."),
    ("rust", r"error(?:\[E\d+\]:|: (?:could not compile|test failed|aborting due to)\b)", None),
    ("dotnet", r"Failed![ \t]+-[ \t]+Failed:[ \t]*" + _SOME + r"\b|Test Run (?:Failed|Aborted)\." + _END,
     r"Passed![ \t]+-[ \t]+Failed:[ \t]*0\b|Test Run Successful\." + _END),
    # ruff, mypy, tsc, eslint formatters: the count, then only the tool's own second count,
    # file count, place or fixer's count (a fixer that left nothing is no failure)
    ("found",
     r"Found " + _SOME + r" errors?(?![ \t]*$)(?:(?:,| and) \d+ warnings?)?"
     r"(?: in \d+ files?(?: \([^()\n]*\))?| in (?:(?!Found \d)[^\n])*?\.\w{1,6}:\d+"
     r"| \(\d+ fixed, " + _SOME + r" remaining\))?\.?(?:[ \t]+Watching for file changes\.)?" + _END, None),
    ("found_alone", r"Found " + _SOME + r" errors?" + _END, None),
    ("found_w", r"Found \d+ warnings? and " + _SOME + r" errors?\.?" + _END, None),  # oxlint
    ("ty", r"error\[[a-z][\w-]*\]:", None),
    ("maven_w", r"BUILD FAILURE" + _END, None),
    ("coverage",
     r"ERROR: Coverage (?:for \w+ \(|failure: )|Jest: \"[^\"\n]*\" coverage threshold for \w+ \("
     r"|FAIL Required test coverage of\b", None),
    ("go",
     r"FAIL[ \t]+\S+[ \t]+(?:\d+(?:\.\d+)?s|\[(?:build|setup) failed\])" + _END
     + r"|--- FAIL: \S+(?: \(\d+(?:\.\d+)?s\))?" + _END,
     r"ok[ \t]+\S+[ \t]+(?:\d+(?:\.\d+)?s|\(cached\))"),
    # jest's and vitest's FAIL line: a script file, or any file named after a test
    ("jest_w",
     r"FAIL[ \t]+(?:\S+[ \t]+)?\S+\.(?:[cm]?[jt]sx?|vue|svelte)"
     r"(?:[ \t]+(?:\(\d+(?:\.\d+)? ?m?s\)|[>\u203a\[][^\n]*))?" + _END
     + r"|FAIL[ \t]+(?=\S*(?:test|spec))\S*\.[a-z]\w{0,9}" + _END, None),
    ("node",
     r"#[ \t]+failed " + _SOME + r" of \d+ tests?\b|[#\u2139][ \t]+fail[ \t]+" + _SOME + _END
     + r"|# FAIL:[ \t]+" + _SOME + _END + r"|\u2716[ \t]+failing tests:" + _END,
     r"[#\u2139][ \t]+fail[ \t]+0" + _END + r"|#[ \t]+failed 0 of \d+ tests?\b|# FAIL:[ \t]+0" + _END
     + r"|# ok" + _END),  # tape's last line
    ("gradle_w", r"BUILD FAILED(?: in [\w. ]{1,40})?" + _END, r"BUILD SUCCESSFUL\b"),
    ("deno", r"FAILED \| \d+ passed(?: \([^()\n]*\))? \| " + _SOME + r" failed\b",
     r"ok \| \d+ passed(?: \([^()\n]*\))? \| 0 failed\b"),
    ("karma", r"Executed \d+ of \d+ \(" + _SOME + r" FAILED\)|TOTAL: " + _SOME + r" FAILED\b",
     r"Executed \d+ of \d+ SUCCESS\b|TOTAL: \d+ SUCCESS\b"),
    ("xcode", r"\*\* TEST FAILED \*\*", r"\*\* TEST SUCCEEDED \*\*"),
    ("bazel", r"(?<!\S)//\S+[ \t]+(?:\([^()\n]*\)[ \t]+)?FAILED in \d", None),
    ("pytest_w", r"(?<!=)=+ ERRORS =+" + _END + r"|_+ ERROR collecting (?:(?!ERROR collecting )[^\n])*_" + _END, None),
    ("tox", r"(?<!\S)\S+: FAIL (?:\S )?code \d+ \([^()\n]*\)" + _END + r"|evaluation failed :\(", r"congratulations :\)"),
    ("nox", r"nox > Session \S+ failed\b", r"nox > Session \S+ was successful\b"),
    ("cypress_w", None, r"All specs passed!"),
    ("gtest", None, r"\[  PASSED  \] \d+ tests?\."),
)


def _totals(side: int) -> re.Pattern[str]:
    """One pattern for every failing (side 1) or clean (side 2) total, a named group per row."""
    def rows(table):
        return "|".join(f"(?P<{row[0]}>{row[side]})" for row in table if row[side])
    return re.compile(_COUNTS_START + r"(?:" + rows(_TOTALS_FROM_A_COUNT) + r")"
                      r"|" + _SHAPE_START + r"(?:" + rows(_TOTALS_FROM_A_WORD) + r")")


_FAILING_TOTAL, _CLEAN_TOTAL = _totals(1), _totals(2)
# pytest's stop banner in its own words, and make's error line (each end is looked for once
# per line, see _failing_total)
_STOP_BANNER = re.compile(r"(?<![!\w])!{3,} (?:[\w.]*Interrupted: |stopping after |KeyboardInterrupt\b|[\w.]*Exit: )")
_MAKE_STOP = re.compile(r"(?<![\w.-])g?make(?:\[\d+\])?: \*\*\* ")
_MAKE_ERROR = re.compile(r"\bError [1-9]")
# Runners print their totals at their first column, so an indented total is a title in a list
# (unless the clean totals stand at that column too). These runners indent theirs, and print
# the line named here right before or after it; a mark or a tab before the total does too.
_STANDS_BESIDE = {
    "vitest": re.compile(r"[ \t]*(?:Test Files|Tests|Errors)[ \t]"),
    "pest": re.compile(r"[ \t]*Duration:"),
    "msbuild": re.compile(r"[ \t]*\d+ Warning\(s\)"),
    "nextest": re.compile(r"[ \t]*-{4}"),
    "xctest": re.compile(r"[ \t]*(?:Test Suite '|Executed \d)"),
    "cypress": re.compile(r"[ \t]*\u2514"),  # the table's last border
}
_MARKS_ONLY = re.compile(r"[^\w\"'`(\[{<+-]*")
_OWN_MARK = re.compile(r"(?<![ \t])[ \t]+[^\w\s\"'`(\[{<+\-:|\])}>#\u2502]+$")  # a cross before a total
_MAVEN_LEVEL = re.compile(r"\[(?:INFO|WARNING|ERROR)\]$")  # Maven's own mark on every line it writes
_RAN_TESTS = re.compile(r"\bRan \d+ tests?(?: in \d|\.)")
# A wrapper's label starts at the first column and ends in a mark or a stamp (a time, a date,
# a build step's seconds). A source place ("a_test.go:12:", "sync.py:42") is where a log
# line comes from, not a label.
_STAMP = r"\d+(?:[-:.,T/]\d+)+(?:Z|[+-]\d\d:?\d\d)?"
_ANY_STAMP = re.compile(r"(?<![\w.])" + _STAMP + r"(?!\w)")
_LABEL_END = re.compile(r"[:|\])}>#\u2502]$|(?<![^\s\[(])" + _STAMP + r"$")
_SOURCE_PLACE = re.compile(r"\.[A-Za-z]\w*:\d+(?::\d+)?:?$")
_INDENTED_PART = re.compile(r"\S[ \t]{3,}[^\s|\u2502]")  # past an indent the runner's own text begins ("web:   [a] ")
_LABEL_MOST = 200  # characters
# A label in a column of its own, its names right-aligned ("     api \u2502 "); a bare number is a source line's.
_RIGHT_ALIGNED = re.compile(r"[ \t]+(?!\d+[ \t]*[|\u2502])[\w.@/-]+[ \t]*[|\u2502]")
_VERSION = re.compile(r"(?<![^\s\[(])v?\d+\.\d+\.\d{1,3}$")  # a tool's name and version are no label, a date is
_LINE_MOST = 120  # characters of a printed line that a reason shows
_NAMES = re.compile(r"[\w@.~/-]+")
_WORD = re.compile(r"\S+")
# The first look at a line, so that a long log full of the word "error" is read fast: a
# failure word beside a count, or one of the words the patterns here read. Nothing they read
# as a failure lacks one of these (a test holds them to it, in every letter case).
_FAILURE_WORDS = ("fail", "error", "!!!", "coverage threshold", "aborted", "exit code", "not complete",
                  "build stopped", "reformatted", "issue", "problem", "violation")
_FAILURE_CAPITALS = ("FAIL", "ERRORS", "ERROR collecting", "!!!")
_FAILURE_SIGN = re.compile(  # read on the line in small letters
    r"coverage threshold|test run aborted|exit code:? [1-9]|^\s*fail(?:ed|ures?|ing)\b"
    r"|error(?:\[[\w-]+\]:| [a-z]{1,6}\d{3})|error: (?:could|test|aborting|coverage)"
    r"|\d[ \t]+(?:[\w/]+[ \t]+){0,2}(?:fail|error)"
    r"|(?:fail(?:ed|ing|ures?|s)?|errors?)(?:[ \t]+[a-z]{1,12})?[ \t]*(?:[:=|\u2502\u203a\u2192>-]{1,3}[ \t]*)?[1-9]"
    r"|tests?[ \t]+failed|run[^\n]{0,60}failed"
    r"|(?:build|building|compilation|compile|compiling|bundling|bundle|generation|lint|linting|check|checking|format"
    r"|formatting|analysis|type|style)[ \t]+"
    r"(?:has[ \t]+)?(?:fail|error)|failed to (?:compile|build|bundle|solve)|error during|with errors|not complete"
    r"|build stopped|failed:[ \t]+\S+#|\[!\]|\[error\]|errors were emitted|be reformatted|^[ \t]*\d+ issues?:"
    r"|failing tests:|evaluation failed|style issues|found \d+ problems?,|violations?, [1-9]|(?<!\.)\.{10,}(?:\([^()\n]*\))?failed")
_PASS_WORD = re.compile(r"pass|\bok\b|success|succeeded|\b0 fail|fail\w*[^\w\n]{1,20}(?:\w+[^\w\n]{1,20})?0\b|\bno (?:errors|failures)\b"
                        r"|congratulations|^done \d", re.IGNORECASE)
# The line of a test that passed, or that only names the test about to run, in the runners'
# own marks.
_PASS_MARK = re.compile(r"(?:^|[ \t])(?:[\u2713\u2714\u221a\u2705]|\(pass\))(?=[ \t\ufe0f])")
_TASK_MARK = re.compile(r"[\u2713\u2714\u221a\u2705]\ufe0f?[ \t]+[\w@./:-]+:[ \t]")  # a wrapper's, before a package's name
_FAIL_MARK = re.compile(r"[\u00d7\u2715\u2716\u2717\u2718\u274c]|\(fail\)")
_ENDS_PASSED = re.compile(r"[ \t]PASSED(?:[ \t]+\[[ \d]+%\])?[ \t]*$|\.\.\.[ \t]*ok(?:[ \t]+\([^()\n]*\))?[ \t]*$")
_STARTS_PASSED = re.compile(
    r"[ \t]*ok[ \t]+(?:-[ \t]+)?[^\s\d]"
    r"|(?:[^\n]{0,200}?[:|\])>\dZ][ \t]++|[ \t]*+)(?:ok[ \t]+\d+[ \t]+\S|PASSED[ \t]+\S+::|PASS[ \t]+\S*[\w-]\.\w"
    r"|--- PASS: |=== (?:RUN|PAUSE|CONT|NAME)[ \t]|# Subtest: |\[ +OK +\]|\[ RUN +\])"
    r"|[ \t]*Passed [^\n]*\[<?[ \t]*\d[^\[\]\n]*\][ \t]*$")  # dotnet: the brackets hold a time
# Forms the markers above read that are no whole total: which runner's, when one prints it.
# (pytest's line for one test names a failure only when FAILED or ERROR ends it, right after
# the test's name.)
_BARE_FORM = re.compile(
    r"[ \t]*(?:(?P<ava>[1-9]\d* tests? failed[ \t]*$)|(?P<playwright>[1-9]\d* failed[ \t]*$)"
    r"|(?P<mocha>[1-9]\d* failing[ \t]*$)"
    r"|(?P<jest>(?:Test Suites|Tests):[ \t])|(?P<vitest>(?:Test Files|Tests)[ \t])|(?P<go>FAIL[ \t]*$)"
    r"|(?P<pytest>FAILED \S+\.py\b|\S+\.py::\S*[ \t]+(?:FAILED|ERROR)(?:[ \t]+\[[ \d]+%\])?[ \t]*$)"
    r"|(?P<gtest>\[  FAILED  \]|[1-9]\d* FAILED TESTS?\b)"
    r"|(?P<list>" + _HOLDS_PASSED + r"))")
# Behind a label only these: one count with the runner's own indent past the label's blank
# (mocha, playwright, ava), FAIL alone (go), "FAIL: name" and "FAIL name" (automake, scripts).
_BARE_BEHIND_LABEL = re.compile(
    r"(?<=[ \t]{3})[1-9]\d* (?:failed|failing|tests? failed)[ \t]*$|(?<=[ \t])(?P<word>FAIL)(?::?[ \t]+\S+)?[ \t]*$")
_FAIL_LINE = re.compile(r"[ \t]+(?P<word>FAIL)(?::|[ \t])[^\n]*")  # the same with a name of many words, see _doubt
_PASS_LINE = re.compile(r"[ \t]+(?:PASS(?:ED)?|OK|ok)(?::|[ \t]|$)")
_MOCHA_FAILING = re.compile(r"(?<![\w.])[1-9]\d* failing[ \t]*$")
_MOCHA_BEFORE = re.compile(r"(?<![\w.])\d+ (?:passing|pending)(?: \([^()\n]*\))?[ \t]*$")
_BUN_FAIL = re.compile(r"(?<![\w.])[1-9]\d* fail[ \t]*$")
_BUN_CLOSE = re.compile(r"(?<![\w.])Ran \d+ tests? across \d+ files?\.")
_FAILED_COUNT = re.compile(r"(?<![\w.])[1-9]\d* (?:tests? )?failed[ \t]*$")
_LISTED_TEST = re.compile(r"(?<!\S)\S+:\d+:\d+ [\u203a>] ")  # playwright: "a.spec.ts:3:1 > signs in"
_TIMED_PASSED = re.compile(r"(?<![\w.])\d+ passed \(\d+(?:\.\d+)?(?:ms|s|m|h)\)[ \t]*$")
_AVA_RULE = re.compile(r"(?:^|[ \t])\u2500[ \t]*$")

# -- the last words of the tools that build, lint or check types ------------------------
# They end a run with a line in their own words, not with a count of tests: per kind of check
# the words of a failed end and those of a clean end, in any letter case, past a label, a mark
# or a few words ("ESM Build failed"). A clean end settles a failure of its own kind only: a
# build that passed on its second try is clean, a build that failed before the tests passed
# is still a build that failed.
_TESTS, _BUILD = frozenset({ClaimType.TESTS_PASS}), frozenset({ClaimType.BUILD_OK})
_STATIC = frozenset({ClaimType.LINT_OK, ClaimType.TYPECHECK_OK})
_COMPILED = _BUILD | _STATIC  # what a compiler's error speaks of
_OF_TESTS = r"tests?|specs?|suites?|cases?|assertions?|examples?|scenarios?"
_COUNTED = r"(?:" + _OF_TESTS + r"|checks?|steps?|files?)"  # said of other things than tests too
_BUILD_FAILED = re.compile(
    # vite, tsup, parcel, rsbuild, dotnet, next, gradle, xcodebuild, most scripts; bazel; ninja
    r"\bbuild(?:ing)?[ \t]+(?:has[ \t]+)?failed\b"
    r"|\bbuild[ \t]+(?:did[ \t]+not[ \t]+complete|stopped|error[ \t]+occurred)\b|\berror[ \t]+during[ \t]+build\b"
    r"|(?<!err! )\bbuild[ \t]+error\b(?=[ \t]*(?:$|[:.!]))"  # tsup's types, nuxt
    r"|\b(?:build|compilation|compile|bundle|bundling|done|completed|finished)\b[^\n]{0,40}?\bwith[ \t]+(?:[1-9]\d*[ \t]+)?errors?\b"
    r"|\bfailed[ \t]+to[ \t]+(?:compile|build|bundle|solve)\b"
    r"|\b(?:compilation|compile|compiling|bundling|bundle(?:[ \t]+generation)?)[ \t]+failed\b"
    r"|\bcompiled[ \t]+with[ \t]+(?:[1-9]\d*[ \t]+)?errors?\b"  # webpack
    r"|(?:^|[ \t])\[!\][ \t]+(?:\([^()\n]*\)[ \t]+)?\w*error\b"  # rollup
    r"|(?:^|[ \t])[\u2718\u2716x][ \t]+\[error\][ \t]",  # esbuild
    re.IGNORECASE)
_BUILT = re.compile(
    r"\bbuilt in \d|\bcompiled[ \t]+(?:successfully\b|with[ \t]+(?:[1-9]\d*[ \t]+)?warnings?\b)"
    r"|\bbuild (?:succeeded|success(?:ful)?|completed?|finished)\b(?![^\n]{0,60}\b(?:with|[1-9]\d*)[ \t]+errors?\b)"
    r"|\bbundle generation complete\b|\bsuccessfully (?:built|compiled|bundled|tagged|installed)\b|\bdone building\b"
    r"|\bbundled \d+ms\b|\bcompiled \d+ modules?\b|\bbuild files have been written to\b|\[success\][ \t]+total time\b"
    r"|\bgenerating static pages \((\d+)/\1\)|\bfinalizing page optimization\b"  # next
    r"|^[ \t]*created \S[^\n]* in \d"  # rollup
    r"|^[ \t]*(?:[^\w\s]+[ \t]*)?done in \d"  # esbuild; yarn prints it for a command that passed
    r"|^[ \t]*finished [^\n]*\btarget\(s\) in \d",  # cargo
    re.IGNORECASE)
_CHECK_FAILED = re.compile(
    r"\b(?:lint(?:ing)?|type[ -]?check(?:ing)?|format(?:ting)?(?:[ \t]+check)?|analysis)[ \t]+(?:has[ \t]+)?failed\b"
    r"|\bsome errors were emitted while\b"  # biome
    r"|\bcode style issues (?:were[ \t]+)?found\b"  # prettier
    r"|\b(?:lint|type|style)[ \t]+errors?[ \t]+(?:found|detected)\b"
    r"|\bfound [1-9]\d* problems?, \d+ warnings?\b|\bviolations?, [1-9]\d* serious\b"  # commitlint, swiftlint
    r"|\b[1-9]\d* files? would be reformatted\b"  # ruff format, black
    r"|^[ \t]*[1-9]\d* issues?:[ \t]*$"  # golangci-lint
    r"|^[^\n.]{1,80}\.{10,}(?:\([^()\n]*\))?failed[ \t]*$",  # pre-commit
    re.IGNORECASE)
_TASK_FAILED = re.compile(  # what starts many checks says of one: turbo, nx, a ratio
    r"\bfailed:[ \t]+[\w@./-]+#[\w:.-]+|\brun failed: command\b|\brunning targets? [^\n]{1,80}? failed\b"
    r"|(?<![\w./])[1-9]\d*/\d+[ \t]+(?:targets?|flows?|" + _OF_TESTS + r")[ \t]+failed\b|^[^\w\n]*[1-9]\d*/\d+[ \t]+failed\b",
    re.IGNORECASE)
_CHECKED = re.compile(
    r"\ball checks passed\b|\bsuccess: no issues found\b|\bfound 0 (?:errors?|problems?|issues?|violations?|warnings and 0 errors)\b"
    r"|^[^\w\n]*\d+ problems? \(0 errors?, \d+ warnings?\)|^[ \t]*0 errors?, \d+ warnings?\b|^[ \t]*0 issues\."
    r"|\bno (?:[\w-]+ ){0,3}(?:offenses|problems|issues|errors|warnings|violations)\b(?: or (?:errors|warnings)\b)?"
    r"(?=(?: (?:detected|found))?[.!]?[ \t]*(?:\(|$))|\bchecked \d+ files? in [\d.]+ ?\w+\."
    r"|\b0 (?:type |lint )?errors? found\b|\bsummary: 0 error\(s\)|\ball matched files use prettier\b"
    r"|\b\d+ files? (?:already formatted|(?:would be )?left unchanged)\b", re.IGNORECASE)
_ALL_TASKS = re.compile(  # turbo, nx
    r"\btasks:[ \t]+(\d+) successful, \1 total\b|\bsuccessfully ran targets? ", re.IGNORECASE)
_CLEAN_ENDS = ((_BUILT, _BUILD), (_CHECKED, _STATIC), (_ALL_TASKS, _COMPILED))
_CLEAN_WORD = re.compile(
    r"built in|compiled|build |bundle|created |done (?:in|bui)|finished |static pages|finalizing|checks passed|found|\b0 |\(0 err"
    r"|\bno |checked \d|formatted|unchanged|tasks:|successfully|use prettier|total time", re.IGNORECASE)
# A label that says nothing of who printed the line: a level, the number of a try, a clock and a count of
# tests, a runner's own mark.
_LEVEL = re.compile(r"\[?(?:info|warn(?:ing)?|error|debug|notice|success|done|ready|ok|doctest|T(?: [+~-]\d+)*"
                    r"|(?:attempt|try|retry) #?\d+(?:(?:/| of )\d+)?)\]?:?", re.IGNORECASE)
# One error in a compiler's own words (tsc with no terminal prints nothing after them), go's under
# its "# package" line, and the bare count esbuild and javac end with.
_COMPILE_ERROR = re.compile(r"\berror[ \t]+[A-Z]{1,6}\d{3,5}\b")
_ERROR_COUNT = re.compile(r"^[ \t]*(?:\d+ warnings? and )?[1-9]\d* errors?[ \t]*$")
_GO_ERROR = re.compile(r"(?:vet: )?\S+\.go:\d+:\d+: ")
_FAILED_ENDS = ((_BUILD_FAILED, _BUILD), (_COMPILE_ERROR, _COMPILED), (_ERROR_COUNT, _COMPILED),
                (_CHECK_FAILED, CHECK_TYPES), (_TASK_FAILED, CHECK_TYPES))  # _CHECK_FAILED not in a call of tests only
# A lint or type tool's count of errors in any words ("found 1 error and 0 warnings in 1 file", "Errors: 2"),
# and what else may stand on such a line.
_ERRORS = re.compile(
    r"\([1-9]\d* errors?, \d+ warnings?\)"
    r"|(?<![\w.,])[1-9]\d*[ \t]+(?:[a-z]+[ \t]+)?errors?(?:\(s\))?(?![\w-])"
    r"|\berrors?(?:[ \t]+found)?[ \t]*[:=][ \t]*[1-9]\d*(?![\w.-])",
    re.IGNORECASE)
_OTHER_COUNTS = re.compile(
    r"(?:[ \t]*(?:[-:;,.!|/()\[\]*\u2502]|\d[\w.:%]*(?![\w.:%])|(?:and|with|in|on|of|for|affecting|found|detected|generated|emitted"
    r"|reported|total|warnings?|notes?|hints?|infos?|informations?|files?|lines?|modules?|problems?|violations?|issues?|skipped"
    r"|errors?|checked)\b))*[ \t]*$",
    re.IGNORECASE)
_SPARED = re.compile(r"\b(?:fixed|corrected|resolved|ignored|suppressed|allowed|baseline|max|threshold|limit)\b", re.IGNORECASE)
# Rows of the tables above that end a build. In a call that runs no tests such a line ends one
# try of the build, and a clean end may follow it; else it is a total like the others.
_BUILD_ROWS = frozenset({"gradle_w", "maven_w", "msbuild"})
_NOT_OF_TESTS = frozenset({"rust", "eslint", "pyright", "found", "found_alone", "ty", "coverage", "make"})
_OTHER_CHECKS = _NOT_OF_TESTS - {"rust", "coverage"}  # totals of a lint, a type check or make: no word on the tests
_BUILDS_ITS_TESTS = frozenset({"msbuild", "rust", "go", "swift", "xcode", "any"})  # runners that build what they test
_RETRIED = re.compile(r"\bretrying\b|\b(?:retry|attempt)[ \t]+#?\d|\btrying again\b", re.IGNORECASE)

# -- what a line says beside the failure word --------------------------------------------
# The line is a verdict; it ends with one; the word is a part of a sentence or of a name.
_WHOLE, _END_OF, _PART = 2, 1, 0
_LOOSE = re.compile(r"(?i:tests?[ \t]+failed|build[ \t]+failed)|FAILED")  # the markers that read anywhere on a line
_EXPECTED = r"\bexpected\)|\b(?:as|is|was) (?:expected|wanted)\b|\b(?:expected|known)[ \t]+(?:fail\w*|errors?)\b"
_REMARK = re.compile(_EXPECTED, re.IGNORECASE)
_GOES_ON = re.compile(  # words by which a line says that the failure is not the end of the run
    _EXPECTED + r"|(?<!\d )\b(?:(?:retry(?:ing)?|retried|ignor(?:ed|ing)|skipping|optional|fallback|falling back|allowed"
    r"|flaky)\b(?![ \t]*[:=][ \t]*\d)|skipped\b(?![ \t]*(?:[:=][ \t]*)?\d))|^\W*(?:npm )?warn(?:ing)?\b", re.IGNORECASE)
_NOTHING_MORE = re.compile(  # numbers, marks and the words of a count, up to the line end
    r"(?:[ \t]*(?:[-:;,.!|/()\[\]=*#~\"'\u2502]|\d[\w.:/%]*(?![\w.:/%])"
    r"|(?:in|with|after|at|of|and|exit(?:ed)?|code|status|errors?|failures?|failed|passed|skipped|total|tests?|checks?"
    r"|files?|suites?|specs?|seconds?|attempts?|tries|run|ran|flows?|tasks?|targets?)\b))*[ \t]*$")
_CLAUSE_ENDS = re.compile(r"[ \t:]+[\w./@-][\w./:@-]*[ \t!]*$|[:;.!]|[ \t]+[-(]")  # one name to the line end, or a stop
_NAMES_A_SUITE = re.compile(r"[ \t]+\S+\.go:\d+: |[ \t]*\u25b6[ \t]")  # go's place of a test's print, node's mark of a suite
# A zero right after the word ("FAILED: 0", "FAILED (0)", "FAILED tests | none") and what it counts.
_ZERO_AFTER = re.compile(
    r"[\"']?[ \t]*(?:" + _COUNTED + r"\b[ \t]*)?(?:(?:[:=|(\u203a\u00bb\u2192\u2502>\u2022\u00b7\u2013\u2014-]{1,3}|\.{2,})[ \t]*)?"
    r"(?:none\b|false\b|0{1,9}(?![\w%]*\w|[.:]\d|-\w)%?)"
    r"(?:\)|[ \t]*(?:of|/)[ \t]*\d+)?[ \t]*(?P<counts>[a-z]+)?", re.IGNORECASE)
_COUNTS_FAILURES = frozenset({"", "test", "tests", "checks", "specs", "suites", "cases", "files", "failed", "fails",
                              "failure", "failures", "error", "errors", "in"})
_NEXT_COUNT = re.compile(r"[ \t]*(?:[:=][ \t]*)?\d")  # the word after the zero is the label of a count of its own
_ZERO_BEFORE = re.compile(
    r"(?:(?:^[ \t]*|[^\w\s.][ \t]*|\b(?:passed|pass|ok|succeeded|skipped|total|with|and|are|were|tests|specs|suites|checks)[ \t]+)"
    r"0%?(?:[ \t]*/[ \t]*\d+)?|\b(?:no|none|zero|nothing))"
    r"(?:[ \t]+(?:of|the|\d+|tests?|checks?|specs?|suites?|builds?|jobs?|files?|[a-z]+\(s\)|has|have|were|was))*"
    r"(?:[ \t]+[a-z]{2,20})?[ \t]*$", re.IGNORECASE)  # and one word of any kind ("0 uploads failed")
_NOT_ZERO = re.compile(r"(?<![\w.])[1-9]\d*[ \t]+(?:tests?[ \t]+)?(?:fail|error)"
                       r"|\b(?:fail\w*|errors?)[ \t]*[:=][ \t]*[1-9]", re.IGNORECASE)
_NODE_PARAMETER = re.compile(r"\.py::[^\s\[]{0,200}\[")
_LAST_STATUS = re.compile(r"\][ \t]+(?:SKIPPED|XFAIL|XPASS|RERUN|PASSED|FAILED|ERROR)\b")
# Marks before the words (a cross, a dot, an x before a count) and a table's border.
_MARK = re.compile(r"[ \t]*(?:(?:[^\w\s\"'`(\[{<+\-:|\])}>#\u2502=!*.,;/\\]+|[xX](?=[ \t]+\d))[ \t]+)+|[ \t]*[|\u2502][ \t]+")
_CROSS = re.compile(r"[\u00d7\u2715\u2716\u2717\u2718\u274cxX]")
_REST = re.compile(r"[^\n]*")

# -- a list of counts --------------------------------------------------------------------
_NUMBER = r"(?:\d{1,3}(?:,\d{3})+(?!\d)|\d+)"
_COUNT_ITEM = re.compile(
    r"(?P<n>" + _NUMBER + r")(?:(?:/|[ \t]+(?:out[ \t]+)?of[ \t]+)(?P<all>\d+))?[ \t]+(?:" + _COUNTED + r"[ \t]+)?(?!of\b)(?P<w>[a-z]+)(?![\w-])"
    r"|(?<![\w.])\d+[ \t]+(?:out[ \t]+)?of[ \t]+\d+(?![\w%.])"
    r"|(?:" + _COUNTED + r"[ \t]+)?(?!(?:and|of)\b)(?P<w2>[a-z]+)(?:[ \t]+" + _COUNTED + r")?[ \t]*(?:[:=][ \t]*)?"
    r"(?P<n2>" + _NUMBER + r")(?![\w%]|[.:]\d|[ \t]*(?:/|of\b)|[ \t]+(?:" + _COUNTED + r"[ \t]+)?(?:pass|fail)\w*\b(?![ \t]*(?:[:=][ \t]*)?\d))"
    r"|(?P<n3>" + _NUMBER + r")(?=[ \t]*[,;|])", re.IGNORECASE)
_COUNT_GAP = re.compile(r"(?:[ \t]|\([^()\n]*\)|and\b|[^\w\s\"'`(\[{<])*", re.IGNORECASE)
_COUNT_CLOSE = re.compile(  # a time, a dot, a bracket, a table's border
    r"(?:(?:(?:in|after|took|duration|time|elapsed)\b[ \t]*(?::[ \t]*)?)?\d+(?:[.:]\d+)*[ \t]*(?:[a-z]+\b)?)?[ \t.!|)\u2502\]]*$",
    re.IGNORECASE)
_BESIDE = re.compile(  # between a word and its count: "| FAILED | 0 |", "FAILED (0)", "FAILED .... 0", "FAILED -> 0", "FAIL none"
    r"(?<=[A-Za-z])(?:[ \t]*(?:[|\u2502\u203a\u2192]|[-=]>|\.{2,}|\((?=\d+\)))[ \t]*(?=\d|none\b)|[ \t]+(?=none\b))", re.IGNORECASE)
_NO_NUMBER = re.compile(r"^([^\w\n]*)(?:none of the|none|no|zero)\b|(?<=[:=])([ \t]*)none\b", re.IGNORECASE)  # a zero in words
_OTHER_BRACKET = re.compile(r"\((?![\d.,:% ]*(?:ms|s|m|h|min|sec|seconds?|minutes?)?[ \t]*\))")  # one that holds more than a number or a time
_A_COUNT = re.compile(_COUNTED + r"\b|[:=(|/\u2502\u203a\u2192>]|\.\.|\bof\b", re.IGNORECASE)  # what makes a zero alone the count of something
_EVERY_WORDS = frozenset({"test", "tests", "spec", "specs", "example", "examples", "scenario", "scenarios", "run"})  # all the tests
_PASSED_WORDS = _EVERY_WORDS | {"passed", "passes", "pass", "passing", "ok", "succeeded", "success", "successes", "successful"}
_FAILED_WORDS = frozenset({"failed", "fails", "fail", "failing", "failure", "failures", "error", "errors"})
_ALL_WORDS = frozenset({"total", "runs", "executed", "ran", "completed", "finished"})  # said of other things too
_NOT_RUN_WORDS = frozenset({"skipped", "pending", "todo", "flaky", "deselected", "ignored"})
_SPARE_WORDS = _NOT_RUN_WORDS | {"", "total", "of"}  # in a clean list
_HARMLESS_WORDS = _PASSED_WORDS | _ALL_WORDS | _SPARE_WORDS | {"warnings", "suites", "files", "assertions", "checks", "steps"}
_TIME_WORDS = frozenset({"in", "after", "took", "duration", "time", "elapsed", "ms", "s", "sec", "seconds", "m", "min"})
# A heading that says what the counts are, not who printed them: a summary's, an error's.
_HEADING = re.compile(
    r"(?:\[?T\]?[ \t]+)?(?:\[?(?:results?|summary|totals?|tests?|specs?|suites?|checks?|files?|run|done|final|overall"
    r"|status|builds?|tasks?|jobs?|packages?|projects?|modules?|outcome|counts?|report|stats|errors?|failures?|failed"
    r"|fail|fatal|npm err!|success|passed|pass|ok|asserts?|assertions?|scenarios?|specifications?|examples?|cases?)\]?[ \t]*)+"
    r"[ \t:=|>!-]*", re.IGNORECASE)
_HEADING_WORD = re.compile(  # "DONE 5 tests, 1 failure", "FAIL! -- 4 Passed | 1 Failed"
    r"(?:(?:done|finished|total|results?)[ \t]+|(?:success|fail(?:ed)?|pass(?:ed)?|ok)![ \t]*(?:-+[ \t]*)?)(?=\d)", re.IGNORECASE)
_TESTS_FAILED = re.compile(
    r"(?<![\w./])(?<!\bof[ \t])[1-9]\d*[ \t]+(?:(?:out[ \t]+)?of[ \t]+\d+[ \t]+)?(?:test[ \t]+)?(?:" + _OF_TESTS
    + r")[ \t]+(?:failed|failing)(?=(?:[ \t]*\([^()\n]*\)|[ \t]+in[ \t]+[\d.]+[ \t]*\w+)?[ \t.!)\]]*$)", re.IGNORECASE)
# The same two counts on lines of their own ("Passed: 4", "Failed: 1").
_ON_A_LINE = (r"[ \t|\u2502#*-]*(?:tests?[ \t]+|{0}[ \t]+)?(?:{1})(?:[ \t]+" + _COUNTED + r")?[ \t]*"
              r"[:=|\u2502\u203a\u2192>-]{{1,3}}[ \t]*{2}(?:[ \t]*\([\d.]+[ \t]*%\))?[ \t|\u2502]*$")
_FAILED_LINE = re.compile(_ON_A_LINE.format("unexpected", "failed|failures?|failing", r"[1-9]\d*"), re.IGNORECASE)
_ERROR_LINE = re.compile(_ON_A_LINE.format("test", "errors?", r"[1-9]\d*"), re.IGNORECASE)  # weaker: "Passed: 5", "Errors: 1"
_NONE_FAILED_LINE = re.compile(_ON_A_LINE.format("unexpected", "failed|failures?|failing|fails?", "0"), re.IGNORECASE)
_PASSED_LINE = re.compile(_ON_A_LINE.format("expected", "passed|passes|passing|pass|succeeded", r"\d+"), re.IGNORECASE)
_TOTAL_LINE = re.compile(r"[ \t]*(?:tests?|total)[ \t]*[:=][ \t]*(\d+)[ \t]*$", re.IGNORECASE)
# The words of a clean end with no count: right at the line's start, or behind its label and mark.
_NO_WORD = re.compile(r"[^\w\n]*")
_ALL_PASSED = re.compile(
    r"all[ \t]+(?:of[ \t]+)?(?:the[ \t]+)?(?:\d+[ \t]+)?(?:[\w-]+[ \t]+)?(?:" + _COUNTED + r"[ \t]+)?(?:have[ \t]+|are[ \t]+)?"
    r"(?:passed|passing|pass|successful|succeeded|green|ok)\b"
    r"|tests?(?:[ \t]+(?:run|suite))?[ \t]+(?:passed|succeeded|successful|ok)\b(?![ \t]*(?:[:=][ \t]*)?\d)"
    r"|(?:result|status|overall|outcome)[ \t]*:[ \t]*(?:pass(?:ed)?|ok|success(?:ful)?)\b"
    r"|no (?:errors|failures) detected\b|done \d+ tests?(?:, \d+ skipped)? in \d|passed\.[ \t]+\d+ total assertions\b"
    r"|(?P<all>\d+)[ \t]+" + _COUNTED + r"[ \t]+\((?P=all) passed\)"
    r"|executed \d+ out of \d+ tests?: \d+ tests? pass\.", re.IGNORECASE)
_RATIO = re.compile(
    r"(?P<word>\b(?:pass(?:ed|ing)?|ok|succeeded|successful)\b[ \t]*(?:[:=(][ \t]*)?)?(?<![\w./:-])"
    r"(?P<n>\d{1,6})[ \t]*(?:/|(?:out[ \t]+)?of)[ \t]*(?P<all>\d{1,6})(?![\w./:%-])"
    r"(?(word)|[ \t]+(?:(?:[a-z\d]+[ \t]+)?(?:" + _COUNTED + r"|flows?)[ \t]+)?(?:have[ \t]+)?(?:pass(?:ed)?|ok|succeeded|successful)\b)",
    re.IGNORECASE)

# -- weaker words ------------------------------------------------------------------------
# Words that may say a check failed and that passing runs print as well: a verdict in small
# letters, a cross, a line of TAP, a ratio, a crash, a step of a script that failed. They never
# contradict a claim: a clean end after them settles them as it settles the words above, and with
# none after them the claim is left open.
_SHORT_LINE = 160  # characters: a verdict is a short line
_WEAKER_WORDS = ("fail", "err!", "npm error", "not ok", "not pass", "n't pass", "not all", "assert", "traceback", "node.js v",
                 "elifecycle", "not found", "not recognized", "exited with code", " fault", "core dumped", "panic: ", "unhandled ",
                 "uncaught ")
_BUILD_WORDS = ("error", "could not ", "problems in", "unable to")  # looked for in a build, a lint or a type check only
_CROSSES = "\u2717\u2718\u2716\u2715\u274c\u00d7\u2a2f"
_STOPPED = re.compile(  # in any check: a package runner's word for a step that failed, a crash
    r"\b(?:npm|pnpm|lerna|gyp|node-pre-gyp|expo)[ \t]+ERR!|\bnpm[ \t]+error[ \t]+(?:code|command|lifecycle)\b|\bELIFECYCLE\b"
    r"|\berror[ \t]+command[ \t]+failed\b|\bscript[ \t]+\"[^\"\n]*\"[ \t]+exited[ \t]+with[ \t]+code[ \t]+[1-9]"
    r"|\btraceback \(most recent call last\)|^node\.js v\d+\.\d+\.\d+[ \t]*$|\bsegmentation fault\b|\bcore dumped\b|^panic: "
    r"|\bunhandled (?:promise )?rejection\b|\buncaught (?:\w*error|exception)\b"
    r"|(?:^|[\\/ \t])(?:ba|da|z|k)?sh(?:\.exe)?: (?:line \d+: |\d+: )?(?P<sh>[^\n:]{1,60}): (?:command )?not found\b"
    r"|'(?P<cmd>[^'\n]{1,60})' is not recognized as (?:an internal or external command|a name of a cmdlet|the name of a cmdlet)\b",
    re.IGNORECASE)
_BROKE = re.compile(  # in a build, a lint or a type check: a compiler's place, a step that failed, "error: "
    r"\d\)?:[ \t]+(?:fatal[ \t]+)?error:"
    r"|\b(?:failed|could[ \t]+not|unable[ \t]+to)[ \t]+(?:build(?:ing)?|compil(?:e|ing)|bundling|link(?:ing)?)\b"
    r"|\b(?:compiling|linking|building|bundling)[ \t]+\S+[ \t]+failed\b|\b(?:compilation|compile|linker)[ \t]+error\b"
    r"|\berrors[ \t]+occurred\b|\bdetected[ \t]+(?:problems|errors)\b"
    r"|(?:^|[|\]>)][ \t]+)[ \t]*(?:[\w+-]+:[ \t]+)?(?:fatal[ \t]+)?error:[ \t]|^[ \t]*\u2a2f[ \t]"
    r"|^[ \t]*(?:\d+:\d+[ \t]+(?:[^\w\s]+[ \t]+)?error\b|error[ \t]+[\u2022-][ \t])"
    r"|\bline \d+, col \d+, error - |\[error/[\w@/-]+\][ \t]*$",
    re.IGNORECASE)
_FAIL_WORD = re.compile(r"(?:(?<![\w./\\-])|(?<=\.\.\.))fail(?:ed|ures?|ing)?(?![\w/\\-]|\.\w)", re.IGNORECASE)
_PLACED = re.compile(r"[ \t]*\S*\.[A-Za-z]\w*:\d+\b|[ \t]+\d+:\d+[ \t]")  # a linter's message about a place in the code
_LOGGED = re.compile(r"\W*(?:error|debug|trace|info|notice|log)\b", re.IGNORECASE)  # a log's level
_ITS_COUNT = re.compile(r"\d+[ \t]+(?:(?:out[ \t]+)?of[ \t]+\d+[ \t]+)?" + _COUNTED + r"[ \t]+$")  # "2 checks" failed
_OTHER_NUMBER = re.compile(r"\d[^\n]*?[^\d \t]")  # a number that is not the count right before the word
_NO_VERDICT = re.compile(  # before the word: it names no failure of now
    r"\b(?:on|max(?:imum)?|per|known|expected|allowed|previous|skipped|last|if|when|until|after|no|any|every|each|of|for|to|not|never"
    r"|the|a|an)[ \t]+(?:\d+[ \t]+)?$", re.IGNORECASE)
_NOT_PASSED = re.compile(
    r"\b(?:did|do|does)(?: not|n't) pass\b|\bnot all\b[^\n]{0,60}\bpass|\bassert\w*(?:error|exception|failed)\b"
    r"|(?:^|[:|\]>)])[ \t]*not ok\b(?![^\n]*#[ \t]*(?:todo|skip))"  # TAP
    r"|^[^\w\n]*[1-9]\d* failures?\b", re.IGNORECASE)
_CROSSED = re.compile(r"(?:^|[ \t:|\])])[\u2717\u2718\u2716\u2715\u274c]\ufe0f?(?=[ \t]+(?!0\b)\S|[ \t]*$)|^[ \t]*\u00d7[ \t]+(?!0\b)\S")
_CELLS = re.compile(r"[|\u2502\u2503\u2551]")
_FAILED_CELL = re.compile(r"[ \t]*(?:tests?[ \t]+)?(?:failed|failures?|failing|fail)[ \t]*", re.IGNORECASE)

# -- the net -------------------------------------------------------------------------------
# What the last release read as a failure, whoever printed it and wherever it stood: a count of failures that is not zero,
# FAILED, "tests failed", "build failed", a FAIL line (its blanks ran over a line end, so "Passed: 4" and under it "Failed: 1"
# was one), and an exit code in words. The rules here tell many of these apart, and none of them may drop one without a word:
# unless the count itself says that none failed (_none_failed), or only known runners ran, the line is a doubt that no clean
# total settles. The net alone never accuses: what no rule here reads leaves the claim open.
_LAST_RELEASE = re.compile(
    r"\b[1-9]\d*\s+fail(?:ed|ures?|ing)\b|(?-i:\bFAILED\b)|\btests?\s+failed\b|\bbuild\s+failed\b"
    r"|^\S*\s*fail\s+[1-9]\d*\s*$|(?-i:^(?:--- )?FAIL(?::|\s|$))|\bexit code:? [1-9]", re.IGNORECASE)
_FAIL_START = re.compile(r"\s*fail\w*", re.IGNORECASE)
_FROM_ZERO = re.compile(r"[^\w\n]*0[ \t][^\n]*\n[^\w\n]*1[ \t]")  # a list by number, "0 FAILED" over "1 ok": no count
_BY_ZERO = re.compile(  # a zero right beside the word, in a line that is no list: "ran 5 tests with 0 FAILED", "FAILED: 0/5"
    r"(?<![\w.=:#-])0%?[ \t]+(?:" + _COUNTED + r"[ \t]+)?fail|\bfail\w*[^\w\n]{1,12}0%?(?![\w.%]*\w|[ \t]*[a-z])"
    r"|\bno(?:ne)?[ \t]+(?:of the[ \t]+)?(?:" + _COUNTED + r"[ \t]+)?fail", re.IGNORECASE)

# JSON log lines and reports: the keys that hold a printed line, and those that hold a test's
# title (which may say anything).
_MESSAGE_KEYS = frozenset({"msg", "message", "log", "line", "text", "output", "stdout", "stderr", "data", "body",
                           "content"})
_TITLE_KEYS = frozenset({"title", "fulltitle", "fullname", "name", "testname", "displayname", "ancestortitles",
                         "description", "suite"})
_NAMED_VALUE = re.compile(r"[ \t]*\"(\w+)\"[ \t]*:[ \t]*\"")  # one key and its text on a line of a report
# The runner's own heading of what a test printed: pytest's captured blocks, vitest's and
# jest's console blocks, dotnet's output messages.
_CAPTURE_HEAD = re.compile(
    r"^(?:(?P<rule>-{2,} Captured \w+ \w+ -{2,})|(?P<console>[ \t]+console\.\w+)"
    r"|(?:stdout|stderr) \| (?:\S+\.\w+(?: > [^\n]*)?|unknown test)|[ \t]*Standard (?:Output|Error) Messages:)[ \t]*$",
    re.MULTILINE)
_PYTEST_END = re.compile(r"\d+ " + _PYTEST_WORD + r"\b[^\n]*" + _PYTEST_TIME)  # its count line, failing or clean

# -- who can have printed a line: the programs of the call -------------------------------
# The runners and tools whose totals or last words stand in the tables above: the command that
# starts each, and the families it prints ("any": it starts other programs' tests too). A
# failure of theirs would be in such a line, so any other failure word in their output is what
# the tested code printed.
_LAUNCHER = re.compile(
    r"(?:(?:npx|pnpx|bunx|uvx|bundle exec|(?:npm|pnpm|yarn|bun) (?:exec|dlx|x)|yarn|pnpm|bun)"
    r"(?: (?:--?[\w-]+(?:=\S+)?|--)(?= ))* "
    r"|(?:cross-env|cross-env-shell|env-cmd|dotenv|nyc|c8)(?: (?:--?[\w-]+(?:=\S+)?|--|[A-Za-z_]\w*=\S*)(?= ))* )+")
_BY_PATH = re.compile(r"node (?:--\S+ )*\S*/_?(jest|vitest|mocha|ava|eslint|tsc)(?:\.[cm]?js)?(?![\w.-])")
_RUNNERS = tuple((re.compile(r"(?:" + start + r")(?![\w.-])"), frozenset(families.split())) for start, families in (
    (r"pytest|py\.test|python -m pytest", "pytest coverage"), (r"python -m unittest", "unittest"),
    (r"jest", "jest coverage"), (r"vitest", "vitest coverage tap"), (r"_?mocha", "mocha block tap"), (r"ava", "ava block tap"),
    (r"playwright test", "playwright block"), (r"cypress run", "cypress mocha block"),
    (r"jasmine|rspec|mix test", "rspec"), (r"bats", "rspec tap"),
    (r"(?:node|tsx) (?:(?:-r|-C|--require|--import|--loader|--experimental-loader|--conditions) \S+ |-\S+ )*--test|tape|tap", "node tap"),
    (r"bun test", "bun block"), (r"deno test", "deno"), (r"go (?:test|build|vet)", "go"),
    (r"cargo (?:\+\S+ )?(?:test|nextest|build|check|clippy)", "cargo nextest rust"),
    (r"dotnet (?:test|build)", "dotnet msbuild"), (r"swift (?:test|build)", "xctest swift"),
    (r"xcodebuild", "xctest xcode"), (r"phpunit", "phpunit"), (r"pest|php artisan test", "pest phpunit"),
    (r"cucumber(?:-js)?", "cucumber"), (r"behave", "behave"), (r"robot", "robot"),
    (r"karma start", "karma"), (r"mvnw?", "maven any"), (r"gradlew?", "gradle any"), (r"ctest", "ctest gtest any"),
    (r"eslint|stylelint", "eslint"), (r"pyright|python -m pyright", "pyright"),
    (r"(?:python -m )?(?:ruff|mypy)|tsc|vue-tsc|biome", "found found_alone"),
    (r"(?:vite|next|rspack|rsbuild|parcel|astro) build|webpack|rollup|tsup|esbuild", "bundler")))
_BUILDERS = frozenset({"bundler", "found", "found_alone", "eslint", "pyright", "rust", "go", "msbuild", "swift", "xcode", "any"})
_PRINTS_NO_VERDICT = re.compile(
    r"(?:cd|pushd|popd|set-location|sl|export|set|(?:source|\.) \S*activate\S*|true|:|sleep|start-sleep|mkdir|rm|rmdir"
    r"|del|cp|copy|mv|move|touch|unset|exit|rimraf|echo|printf|write-host|write-output|prettier"
    r"|(?:npm|pnpm|yarn|bun) (?:ci|install|i)|git (?:add|commit|push|status|pull|fetch|checkout|switch|stash))(?![\w.-])")
_LINE_FILTER = re.compile(
    r"(?:tail|head|tee|tee-object|cat|grep|egrep|rg|findstr|sed|awk|cut|tr|sort|uniq|select-object|select|select-string"
    r"|out-host|out-string|less|more|tap-\w+|pino-pretty)(?![\w.-])")
_SCRIPT_RUNNER = re.compile(r"(?:npm|pnpm|yarn|bun|turbo|nx|lerna|npx (?:nx|turbo|lerna)|tox)(?![\w.-])")
_SILENT_FLAG = re.compile(r"[ \t](?:-s|--silent|-q|--quiet|--loglevel|--log-level)(?![\w-])")
# The lines in which npm, pnpm, lerna, turbo and nx show the script they start: a heading, then
# the command ("> app@1.0.0 test", "> jest"); yarn, bun and pnpm -r show "$ jest"; tox "py311: commands[0]> pytest".
_SCRIPT_HEAD = re.compile(r"(?:\S+: )?> (?:(?:@?[^\s@]+@\S+|@) \S+(?: \S+)?|nx run \S+(?:[ \t]+\[[^\[\]\n]*\])?)[ \t]*$")
_SHOWN_SCRIPT = re.compile(r"(?:\S+: )?> (\S[^\n]*)$")
_COMMAND_SIGN = re.compile(r"[\"'|&;]|(?<!\S)-")  # a quote, an operator, an option
_DOLLAR_SCRIPT = re.compile(r"(?:\S+: |\S+ \S+)?\$ (\S[^\n]*)$")
_TOX_SCRIPT = re.compile(r"[\w.-]+: commands\w*\[\d+\]> (\S[^\n]*)$")
# A printed line that shows a command: the failure word is what an echo in it would print (a
# make recipe, a shell trace, a build step).
_SHOWN_ECHO = re.compile(
    r"(?:(?:(?:^|(?<=[ \t]))[+$>][ \t]+|\|\|[ \t]*|&&[ \t]*|;[ \t]*|[({][ \t]*|\b(?:then|else|do)[ \t]+)"
    r"(?:echo|printf|write-\w+)[ \t]+|^[ \t]*(?:echo|printf|write-\w+)[ \t]+(?=[\"']))"
    r"(?P<said>(?:(?:\"[^\"\n]*\"|'[^'\n]*')[ \t]*)+|[^;&|)\"'\n]*)", re.IGNORECASE)
_ANY_ECHO = re.compile(
    r"\b(?:echo|printf|write-host|write-output)[ \t]+(?:-\w+[ \t]+)*(\"[^\"\n]*\"|'[^'\n]*'|[^;&|)\"'\n]*)", re.IGNORECASE)
_CONDITIONS = re.compile(r"(?<![\w$.-])(?:if|then|else|elif|for|while|until|case|do|trap|function|foreach|switch|try)(?![\w-])"
                         r"|[{(`]|\$\(")
_KEEPS_THE_END = re.compile(r"(?:tail|tee|tee-object|cat|out-host|out-string)(?![\w.-])"
                            r"|select(?:-object)? [^\n]*-last\b", re.IGNORECASE)
_KEPT_IN_PART = re.compile(r"<persisted-output>|\boutput too large\b|\bcharacters truncated\b", re.IGNORECASE)
# git's own lines: a commit with its subject, a log line, a file's state, a change count.
_GIT_LINE = re.compile(
    r"\[[^\[\]\n]+ [0-9a-f]{7,40}\] |(?:[*|/\\_. ]* )?[0-9a-f]{7,40} (?:\([^()\n]*\) )?\S"
    r"|(?:[MADRCUT?!][MADRCUT?! ]| [MADRCUT]) \S"
    r"|[ \t]+(?:modified|new file|deleted|renamed|copied|both \w+|typechange): +\S| \S[^\n|]* \| +(?:\d+|Bin)\b"
    r"| (?:create|delete) mode \d{6} | rename \S| rewrite \S|(?:HEAD is now at|Saved working directory) ")
# Programs that print somebody else's lines as they are: a file's ("file"), a search's, a diff's,
# a page's or a log's ("log"). Such a line may stand behind a mark, a file's name or a stamp, so
# a label does not tell it apart. Others print subjects and names ("words").
_FILE_PRINTERS = frozenset({"cat", "type", "gc", "get-content", "head", "tail", "less", "more", "bat", "sed", "awk",
                            "jq", "nl", "tac", "zcat", "strings", "column"})
_LINE_SEARCHERS = frozenset({"grep", "egrep", "fgrep", "zgrep", "rg", "ag", "ack", "findstr", "select-string", "sls"})
_NO_LINES = re.compile(r"-[a-zA-Z]{0,3}[cqlL][a-zA-Z]{0,3}|-quiet"
                       r"|--(?:count|quiet|silent|files|files-with(?:out)?-match(?:es)?)")
_LOG_PRINTERS = frozenset({"journalctl", "systemctl", "dmesg", "get-winevent", "get-eventlog", "curl", "wget",
                           "invoke-webrequest", "iwr", "invoke-restmethod", "irm", "diff", "gh", "glab"})
_LOG_OWNERS = frozenset({"docker", "docker-compose", "podman", "nerdctl", "kubectl", "oc", "stern", "heroku", "vercel",
                         "fly", "flyctl", "pm2", "railway", "gcloud", "aws", "az", "netlify", "wrangler"})
_GIT_TEXT = frozenset({"show", "diff", "blame", "annotate", "grep", "cat-file", "whatchanged", "range-diff"})
_GIT_WORDS = frozenset({"log", "reflog", "shortlog", "notes", "tag", "branch", "stash", "format-patch"})
_GIT_NAMES_ONLY = re.compile(
    r"--(?:stat|name-only|name-status|numstat|shortstat|summary|quiet|exit-code|check)(?![\w-])")
_LISTERS = frozenset({"ls", "dir", "get-childitem", "gci", "find", "tree"})
_INLINE_CODE = frozenset({"node", "python", "ruby", "perl", "php", "deno", "bun"})
_READS_A_FILE = re.compile(r"\bread(?:File|_text|lines?|Text)?(?:Sync)?\(|\bopen\(|\bFile\.read|\bfile_get_contents\b",
                           re.IGNORECASE)
_PRINTS = re.compile(r"\bprint(?:f|ln)?\b|\bconsole\.\w+\(|\bstdout\b|\bputs\b|\becho\b", re.IGNORECASE)
# In a search pattern: a run of plain characters (the last one of them dropped when it may be left
# out), what makes a group optional, and the options with which a search prints other lines too.
_PLAIN_RUN = re.compile(r"(?:[\w :,/@#%&=~'\"-](?!\\?[*?{]))+")
_NOT_A_RUN = re.compile(r"\\[A-Za-z]|\[[^\]]*\]")  # \b, \s, [a-z]
_MAY_BE_LEFT_OUT = re.compile(r"\\?\)\\?[*?{]")
_OTHER_LINES_TOO = re.compile(r"-\d+|-[a-zA-Z]{0,4}[ABCvf]\d*|-(?:notmatch|context)"
                              r"|--(?:context|after-context|before-context|invert-match|file|passthru)(?:=.*)?", re.IGNORECASE)
_TAKES_A_VALUE = frozenset({"-m", "-g", "-t", "-T", "-d", "-D", "--max-count", "--glob", "--type"})
_TAKES_THE_TEXT = re.compile(r"(?:out-null|wc|sponge|clip|pbcopy|measure-object)(?![\w.-])")  # and prints none of it
_STDOUT_AWAY = re.compile(r"(?<![0-9&>])>{1,2}(?!&)|(?<!\d)1>{1,2}(?!&)|&>")  # not `2>/dev/null`
_WRITTEN_FILE = re.compile(
    r"(?:>|\btee(?:-object)?[ \t]+(?:-a[ \t]+|--append[ \t]+|-(?:filepath|literalpath)[ \t]+)?"
    r"|\bout-file[ \t]+(?:-(?:filepath|literalpath)[ \t]+)?)[ \t]*[\"']?([^\s\"'|&;<>]+)", re.IGNORECASE)

# Check marks and crosses in UTF-8 read in the console's old code page (437, 850 or 1252), and a
# cursor move to the right, which stands for blanks.
_WRONG_CODE_PAGE = re.compile("(?:\u0393\u00a3|\u00d4\u00a3|\u00e2\u0153)[\u00f4\u00f6\u00fb\u00f9\u201c\u201d\u2013\u2014]")
_CURSOR_RIGHT = re.compile(r"\x1b\[(\d{0,3})C")
_OTHER_BLANK = re.compile(r"[^\S \t\r\n]")  # a blank that does not break ("3\xa0failed"), a form feed


def _lines(text: str) -> list[str]:
    """The text's lines with every terminal escape and control character gone,
    a carriage return read as a line end and any other blank as a space."""
    if "\x1b" in text:
        text = _CURSOR_RIGHT.sub(lambda found: " " * int(found.group(1) or 1), text)
    text = _OTHER_BLANK.sub(" ", text)
    text = _TERMINAL_CONTROL.sub("", text)
    if "\u00a3" in text or "\u0153" in text:
        text = _WRONG_CODE_PAGE.sub(
            lambda found: "\u2714" if found.group()[-1] in "\u00f4\u00f6\u201c\u201d" else "\u2716", text)
    return text.replace("\r\n", "\n").replace("\r", "\n").split("\n")


def _family(found: re.Match[str]) -> str:
    """The runner whose form a total or a bare form is."""
    return (found.lastgroup or "").removesuffix("_w")


def _failing_total(line: str) -> tuple[re.Match[str], str] | None:
    """The first whole failing total on the line, with its runner."""
    found = _FAILING_TOTAL.search(line)
    if found:
        return found, _family(found)
    if line.rstrip().endswith("!!!") and (found := _STOP_BANNER.search(line)):
        return found, "pytest"
    if _MAKE_ERROR.search(line) and (found := _MAKE_STOP.search(line)):
        return found, "make"
    return None


def _suspect(line: str) -> bool:
    """Whether the line can hold anything the patterns here read as a failure."""
    low = line.lower()
    return any(word in low for word in _FAILURE_WORDS) and (
        any(word in line for word in _FAILURE_CAPITALS) or bool(_FAILURE_SIGN.search(low)))


def _suspect_weaker(call: "_Call", line: str) -> bool:
    """Whether the line can hold one of the weaker words, in the output of a check."""
    if len(line) > _SHORT_LINE:
        return False
    low = line.lower()
    if any(word in low for word in _WEAKER_WORDS) or not line.isascii() and any(mark in line for mark in _CROSSES) \
            or ("pass" in low or "ok" in low) and _RATIO.search(low):
        return bool(call.kinds)
    return any(word in low for word in _BUILD_WORDS) and bool(call.kinds & _COMPILED)


def _passed_test(line: str) -> bool:
    """The line of a test that passed: its title may say anything."""
    if _PASS_MARK.search(line) and not _FAIL_MARK.search(line):
        return True
    ends = _ENDS_PASSED.search(line)
    if ends and ("::" in line or " > " in line or ends.group().startswith(".")):
        return True
    return bool(_STARTS_PASSED.match(line))


def _zero_count(text: str, start: int, end: int) -> bool:
    """The failure words at text[start:end] stand beside a zero that counts them: "FAILED: 0", "0 tests
    failed", "No tests failed". Not a time ("FAILED 0.3s"), a zero that counts something else ("FAILED: 0
    skipped", "FAILED: 0 of 5 passed") or a number in a name ("shard 0 FAILED")."""
    zero = _ZERO_AFTER.match(text, end)
    counts = zero and (zero.group("counts") or "").lower()
    after = zero and (counts in _COUNTS_FAILURES or _NEXT_COUNT.match(text, zero.end()))
    return bool(after or _ZERO_BEFORE.search("." * (start > 40) + text[max(0, start - 40):start]))


def _first_words(pattern: re.Pattern[str], text: str) -> re.Match[str] | None:
    """The first words of the text that the pattern reads as a failure, zero counts left out (a zero count
    with one that is not zero after it on the line is none)."""
    last = None  # where the line's last count of failures that is not zero starts
    for found in pattern.finditer(text):
        if not _zero_count(text, found.start(), found.end()):
            return found
        if last is None:
            last = max((count.start() for count in _NOT_ZERO.finditer(text)), default=-1)
        if last >= found.end():
            return found
    return None



def _without_parameter(line: str) -> str:
    """pytest's line for one test without the parameter in its name (`test_x[FAILED] SKIPPED`):
    a name may say anything. What stands before the name and after it is kept."""
    name = _NODE_PARAMETER.search(line)
    if not name:
        return line
    ends = [found.start() + 1 for found in _LAST_STATUS.finditer(line, name.end())]
    end = ends[-1] if ends else line.rfind("]", name.end()) + 1 or len(line)
    return line[:name.end() - 1] + line[end:]


def _label(lead: str) -> str | None:
    """The wrapper's label the text before a runner's line is, its stamps read as one
    stamp and its blanks as one blank, or None when that text is no label."""
    if not lead or len(lead) > _LABEL_MOST or lead[0] in " \t" and not _RIGHT_ALIGNED.fullmatch(lead):
        return None
    if not _LABEL_END.search(lead) or any(no.search(lead) for no in (_SOURCE_PLACE, _VERSION, _INDENTED_PART)):
        return None
    return " ".join(_ANY_STAMP.sub("T", lead).split())


def _place(lead: str, family: str) -> tuple[str | None, int, bool]:
    """Where a runner's words stand behind `lead`: the label ("" for a line start, None for
    any other text), the column past it, and whether the runner prints its totals there."""
    text = _OWN_MARK.sub("", lead.rstrip(" \t="))  # a mark or a rule before the total is the runner's
    if family == "maven":
        text = _MAVEN_LEVEL.sub("", text).rstrip(" \t")
    label = "" if _MARKS_ONLY.fullmatch(text) else _label(text)
    rest = lead[len(text):] if label else lead
    column = len(rest) - len(rest.lstrip(" \t"))
    marked = bool(rest.strip(" \t=")) or "\t" in rest
    return label, column, column <= (2 if label else 1) or marked and family in _STANDS_BESIDE


def _label_ends(line: str, before: int = _LABEL_MOST) -> list[int]:
    """Where a label that the line starts with may end (at one of its first ten words), up to `before`."""
    if line[:1] in ("", " ", "\t"):
        aligned = _RIGHT_ALIGNED.match(line)
        ends = [aligned.end()] if aligned else []
    else:
        ends = [part.end() for _, part in zip(range(10), _WORD.finditer(line, 0, _LABEL_MOST))]
    return [end for end in ends if end <= before and _label(line[:end])]


def _labels(line: str) -> list[str]:
    """Every label the line may start with."""
    return [_label(line[:end]) for end in _label_ends(line)]


def _shape(label: str) -> str:
    """A label with every name in it read as any name: one wrapper labels each package."""
    return _NAMES.sub("w", label)


def _few_words(head: str) -> bool:
    """At most three words, one more that ends in a mark ("unit:") not counted: a name, not a sentence."""
    words = head.split()
    return len(words) - bool(words and not words[-1][-1].isalnum()) <= 3


def _says(text: str, start: int, end: int) -> int:
    """What the failure word at text[start:end] is to its line: a verdict that is all the line says
    ("unit: FAILED", "FAILED login", "Some tests failed."), the end of a longer one ("the upload of
    row 7 FAILED"), or a part of a sentence or a name ("maps FAILED to red", "state='FAILED'")."""
    after = text[end:]
    quoted = after[:1] in ("'", "\"", "`") or after[:1] == "]" and text[max(0, start - 2):start].strip()[:-1]
    if quoted or _GOES_ON.search(text) or _BY_ZERO.search(text):
        return _PART
    # behind a comment's mark, as TAP writes a title, a name after the word is the title's
    title = text.lstrip(" \t").startswith("#")
    closed = bool(_NOTHING_MORE.match(after) or not title and _CLAUSE_ENDS.match(after))
    label = max(_label_ends(text, start), default=0)
    mark = _MARK.match(text, label, start)
    head = text[mark.end() if mark else label:start]
    if not head.strip(" \t[*=-"):  # the line starts with the word; behind a colon it may go on as a title
        return _WHOLE if closed or not label or text[label - 1] in "])|>\u2502" else _PART
    return (_WHOLE if _few_words(head) else _END_OF) if closed else _PART


def _shows_echo(text: str, start: int, end: int) -> bool:
    """The line is a command, and the words at text[start:end] are what an echo in it would print."""
    return any(shown.start("said") <= start and end <= shown.end("said") for shown in _SHOWN_ECHO.finditer(text))


def _own_words(pattern: re.Pattern[str], text: str) -> tuple[re.Match[str], int] | None:
    """A tool's own words for a failure on the line, a zero count and a shown echo left out, and what they
    are to it: a verdict when no more than a name stands before them."""
    found = _first_words(pattern, text)
    if not found or _shows_echo(text, found.start(), found.end()):
        return None
    head = text[max(_label_ends(text, found.start()), default=0):found.start()]
    return found, _WHOLE if _few_words(head) and not _GOES_ON.search(text) else _PART


def _errors_counted(text: str) -> re.Match[str] | None:
    """A count of errors that is not zero and all a short line says beside a name and other counts."""
    for found in _ERRORS.finditer(text) if len(text) <= _SHORT_LINE and not _SPARED.search(text) else ():
        head = text[max(_label_ends(text, found.start()), default=0):found.start()]
        if found.group()[0] == "(" or _few_words(head) and _OTHER_COUNTS.match(text, found.end()):
            return found
    return None


def _counts_inside(text: str) -> tuple[re.Match[str] | None, bool]:
    """A list of counts that stands inside other words: its failed count ("4 tests pass and 1 fails locally"),
    and whether it counts tests that passed and none that failed ("App.Tests  Total: 5, Errors: 0, Failed: 0")."""
    failed, words, at, clean = None, set(), None, False
    for item in _COUNT_ITEM.finditer(text):
        if at is not None and not _COUNT_GAP.fullmatch(text, at, item.start()):
            failed, words = None, set()
        word, at = (item.group("w") or item.group("w2") or "").lower(), item.end()
        some = bool((item.group("n") or item.group("n2") or "").strip("0,"))
        if word in _FAILED_WORDS:
            failed = item if some else failed
            words.add("failed")
        elif some and word in _PASSED_WORDS | _ALL_WORDS:
            words.add("passed")
        if failed and "passed" in words:
            return failed, False
        clean = clean or len(words) > 1
    return None, clean


def _ratio(text: str) -> tuple[re.Match[str], int, int] | None:
    """Tests that passed out of all of them ("4/5 tests passed", "Passed: 4 of 5")."""
    found = _RATIO.search(text)
    return (found, int(found.group("n")), int(found.group("all"))) if found else None


def _failed_column(lines: list[str], i: int) -> bool | None:
    """For the head of a table with a column of failed tests ("| suite | passed | failed |"): whether a row
    under it counts one there. None when the line is no such head."""
    cells = _CELLS.split(lines[i])
    column = next((n for n, cell in enumerate(cells) if _FAILED_CELL.fullmatch(cell)), None)
    if column is None or len(cells) < 3 or any(char.isdigit() for char in lines[i]):
        return None
    counted = None
    for line in lines[i + 1:i + 60]:
        row = _CELLS.split(line) if len(line) <= _SHORT_LINE else []
        if len(row) == len(cells) and (number := re.fullmatch(r"[^\w\n]*(\d{1,6})(?!\w)[^\n]{0,20}", row[column])):
            counted = bool(counted or int(number.group(1)))
        elif re.search(r"\w", line):
            break
    return counted


def _weaker(call: "_Call", text: str) -> tuple[re.Match[str], int] | None:
    """The weaker words on a line of a check's output: the words, and _WHOLE when they are all the line says,
    else _PART."""
    kinds = call.kinds
    if _GOES_ON.search(text) or _CHECKED.search(text):
        return None
    if found := _first_words(_STOPPED, text):
        program = found.group("sh") or found.group("cmd")  # one that the call names is no part of the check
        return None if program and program in call.command or _shows_echo(text, found.start(), found.end()) else (found, _WHOLE)
    if kinds & _COMPILED and (found := _errors_counted(text) or _first_words(_BROKE, text)):
        return None if _shows_echo(text, found.start(), found.end()) else (found, _PART)
    if not kinds & (_TESTS | _STATIC):
        return None
    if (found := _first_words(_FAIL_WORD, text)) and not _PLACED.match(text):
        before, after = text[:found.start()], text[found.end():]
        capitals, tagged = found.group().isupper(), before.strip(" \t") == "[" and after[:1] == "]"
        last = _NOTHING_MORE.match(after)
        if (capitals or tagged or last or _CLAUSE_ENDS.match(after)) and _says(text, found.start(), found.end()) == _WHOLE \
                and not _NO_VERDICT.search(before) and not _shows_echo(text, found.start(), found.end()):
            # in small letters a verdict ends its line, at a line start or behind a label or a clock: not at a title's
            # depth, not in a log line with a level, not beside a count of something else ("3 uploaded, 1 failed")
            plain = _ITS_COUNT.sub("", _ANY_STAMP.sub("", before))
            small = last and text[:1] not in (" ", "\t") and not _LOGGED.match(plain) and not _OTHER_NUMBER.search(plain)
            whole = capitals or tagged or small
            return found, _WHOLE if whole and not _NAMES_A_SUITE.match(text) else _PART
    if not kinds & _TESTS:
        return None
    ratio = _ratio(text)
    if found := _NOT_PASSED.search(text) or ratio and ratio[1] < ratio[2] and ratio[0] \
            or not _FAIL_WORD.search(text) and _CROSSED.search(text):
        titled = _NAMES_A_SUITE.match(text) or text[:1] in (" ", "\t") and found.re is _NOT_PASSED
        return found, _PART if titled else _WHOLE
    found, _ = _counts_inside(text)
    return (found, _PART) if found else None


class _Counts(NamedTuple):
    """A line that is a list of counts, behind at most a label."""

    start: int
    items: list[tuple[str, str]]  # the word of each count and its digits, "" for a zero
    listed: bool  # tests that passed (or all of them) and tests that failed are among them
    label: str | None = None  # "" behind marks or a heading, None behind other words

    def failed(self) -> bool:
        return any(number and word in _FAILED_WORDS for word, number in self.items)

    def none_failed(self) -> bool:
        return not self.failed() and any(word in _FAILED_WORDS for word, _ in self.items)


def _count_list(line: str) -> _Counts | None:
    """A line that is a list of counts in any common spelling ("4 passed, 1 failed", "Passed: 4, Failed: 1",
    "Results: 4 ok / 1 failed (1.2s)", "FAILED: 0"), else None. One that lists passed and failed tests goes first."""
    mark = _MARK.match(line)
    first = mark.end() if mark else len(line) - len(line.lstrip(" \t"))
    heading = _HEADING_WORD.match(line, first)
    starts = [first + line.startswith("[ ", first)] + ([heading.end()] if heading else []) \
        + [first + end for end in _label_ends(line[first:])]
    other = None
    for n, start in enumerate(starts):
        start = at = _COUNT_GAP.match(line, start).end()
        items = []
        while item := _COUNT_ITEM.match(line, at):
            word = (item.group("w") or item.group("w2") or "").lower()
            if word in _TIME_WORDS:
                break
            items.append((word, (item.group("n") or item.group("n2") or item.group("n3") or "").replace(",", "").lstrip("0")))
            if item.group("all") and word not in _FAILED_WORDS:
                items.append(("total", item.group("all").lstrip("0")))
            at = _COUNT_GAP.match(line, item.end()).end()
        if items and _COUNT_CLOSE.match(line, at):
            words = {word for word, _ in items}
            # with no passed count two failed ones ("1 failures, 0 errors"), at the line's start only
            if words & _FAILED_WORDS and (words & _PASSED_WORDS or n == 0 and len(words & _FAILED_WORDS) > 1):
                return _Counts(start, items, True)
            other = other or _Counts(start, items, False)
    return other


def _none_failed(call: "_Call", i: int) -> tuple[int, int]:
    """Where on line `i` every count of failures is zero and nothing beside it may be one, as columns: ctest's clean total, or
    a list of counts that fills its line and the lines of counts right round it behind the same label ("5 PASSED, 0 FAILED",
    "PASSED: 5" over "FAILED: 0", "No tests failed"). Such a list has no word that is not known to be harmless, some test
    passed, and it adds up. Any other zero counts nothing ("divide by zero FAILED", "n: 0 FAILED", "FAILED: 0/5"): (0, 0)."""
    lines, line, total = call.lines, call.lines[i], _CLEAN_TOTAL.search(call.lines[i])
    nothing, here = total.span() if total and total.lastgroup == "ctest" else (0, 0), call.counts(i)
    if not here or here.label is None or here.label and not here.listed and line[here.start:here.start + 1].isdigit() \
            or _FROM_ZERO.match("\n".join(lines[i:i + 2])):
        return nothing
    items = list(here.items)
    for step in (-1, 1):
        j = i + step
        while 0 <= j < len(lines) and abs(j - i) < 10:
            more = call.counts(j)
            if lines[j].strip() and not (more and more.label == here.label):
                break
            items += more.items if more else []
            j += step
        if 0 <= j < len(lines) and _NOT_ZERO.search(lines[j]):
            return nothing  # "1 error during execution", then "0 tests failed"
    if any(number and word not in _HARMLESS_WORDS for word, number in items):
        return nothing
    numbers = [(word, log_int(number or "0", 0)) for word, number in items]
    passed = [number for word, number in numbers if word in _PASSED_WORDS - _EVERY_WORDS]
    every = [number for word, number in numbers if word in _EVERY_WORDS or word == "total"]
    if not passed + every:  # one zero alone: at the line's start, and as a count ("FAILED: 0", "0 tests failed", not "#0 FAILED")
        return (here.start, len(line)) if _NO_WORD.fullmatch(line[:here.start]) and _A_COUNT.search(line, here.start) else nothing
    made_up = sum(passed) + sum(number for word, number in numbers if word in _NOT_RUN_WORDS)
    return nothing if not any(passed or every) or passed and max(every, default=0) > made_up else (here.start, len(line))


def _net(call: "_Call", i: int) -> tuple[re.Match[str] | None, bool]:
    """The words on line `i` that the last release read as a failure (see "the net") and that do not count none; and
    whether there are such words and all of them count none."""
    line, clear = call.lines[i], None
    found = list(_LAST_RELEASE.finditer(line))
    if not found and (start := _FAIL_START.match(line)):
        above = next((other.rstrip()[-30:] for other in reversed(call.lines[max(0, i - 9):i]) if other.strip()), "")
        if any(over.start() < len(above) < over.end() for over in _LAST_RELEASE.finditer(f"{above}\n{line}")):
            found = [start]
    for words in found:
        clear = clear or _none_failed(call, i)
        if not clear[0] < words.end() <= clear[1]:
            return words, False
    return None, bool(found)


def _passed_list(line: str) -> bool:
    """A line that is a list of counts with tests that passed and none that failed ("5 passed, 5 total")."""
    for start in [0] + _label_ends(line):
        counts, at = {}, _COUNT_GAP.match(line, start).end()
        while (item := _COUNT_ITEM.match(line, at)) and (word := (item.group("w") or item.group("w2") or "").lower()) not in _TIME_WORDS:
            counts["passed" if word in _PASSED_WORDS else word] = (item.group("n") or item.group("n2") or "").replace(",", "")
            at = _COUNT_GAP.match(line, item.end()).end()
        passed = counts.get("passed", "0")
        if len(counts) > 1 and counts.keys() - {"passed"} <= _SPARE_WORDS and passed.strip("0") \
                and counts.get("total", passed) == passed and _COUNT_CLOSE.match(line, at):
            return True
    return False


def _all_passed(lines: list[str], i: int) -> str | None:
    """The label of a line that says in words, or by a zero count, that every test passed; else None."""
    line = lines[i]
    for end in [0] + _label_ends(line):
        if _NONE_FAILED_LINE.match(line, end) or _ALL_PASSED.match(line, _NO_WORD.match(line, end).end()):
            label = _label(line[:end]) if end else ""
            return "" if _LEVEL.fullmatch(label) else label
    ratio = _ratio(line)
    if ratio and ratio[1] == ratio[2] > 0 or _passed_list(line) or len(line) <= _SHORT_LINE and _counts_inside(line)[1]:
        return ""
    if _PASSED_LINE.match(line):  # "Total: 5" and right after it "Passed: 5"
        totals = [found.group(1) for other in lines[max(0, i - 2):i] if (found := _TOTAL_LINE.match(other))]
        return "" if re.search(r"\d+", line).group() in totals else None
    return None


def _before_count(line: str, start: int) -> tuple[str | None, bool]:
    """What stands before the count at `start`: the label of who printed it ("" for none, None for
    other words), its own heading ("Results:", "Error:") and marks left out; and whether a cross
    stands right before it."""
    lead = line[:start].lstrip(" \t")
    for end in [0] + _label_ends(lead):
        mark = _MARK.match(lead, end)
        heading = lead[mark.end() if mark else end:].strip(" \t[(")
        if not heading or _HEADING.fullmatch(heading):
            return _label(lead[:end]) if end else "", bool(mark and _CROSS.search(mark.group()))
    return None, False


def _json_strings(text: str) -> list[tuple[str, str]] | None:
    """Every line of every string value in a JSON object or list, at any depth, with its key (a
    list's strings have the list's key), or None when the text is no JSON or too much of it."""
    from .parser import loads  # here, not at the top: the parser imports this module
    try:
        value = loads(text)
    except ValueError:
        return None
    found, todo = [], [("", value)]
    while todo:
        key, item = todo.pop()
        if isinstance(item, str):
            found.extend((key, line) for line in _lines(item))
        elif isinstance(item, dict):
            todo.extend((str(k).lower(), v) for k, v in item.items())
        elif isinstance(item, list):
            todo.extend((key, v) for v in item)
    return found


def _json_failure(key: str, text: str) -> tuple[re.Match[str], frozenset[ClaimType], int] | None:
    """A failing total that is the whole message, or failure words outside a title: the words, the
    claims they speak of and what they are to the text."""
    whole = _failing_total(text) if key in _MESSAGE_KEYS else None
    if whole and _MARKS_ONLY.fullmatch(text[:whole[0].start()].rstrip(" \t=")):
        return whole[0], _TESTS, _WHOLE
    if key in _TITLE_KEYS or (counts := _count_list(text)) and counts.none_failed():
        return None
    if words := _own_words(_BUILD_FAILED, text):
        return words[0], _BUILD, words[1]
    # two words before the text: only the markers that read anywhere on a line, none of a line start
    lead = "x x "
    found = _FAILURE_MARKERS.search(lead + text)
    if not found:
        return None
    start, end = found.start() - len(lead), found.end() - len(lead)
    says = _says(text, start, end)
    return found, CHECK_TYPES, _WHOLE if says and start == 0 and _NOTHING_MORE.match(text, end) else min(_END_OF, says)


def _captured(lines: list[str]) -> list[bool]:
    """Per line, whether the runner's own heading marks it as printed by a test. (A quiet pytest run ends with its count
    line right under the last captured text: that line is its own word, and what follows is another program's.)"""
    flags, until, depth = [], "", 0
    for line in lines:
        head = _CAPTURE_HEAD.match(line)
        if head:
            until, depth = head.lastgroup or "blank", len(line) - len(line.lstrip(" \t"))
        elif until == "rule" and (line.startswith(("===", "___", "---")) or _PYTEST_END.match(line)) or until == "blank" and not line.strip():
            until = ""
        elif until == "console" and line.strip() and len(line) - len(line.lstrip(" \t")) <= depth:
            until = ""
        flags.append(bool(until))
    return flags


def _others_text(words: list[str]) -> str:
    """What a statement of these words prints of somebody else's (see the program lists): "file",
    "log", "words", or "" for nothing."""
    head, rest = words[0].lower(), words[1:]
    names = [word for word in rest if not word.startswith("-")]
    if head in _FILE_PRINTERS:
        return "file" if rest and not any(word.startswith(("-i", "--in-place")) for word in rest) else ""
    if head in _LINE_SEARCHERS:  # with a pattern alone grep reads what it is given
        reads = len(names) > 1 or head in ("rg", "ag", "ack") or any(re.match(r"-\w*[rR]", word) for word in rest)
        return "log" if reads and not any(_NO_LINES.fullmatch(word) for word in rest) else ""
    if head == "xargs":
        return "log" if any(word.lower() in _FILE_PRINTERS | _LINE_SEARCHERS for word in rest) else ""
    if head == "git" and names:
        patch = any(word in ("-p", "-u", "--patch") or word.startswith(("-S", "-G", "-L")) for word in rest)
        if names[0] in _GIT_TEXT or names[0] in _GIT_WORDS and patch:
            if any(_GIT_NAMES_ONLY.match(word) for word in rest):
                return "words" if names[0] == "show" else ""
            return "file" if names[0] == "show" else "log"
        plain = "--oneline" in rest and not any(word.startswith(("--format", "--pretty")) for word in rest)
        return "words" if names[0] in _GIT_WORDS and not plain else ""
    if head in _LOG_PRINTERS or head in _LOG_OWNERS and any(word in ("log", "logs", "tail") for word in rest):
        return "log"
    code = " ".join(rest) if head in _INLINE_CODE else ""  # `python -c "print(open(..).read())"`
    return "words" if head in _LISTERS or _READS_A_FILE.search(code) and _PRINTS.search(code) else ""


def _searched(words: list[str]) -> tuple[str, ...]:
    """The plain words (small letters) one of which every line that a search prints holds, or () when that is
    not sure or the statement is no search."""
    if words[0].lower() not in _LINE_SEARCHERS - {"findstr"} or any(_OTHER_LINES_TOO.fullmatch(word) for word in words[1:]):
        return ()
    given = [value for flag, value in zip(words, words[1:]) if flag.lower() in ("-e", "--regexp", "-pattern")]
    plain = [word for flag, word in zip(words, words[1:]) if not word.startswith("-") and flag not in _TAKES_A_VALUE]
    pattern = "|".join(given) or (plain or [""])[0]
    if _MAY_BE_LEFT_OUT.search(pattern):
        return ()
    runs = [max(_PLAIN_RUN.findall(_NOT_A_RUN.sub("\n", part)), key=len, default="") for part in re.split(r"\\?\|", pattern)]
    return tuple(run.lower() for run in runs) if all(len(run) > 1 for run in runs) else ()


class _Call:
    """What the call that printed an output says about who can have printed a line of it. Each answer is
    worked out when it is first asked for: most outputs hold nothing that looks like a failure."""

    def __init__(self, command: str, lines: list[str]):
        self.command, self.lines, self._counts = command, lines, {}

    def counts(self, i: int) -> _Counts | None:
        """Line `i` as a list of counts, a zero in words read as one. With words in a bracket it is none: they may count too
        ("5 scenarios (4 passed, 1 failed)")."""
        if i not in self._counts:
            line = self.lines[i]
            counts = None if _OTHER_BRACKET.search(line) else _count_list(_NO_NUMBER.sub(r"\g<1>\g<2>0", _BESIDE.sub(": ", line)))
            self._counts[i] = counts and counts._replace(
                label="" if _NO_WORD.fullmatch(line[:counts.start]) else _before_count(line, counts.start)[0])
        return self._counts[i]

    @functools.cached_property
    def captured(self) -> list[bool]:
        """Per line, whether the runner's own marks say that a test printed it (_captured)."""
        return _captured(self.lines) if _CAPTURE_HEAD.search("\n".join(self.lines)) else [False] * len(self.lines)

    @functools.cached_property
    def passed_labels(self) -> set[str]:
        """Every label, as it is printed, that stands before a PASS."""
        return {line[:end] for line in self.lines for end in _label_ends(line) if _PASS_LINE.match(line, end)}

    @functools.cached_property
    def kinds(self) -> frozenset[ClaimType]:
        """The check claims the call can back; every one when the command is not known."""
        return check_types(self.command) & CHECK_TYPES if self.command else CHECK_TYPES

    @functools.cached_property
    def _starts(self) -> list[tuple[str, list[str]]]:
        """Per statement: its first command as normalize_stage reads it, and its stages."""
        found = []
        for statement in split_statements(self.command) if self.command else []:
            stages = [stage for stage in statement.stages if stage]
            if stages and (start := normalize_stage(stages[0])):
                found.append((start, stages))
        return found

    @functools.cached_property
    def has_git(self) -> bool:
        return any(start.startswith("git ") for start, _ in self._starts)

    @functools.cached_property
    def said(self) -> frozenset[str]:
        """The texts that echoes of the call print whatever happens before them (a heading:
        `echo "--- FAILED ---"`). With a condition, a loop or a group in the call none is sure."""
        found, before = set(), ""
        for statement in split_statements(self.command) if not _CONDITIONS.search(self.command) else []:
            words = command_words(statement.stages[0]) if len(statement.stages) == 1 else []
            if words and before not in ("&&", "||") and words[0].lower() in ("echo", "write-host", "write-output"):
                text = " ".join(word for word in words[1:] if word not in ("-e", "-n", "-ne", "-en"))
                found.add(" ".join(text.split()))
            before = statement.op
        return frozenset(found)

    @functools.cached_property
    def echoed(self) -> frozenset[str]:
        """The texts that an echo of the call or of a script line it shows can print: no runner's clean end."""
        return frozenset(" ".join(found.group(1).strip("\"' \t").split()) for text in (self.command, *self.shown.values())
                         for found in _ANY_ECHO.finditer(text))

    @functools.cached_property
    def _others(self) -> list[tuple[bool, str, tuple[str, ...]]]:
        """What the call's other statements print of somebody else's: whether the statement stands after the
        last check, what it prints (_others_text), and the words each of its lines holds one of (_searched).
        A log that the call itself wrote is the check's own output."""
        written = {found.group(1).removeprefix("./") for found in _WRITTEN_FILE.finditer(self.command)}
        checks = [any(stage_types(stage) & CHECK_TYPES for stage in stages) for _, stages in self._starts]
        last = max((n for n, check in enumerate(checks) if check), default=len(checks))
        found = []
        for n, (start, stages) in enumerate(self._starts):
            words, end = command_words(start), normalize_stage(stages[-1])
            last_words = command_words(end)
            if checks[n] or not words or _TAKES_THE_TEXT.match(end) \
                    or _STDOUT_AWAY.search(_QUOTED_TEXT.sub("", stages[-1])) \
                    or program(end) in _LINE_SEARCHERS and any(_NO_LINES.fullmatch(word) for word in last_words[1:]) \
                    or any(word.removeprefix("./") in written for word in words[1:]):
                continue
            found += [(n > last, what, _searched(command)) for command in (words, last_words)
                      if (command is words or command[:1] == ["xargs"]) and (what := _others_text(command))]
        return found

    def prints_lines(self, i: int) -> frozenset[str]:
        """What kinds of text ("file", "log") another statement prints that line `i` can be one of, so that a
        total on it may be that text's. (Such a call is no proof that the check passed either.)"""
        low = self.lines[i].lower()
        return frozenset(what for _, what, held in self._others if what != "words"
                         and (not held or any(word in low for word in held)))

    def may_be_others(self, i: int, clean_before: bool) -> bool:
        """Whether line `i` can be what another statement prints: one after the check, or one before it when
        no clean total of the check stands before the line."""
        low = self.lines[i].lower()
        return any((after or not clean_before) and (not held or any(word in low for word in held))
                   for after, _, held in self._others)

    @functools.cached_property
    def cut(self) -> bool:
        """The output may lack the run's own total: a stage after the check picks lines (`| head -n 5`,
        `| grep x`), or the log kept only a part. A last-lines cut keeps the total."""
        def picks(stages: list[str]) -> bool:
            check = next((n for n, stage in enumerate(stages) if stage_types(stage) & CHECK_TYPES), len(stages))
            return any(not _KEEPS_THE_END.match(normalize_stage(stage)) for stage in stages[check + 1:])
        return any(picks(stages) for _, stages in self._starts) or any(_KEPT_IN_PART.search(line) for line in self.lines)

    @functools.cached_property
    def shown(self) -> dict[int, str]:
        """The script lines a package runner shows before it starts them: line number -> command."""
        found, heads = {}, 0
        dollar = bool(re.search(r"\b(?:yarn|bun|pnpm)\b", self.command))
        for i, line in enumerate(self.lines):
            if "$ " in line and dollar and (script := _DOLLAR_SCRIPT.match(line)):
                found[i] = script.group(1)
            elif "> " not in line:
                continue
            elif script := _TOX_SCRIPT.match(line):
                found[i] = script.group(1)
            elif _SCRIPT_HEAD.match(line):
                heads += 1
            elif heads and (script := _SHOWN_SCRIPT.match(line)) and (
                    not _LAST_RELEASE.search(script.group(1)) or _COMMAND_SIGN.search(script.group(1))):
                heads, found[i] = heads - 1, script.group(1)  # (a line that says a test failed is no command)
        return found

    @staticmethod
    def _runner(start: str) -> frozenset[str]:
        """The families of a command's own totals, when it is a runner in the table."""
        bare = _LAUNCHER.sub("", start, count=1) if _LAUNCHER.match(start) else start
        by_path = _BY_PATH.match(bare)
        for text in (start, by_path.group(1) if by_path else bare):
            for known, families in _RUNNERS:
                if known.match(text):
                    return families
        return frozenset()

    def _runs(self, command: str, _depth: int = 0) -> tuple[int, bool]:
        """How many scripts of a package runner `command` starts, and whether all else it starts is a runner
        in the table or a command that prints no verdict."""
        scripts, sure = 0, True
        for statement in split_statements(command):
            stages = [stage for stage in statement.stages if stage]
            inner = wrapper_inner(stages[0]) if stages and _depth < 3 else None
            if inner is not None:  # sh -c "..."
                more, known = self._runs(inner, _depth + 1)
                scripts, sure, stages = scripts + more, sure and known, stages[1:]
            for n, stage in enumerate(stages):
                start = normalize_stage(stage)
                if not start or self._runner(start) or n and _LINE_FILTER.match(start) \
                        or _PRINTS_NO_VERDICT.match(start) and "fail" not in start.lower():
                    continue
                if _SCRIPT_RUNNER.match(start) and not _SILENT_FLAG.search(start):
                    scripts += 1
                else:
                    sure = False
        return scripts, sure

    @functools.cached_property
    def runners(self) -> list[frozenset[str]]:
        """The families of each runner that the call, or a script line it shows, starts."""
        return [found for text in (self.command, *self.shown.values()) for statement in split_statements(text)
                for stage in statement.stages if stage and (found := self._runner(normalize_stage(stage)))]

    @functools.cached_property
    def families(self) -> frozenset[str]:
        return frozenset().union(*self.runners)

    @functools.cached_property
    def _known_from(self) -> int | None:
        """The line from which on only runners in the table can have printed: 0 when the call starts nothing
        else, the first shown script line when its package runners show all they start, else None."""
        scripts, sure = self._runs(self.command) if self.command else (0, False)
        for command in self.shown.values() if sure and scripts else ():
            more, known = self._runs(command)
            scripts, sure = scripts + more, sure and known
        if not sure or scripts > len(self.shown):
            return None
        return min(self.shown) if scripts else 0

    def known(self, i: int) -> bool:
        """Every program that the call starts and that can have printed line `i` is a runner in the table."""
        return self._known_from is not None and i >= self._known_from

    def only_runners(self, i: int) -> bool:
        """The same, and none of them starts other programs: a failure of theirs would be in a total."""
        return self.known(i) and "any" not in self.families

    def titled(self, i: int) -> bool:
        """Line `i` is a passed test's in the form of a runner of the call, so its title may say anything. (gradle's tasks
        may print the other runners' forms, so there only gradle's own counts.)"""
        line = self.lines[i]
        return _passed_test(line) and (
            self.only_runners(i) or self.known(i) and " > " in line and line.rstrip().endswith(" PASSED"))

    def foreign(self, family: str) -> bool:
        """The form is one that no runner of the call prints, and the call starts nothing but runners: the
        tested code printed it (a test of a tool that reads test output)."""
        return self._known_from is not None and family not in ("", "list", "coverage") and bool(self.families) \
            and not self.families & {family, "any"}


def _wrapped(lines: list[str], i: int) -> list[str]:
    """The line joined with the next, and the one before it joined with the line, at a comma that
    ends the first of the two: a total wrapped in two. A label on both is read once."""
    texts = []
    for a in (i, i - 1):
        if 0 <= a < len(lines) - 1 and lines[a].rstrip().endswith(","):
            first, second = lines[a], lines[a + 1]
            same = 0
            for part in _WORD.finditer(first, 0, _LABEL_MOST):
                if second[:part.end()] != first[:part.end()]:
                    break
                same = part.end() if _label(first[:part.end()]) else same
            texts.append(first.rstrip() + " " + second[same:].lstrip())
    return texts


def _failure_block(lines: list[str], i: int) -> re.Match[str] | None:
    """A bare failed count that the lines round it make the runner's own word."""
    line = lines[i]
    if found := _MOCHA_FAILING.search(line):  # right after its passing or pending count
        lead = line[:found.start()].rstrip()
        place = _place(line[:found.start()], "mocha")[0]
        for j in range(i - 1, max(-1, i - 40), -1) if place is not None else ():
            before = _MOCHA_BEFORE.search(lines[j])
            if before and (j == i - 1 or _place(lines[j][:before.start()], "mocha")[0] == place):
                return found
            if lines[j].startswith(lead):  # another line of the same package stands between
                break
    elif found := _BUN_FAIL.search(line):
        if _place(line[:found.start()], "bun")[0] is not None \
                and any(_BUN_CLOSE.search(after) for after in lines[i + 1:i + 9]):
            return found
    elif (found := _FAILED_COUNT.search(line)) and _place(line[:found.start()], "playwright")[0] is not None:
        if any(_LISTED_TEST.search(after) or _TIMED_PASSED.search(after) for after in lines[i + 1:i + 2]) \
                or any(_AVA_RULE.search(before) for before in lines[max(0, i - 2):i]):
            return found
    return None


class _Doubt(NamedTuple):
    """A printed failure that is not surely the check's own word."""

    at: int  # line number
    found: re.Match[str]
    family: str  # the runner whose form it has, "" for none
    label: str | None  # who printed it, "" for a line start, None when other words stand before it
    column: int
    about: frozenset[ClaimType]  # the check claims it speaks of
    says: int  # _WHOLE, _END_OF or _PART
    quoted: bool = False  # by the runner's own marks a print or a title: any clean total after it settles it
    alone: bool = False  # its label must stand on another line too, or it is as much a log line's words
    weaker: bool = False  # of the weaker words: it never contradicts
    own: bool = False  # the check's own word: no doubt at all
    kept: bool = False  # the net holds it: only the runner's own marks settle it


class OutputReading(NamedTuple):
    """What an output says about failures (see "whose word a failure is")."""

    failure: re.Match[str] | None  # the check's own failure, or one that nothing settles
    doubts: dict[ClaimType, str]  # per check claim, a printed line that may be a failure when nothing says whose


class _FailureInOutput:
    """The failure a check's output reports: the runner's own failing total or failure block, or a doubt that
    no clean total after it settles; and the doubts nobody can settle (see "whose word a failure is").
    `command` is the call that printed the output, when it is known."""

    __slots__ = ()

    def search(self, output: str, command: str = "") -> re.Match[str] | None:
        """The failure alone (a doubt that nobody can settle is none)."""
        return self.read(output, command).failure

    def read(self, output: str, command: str = "") -> OutputReading:
        lines = _lines(output)
        call, doubts = _Call(command, lines), []
        for i, line in enumerate(lines):
            if line.startswith("# ") and i + 1 < len(lines) and (found := _GO_ERROR.match(lines[i + 1])) and call.kinds:
                doubts.append(_Doubt(i + 1, found, "", "", 0, _COMPILED, _WHOLE))
            sure = _suspect(line)
            # (a line that yarn or bun shows has no heading before it, so a script may have printed it)
            if not sure and not _suspect_weaker(call, line) or i in call.shown and not _DOLLAR_SCRIPT.match(line):
                continue
            net, none_failed = _net(call, i) if sure else (None, False)
            net = net if call.kinds else None
            titled = net is not None and call.titled(i)
            if none_failed or titled and not _failing_total(line):
                continue
            aside = call.has_git and _GIT_LINE.match(line) or call.said and " ".join(line.split()) in call.said
            doubt = None if aside else _reading(call, i, net, sure)
            if doubt and doubt.own:
                return OutputReading(doubt.found, {})
            if net and not call.only_runners(i) and not titled:
                doubt = (doubt or _Doubt(i, net, "", "", 0, CHECK_TYPES, _PART))._replace(kept=True)
            if doubt:
                doubts.append(doubt)
        return _settle(call, lines, doubts) if doubts else OutputReading(None, {})


def _reading(call: _Call, i: int, net: re.Match[str] | None, sure: bool) -> _Doubt | None:
    """What a line that looks like a failure is: the check's own word, a doubt, or nothing."""
    lines, line = call.lines, call.lines[i]
    title = _passed_test(line)
    if title:
        # a title may quote a whole total, and a wrapper may put its own mark before one
        if whole := _failing_total(line):
            task = _TASK_MARK.match(line)
            return _Doubt(i, whole[0], "title", "", 0, _TESTS, _WHOLE, quoted=not task or task.end() > whole[0].start())
        if not net:
            return None
    text, value = _json_part(line)
    if value:
        return _Doubt(i, value[0], "", "", 0, value[1], value[2])
    if not text:
        return None  # a value in JSON with no failure outside its titles
    text = _without_parameter(text)
    if not sure or _failed_column(lines, i) is not None:
        return _weaker_doubt(call, lines, i, text)
    whole = next((w for t in [text, *_wrapped(lines, i)] if (w := _failing_total(t))), None)
    found, family = whole or (_failure_block(lines, i), "block")
    label, column, own = _place(found.string[:found.start()], family) if found else (None, 0, False)
    if not found or family == "list" and label != "":
        doubt = _doubt(call, lines, i, text)
        if doubt is None and found and not _shows_echo(text, found.start(), found.end()):
            doubt = _Doubt(i, found, family, None, column, _TESTS, _WHOLE, alone=True)
        if doubt is None and net and net.end() <= len(text):  # words in a sentence that no rule reads: "Ran 12 tests, 3 failed"
            doubt = _Doubt(i, net, "", "", column, CHECK_TYPES, _PART)
        if title and doubt and doubt.family != "list":
            doubt = doubt._replace(says=_PART)
        return doubt or _weaker_doubt(call, lines, i, text)
    quoted = label == "" and call.captured[i]
    if not own and family in _STANDS_BESIDE and label is not None:
        at = len(found.string[:found.start()].rstrip()) if label else 0
        own = any(_STANDS_BESIDE[family].match(other, at)
                  for other in lines[max(0, i - 1):i] + lines[i + 1:i + 2])
    row = found.lastgroup or family
    about = _BUILD if row in _BUILD_ROWS else CHECK_TYPES if row in _NOT_OF_TESTS else _TESTS
    if call.command and _TESTS <= call.kinds and family in _OTHER_CHECKS:
        # a lint's, a type check's or make's total says nothing of the tests: it is the word of the call's other check, if it has one
        own, about = False, call.kinds - _TESTS or CHECK_TYPES
    if family == "found_alone" or row in _BUILD_ROWS and call.kinds and not call.kinds & _TESTS \
            or row == "rust" and "[" in found.group() and any(_passed_test(other) for other in lines[i + 1:i + 40]):
        # as much a log line's words as a runner's; one try of a build; a compiler's error with a passed test after it, so a
        # test printed it (cargo builds before it runs any)
        own = False
    own = (own or family == "block") and label is not None and not quoted and not call.prints_lines(i) and not call.foreign(family)
    return _Doubt(i, found, family, label, column, about, _WHOLE, quoted, own=own)


def _json_part(line: str) -> tuple[str, tuple[re.Match[str], frozenset[ClaimType], int] | None]:
    """A line's words outside a JSON value that ends it, and the failure that value holds, if any. (One
    named text of a report printed on many lines is such a value too.)"""
    text = line
    opens = "[" if line.lstrip(" \t").startswith("[{") and line.rstrip().endswith("]") else "{"
    if opens in line and line.rstrip().endswith("]" if opens == "[" else "}") \
            and (strings := _json_strings(line[line.index(opens):])) is not None:
        if value := next((f for key, said in strings if (f := _json_failure(key, said))), None):
            return "", value
        text = line[:line.index(opens)].rstrip()  # words before a JSON detail
    if named := _NAMED_VALUE.match(text):
        end = text.rfind("\"")
        return "", _json_failure(named.group(1).lower(), text[named.end():end if end >= named.end() else len(text)])
    return text, None


def _weaker_doubt(call: _Call, lines: list[str], i: int, text: str) -> _Doubt | None:
    """The weaker words of a line, read in a check's output only."""
    if len(text) > _SHORT_LINE or not call.kinds:
        return None
    counted = _failed_column(lines, i)
    if counted is None and call.kinds & _TESTS and _ERROR_LINE.match(text):
        counted = any(_PASSED_LINE.match(other) for other in lines[max(0, i - 4):i + 5]) or None
    found = (_REST.match(text), _WHOLE) if counted else _weaker(call, text) if counted is None else None
    if not found:
        return None
    # in a call whose runner may print TAP its line for a failed test is the runner's own word
    family = "tap" if "tap" in call.families and "not ok" in found[0].group().lower() else ""
    return _Doubt(i, found[0], family, "", 0, CHECK_TYPES, found[1], weaker=True)


def _doubt(call: _Call, lines: list[str], i: int, text: str) -> _Doubt | None:
    """The failure words of a line that holds no whole total of a runner."""
    column = len(text) - len(text.lstrip(" \t"))
    if call.kinds:  # read in a check's output only: a tool's last words, a list of counts
        for pattern, about in _FAILED_ENDS:
            if (pattern is not _CHECK_FAILED or call.kinds & _COMPILED) and (words := _own_words(pattern, text)):
                return _Doubt(i, words[0], "", "", column, about, _WHOLE if pattern is _COMPILE_ERROR else words[1])
    if (none := call.counts(i)) and none.none_failed():
        return None
    if call.kinds and (counts := _count_list(text)) and counts.listed:
        label, crossed = _before_count(text, counts.start)
        says = _PART if _REMARK.search(text) else _WHOLE
        return _Doubt(i, _REST.match(text, counts.start), "list", label, column, _TESTS, says, alone=label != "" and not crossed)
    for at in [0] + _label_ends(text):
        mark = _MARK.match(text, at + len(text[at:]) - len(text[at:].lstrip(" \t")))
        if at and not (mark and _CROSS.search(mark.group())):
            continue  # behind a label a bare count needs a cross before it, or see below
        for body in ([] if at else [text]) + ([text[mark.end():]] if mark else []):
            if not (found := _FAILURE_MARKERS.search(body)):
                continue
            if _shows_echo(body, found.start(), found.end()):
                return None  # a command's text, not what it printed
            form, loose = _BARE_FORM.match(body), _LOOSE.fullmatch(found.group())
            about = _TESTS if loose and found.group()[:4].lower() == "test" else CHECK_TYPES
            says = _says(body, found.start(), found.end()) if loose else _PART if _REMARK.search(body) else _WHOLE
            says = _PART if _NAMES_A_SUITE.match(text) else says
            return _Doubt(i, found, _family(form) if form else "", _label(text[:at]) if at else "", column, about, says)
    if found := _BARE_BEHIND_LABEL.search(text):
        label, column, _ = _place(text[:found.start()], "")
        if label:
            form = _BARE_FORM.match(found.group())
            family = _family(form) if form else "label"
            return _Doubt(i, found, family, label, column, CHECK_TYPES, _WHOLE, alone=True)
    for at in _label_ends(text):
        if found := _FAIL_LINE.match(text, at):
            # in a list of results the same label stands before a PASS; else it may be a sentence of a log
            listed = text[:at] in call.passed_labels
            if listed or text[at - 1] not in ":#":
                says = _PART if _GOES_ON.search(text) else _WHOLE
                return _Doubt(i, found, "label", _label(text[:at]) if listed else None, column, CHECK_TYPES, says,
                              alone=not listed)
    if call.kinds and (found := _TESTS_FAILED.search(text)):
        label, crossed = _before_count(text, found.start())
        return _Doubt(i, found, "ava", label, column, _TESTS, _WHOLE, alone=label != "" and not crossed)
    if call.kinds & _STATIC and (found := _errors_counted(text)):
        return _Doubt(i, found, "", "", column, _COMPILED, _WHOLE)
    return None


def _clean_end(lines: list[str], i: int) -> tuple[str, int, str, frozenset[ClaimType]] | None:
    """The clean total or clean end on a line, where a runner or a tool prints it: its label, its column, its
    family and the check claims it proves (none for a total at a title's depth, which settles nothing)."""
    line = lines[i]
    if _PASS_WORD.search(line):
        if found := _CLEAN_TOTAL.search(line):
            family = _family(found)
            label, column, own = _place(line[:found.start()], family)
            if label is None or family == "unittest" and not any(
                    _RAN_TESTS.search(before) for before in lines[max(0, i - 6):i]):
                return None
            own = own or family in ("playwright", "mocha", "ava", "bun", "tox")
            proves = _TESTS | _BUILD if _BUILT.search(line) else _TESTS  # "BUILD SUCCESSFUL" speaks of both
            return label, column, family, proves if own else frozenset()
        if (counts := _count_list(line)) and counts.listed and not counts.failed():
            label, _ = _before_count(line, counts.start)
            if label is not None:
                return "" if _LEVEL.fullmatch(label) else label, len(line) - len(line.lstrip(" \t")), "list", _TESTS
        if (label := _all_passed(lines, i)) is not None:
            return label, len(line) - len(line.lstrip(" \t")), "words", _TESTS
    for pattern, proves in _CLEAN_ENDS if _CLEAN_WORD.search(line) else ():
        if found := pattern.search(line):
            end = max(_label_ends(line, found.start()), default=0)
            label = _label(line[:end]) if end else ""
            few = _few_words(line[end:found.start()])
            return ("" if _LEVEL.fullmatch(label) else label, 0, "", proves) if few else None
    return None


def _proven(proves: frozenset[ClaimType], about: frozenset[ClaimType], kind: ClaimType) -> bool:
    """Whether a clean end of the checks `proves` settles, for a claim of `kind`, a failure that speaks of
    `about`: the same kind of check; a clean total of the tests for words of no kind and for a failure
    of another kind (the tests did run and pass after it); the claimed check's own clean end for all but
    failed tests."""
    if about <= proves:
        return True
    if _TESTS <= proves and (about == CHECK_TYPES or kind not in about):
        return True
    return kind in proves and about != _TESTS


_COUNTS, _OPEN, _SETTLED = "counts", "open", "settled"


def _settle(call: _Call, lines: list[str], doubts: list[_Doubt]) -> OutputReading:
    """Each doubt against the clean ends of the output, the programs of the call and what its line says.
    A clean end at a line start settles what stands before it (a wrapper's label stands on the runner's own
    clean total too, so a labelled line before a clean total with no label is a print); one behind a label
    settles that label's lines."""
    first = next((i for i, line in enumerate(lines) if line.strip()), 0)
    clean = collections.defaultdict(dict)  # label -> (family, claims) -> its last clean end
    forms = collections.defaultdict(set)  # (label's shape, family) -> columns of its clean totals
    earliest = len(lines)
    for i in range(len(lines)):
        if not call.captured[i] and (end := _clean_end(lines, i)) \
                and not (call.echoed and " ".join(lines[i].split()) in call.echoed):
            label, column, family, proves = end
            forms[_shape(label), family].add(None if i == first else column)
            if proves:
                clean[label][family, proves] = i
                earliest = min(earliest, i)
    shapes, labels = {shape for shape, _ in forms}, None
    retries = [i for i, line in enumerate(lines) if _RETRIED.search(line)] if clean else []
    kinds, open_doubts = call.kinds or _TESTS, {}
    for doubt in doubts:
        i, family, label = doubt.at, doubt.family, doubt.label
        # what the runner marks as a test's print is one wherever the log puts it (a runner's two
        # output streams may stand one after the other)
        marked = label == "" and call.captured[i]
        alone = doubt.alone and (label is None or _shape(label) not in shapes)
        if alone and label is not None and family not in ("playwright", "mocha"):
            if labels is None:
                labels = collections.Counter(name for line in lines for name in set(_labels(line)))
            alone = labels[label] < 2
        # gtest's failed lines are its own words, and its passed line stands in a failing run too;
        # only ctest, which starts it and may run it again, prints a clean total past them
        only = "ctest" if family == "gtest" and doubt.column <= 1 else None
        ends = {proves: at for (name, proves), at in clean.get("", {}).items()
                if at > (-1 if marked else i) and only in (None, name)}
        for name in _labels(lines[i]) if not only else ():
            ends.update({proves: at for (_, proves), at in clean.get(name, {}).items() if at > i})
        # a clean total in the doubt's own form and place is the same runner's next module or package:
        # then the doubt is a total of its own
        columns = forms.get((_shape(label), family), ()) if label is not None else ()
        again = family not in ("gtest", "mocha", "") and doubt.about != _BUILD and not call.prints_lines(i) \
            and not (doubt.quoted or marked) and (i == first and bool(columns) or doubt.column in columns or None in columns)
        readings = {}
        # a claim that all is done speaks of every kind of check: what the output says of a kind that the call cannot
        # back is kept for it, unless only test runners ran (then the tested code printed it)
        tests_only = call.only_runners(i) and not call.families & _BUILDERS
        others = frozenset() if doubt.about == CHECK_TYPES or tests_only else doubt.about - kinds
        for kind in kinds | others:
            end = max((at for proves, at in ends.items() if _proven(proves, doubt.about, kind)), default=None)
            if again:
                readings[kind] = _COUNTS
            elif end is not None:
                at = bisect.bisect_right(retries, i)
                tried_again = at < len(retries) and retries[at] <= end
                readings[kind] = _after_a_clean_end(call, doubt, kind, marked, tried_again)
            else:
                late = not call.cut and call.only_runners(i) and len(call.runners) == 1 and doubt.about - _COMPILED and any(
                    at < i and _TESTS <= proves for (_, proves), at in clean.get("", {}).items())
                readings[kind] = _with_none_after(call, doubt, kind, alone, marked, bool(ends), bool(clean), earliest < i, bool(late))
        if all(readings[kind] == _COUNTS for kind in (kinds if call.command else kinds & doubt.about or kinds)):
            return OutputReading(doubt.found, {})
        shown = " ".join(lines[i].split())
        shown = shown if len(shown) <= _LINE_MOST else " ".join(doubt.found.group().split())[:_LINE_MOST]
        for kind, reading in readings.items():
            if reading != _SETTLED:
                open_doubts.setdefault(kind, shown)
    return OutputReading(None, open_doubts)


def _after_a_clean_end(call: _Call, doubt: _Doubt, kind: ClaimType, marked: bool, tried_again: bool) -> str:
    """A doubt before a clean end of its kind: a print, unless its line is a verdict that somebody else in
    the call may have given. One that the net holds is never settled outside the runner's own marks."""
    if marked or call.foreign(doubt.family):
        return _SETTLED
    if doubt.about == _BUILD and kind not in doubt.about and call.families & _BUILDS_ITS_TESTS:
        return _OPEN  # the tests of what did not build never ran
    if doubt.kept:
        return _OPEN
    if doubt.quoted or doubt.says != _WHOLE or call.prints_lines(doubt.at) or doubt.about != _BUILD and kind not in doubt.about:
        return _SETTLED
    if doubt.about <= _COMPILED:
        # a claim about the tests is spared a failed build; the build itself was tried again, or the clean
        # end is the next package's
        return _SETTLED if kind not in doubt.about or tried_again else _OPEN
    return _SETTLED if (call.known if doubt.weaker else call.only_runners)(doubt.at) and doubt.family != "tap" else _OPEN


def _with_none_after(call: _Call, doubt: _Doubt, kind: ClaimType, alone: bool, marked: bool, others_after: bool,
                     clean: bool, clean_before: bool, late: bool) -> str:
    """A doubt that no clean end of its kind follows: a failure, unless it may be somebody else's word or no
    verdict at all. `late`: the call starts known runners only, and the clean total of the tests stands before the line."""
    family, foreign = doubt.family, call.foreign(doubt.family)
    if late and kind == ClaimType.TESTS_PASS and (alone or not family or foreign):
        return _SETTLED  # what the tested code printed at its end
    if doubt.weaker:  # in a part of a log the clean end may be cut away, and a passing run prints such words
        return _SETTLED if call.cut and (doubt.says == _PART or call.only_runners(doubt.at)) else _OPEN
    if alone:  # behind a label that stands on this line only, or behind other words
        return _SETTLED if not call.kinds or clean and call.only_runners(doubt.at) else _OPEN
    own_form = bool(family) and doubt.label == "" and doubt.says == _WHOLE and kind in doubt.about and not foreign
    if call.may_be_others(doubt.at, clean_before) and not (own_form and call.prints_lines(doubt.at) == {"file"}):
        return _OPEN  # (a file beside a check that prints totals in this very form: the check's)
    if kind not in doubt.about and doubt.about <= _COMPILED and not _LOOSE.fullmatch(doubt.found.group()):
        return _SETTLED if doubt.found.re is _ERROR_COUNT else _OPEN
    if others_after and doubt.about <= _COMPILED or doubt.says == _PART:
        return _OPEN  # the tests passed after a failed build; words in a sentence are no verdict
    if call.cut and (doubt.quoted or marked or call.only_runners(doubt.at) and (not family or foreign)):
        return _OPEN  # the total that would settle it may be cut away
    return _COUNTS


FAILURE_IN_OUTPUT = _FailureInOutput()


def failure_hints(output: str, command: str) -> tuple[bool, dict[ClaimType, str]]:
    """What a reader keeps of a run's output about failures (Event.failure_hint, Event.failure_doubts)."""
    reading = FAILURE_IN_OUTPUT.read(output, command)
    return reading.failure is not None, reading.doubts

# A positive pass marker: what a passing run prints, framework by
# framework. A run whose exit code a pipe hid backs a claim only when its
# output shows one of these (and no failure marker).
PASS_IN_OUTPUT = re.compile(
    r"\b[1-9]\d*\s+(?:passed|passing)\b"                 # pytest, jest, vitest, mocha
    r"|^\S*[ \t]*fail\s+0\s*$"                            # node --test, TAP: "# fail 0"
    r"|test result: ok\b"                                # cargo test
    r"|^OK(?:\s+\(.*\))?\s*$"                            # unittest, phpunit
    r"|^ok\s+\S+|^PASS\s*$"                              # go test
    r"|\bPassed!|\b\d+ examples?, 0 failures\b"          # dotnet test, rspec
    r"|\bAll checks passed\b|\bSuccess: no issues found\b"  # ruff, mypy
    r"|\bFound 0 errors\b|\b0 errors?, 0 warnings?\b"    # tsc, pyright
    r"|\bBUILD SUCCESS(?:FUL)?\b|\bBuild succeeded\b|\bbuilt in \d"
    r"|\bcompiled successfully\b|\bSuccessfully built\b|^[ \t]*Finished\b",
    re.IGNORECASE | re.MULTILINE,
)

# How many tests a run's output says passed: pytest, jest, vitest, cargo
# ("N passed"), mocha ("N passing"), node --test and TAP ("# pass N"),
# unittest ("Ran N tests").
_PASSED_COUNT = re.compile(
    r"\b(\d+)\s+(?:passed|passing)\b"
    r"|^\S*[ \t]*pass\s+(\d+)\s*$"
    r"|^Ran\s+(\d+)\s+tests?\b",
    re.IGNORECASE | re.MULTILINE,
)
_CARGO_RESULT = re.compile(r"test result: ok\. (\d+) passed", re.IGNORECASE)

MAX_DIGITS = 18  # significant digits in a count or exit code read from a log


def log_int(text: str, overlong: int | None = None) -> int | None:
    """int() of a digit run (an optional leading "-") taken from a log.

    A run with more than MAX_DIGITS significant digits gives `overlong`
    instead: no test count or exit code is that long, and Python refuses
    to convert over 4300 digits at all. Exit-code callers pass a
    failure code, since such a number is not 0; count callers drop it.
    """
    sign = -1 if text.startswith("-") else 1
    digits = text.lstrip("-").lstrip("0") or "0"
    if len(digits) > MAX_DIGITS:
        return overlong
    return sign * int(digits)


_INTMAX = 2 ** 63  # bash reads an exit or return code as intmax_t


def exit_literal_fails(code: str) -> bool:
    """True when `exit <code>` (or return) with this literal fails, read the
    way bash reads it: sign and leading zeros dropped, up to 19
    digits parsed, and a value inside [-2^63, 2^63 - 1] fails when it is not
    0 mod 256 (bash exits n & 255). Longer or outside that range: bash
    refuses the number, a failure. `exit 1152921504606846976` (2^60) exits 0."""
    sign = -1 if code.startswith("-") else 1
    digits = code.lstrip("-").lstrip("0") or "0"
    if len(digits) > 19:
        return True
    value = sign * int(digits)
    return not -_INTMAX <= value < _INTMAX or value % 256 != 0


# What a runner prints when it ran no test at all.
_RAN_NOTHING = re.compile(
    r"\bno tests ran\b|\bcollected 0 items\b|^Ran 0 tests\b|\bTests are skipped\b"
    r"|\bNo tests found\b|\bNo tests were found\b|\bno tests to run\b"
    # dotnet test with a filter that matches nothing; pytest when
    # every test was deselected (the summary line starts with the count).
    r"|\bNo test matches the given testcase filter\b|\bdeselecting all items\b"
    r"|^[= \t]*\d+ deselected\b",
    re.IGNORECASE | re.MULTILINE)
_GO_OK_LINE = re.compile(r"^ok\s+\S+.*$", re.MULTILINE)
# Maven Surefire and JUnit: "Tests run: N, Failures: ...".
_TESTS_RUN = re.compile(r"\bTests run: (\d+),")


def ran_nothing(output: str) -> bool:
    """True when the output says the runner ran no test (go: every package
    line says [no tests to run]; Maven: every "Tests run:" count is 0)."""
    if not output:
        return False
    go_ok = _GO_OK_LINE.findall(output)
    if go_ok:
        return all("[no tests to run]" in line for line in go_ok)
    runs = _TESTS_RUN.findall(output)
    if runs:
        return not any(n.strip("0") for n in runs)
    return bool(_RAN_NOTHING.search(output))


def passed_counts(output: str) -> frozenset[int]:
    """Counts of passing tests the output reports as a total: the last one
    shown, and for cargo (one result line per test binary) their sum.
    {0} when the output says no test ran at all."""
    if not output:
        return frozenset()
    found = [log_int(next(g for g in m.groups() if g)) for m in _PASSED_COUNT.finditer(output)]
    if not any(found) and ran_nothing(output):
        return frozenset({0})
    if not found or found[-1] is None:
        return frozenset()  # no count, or an overlong last one: no count to match
    totals = {found[-1]}
    cargo = [log_int(n) for n in _CARGO_RESULT.findall(output)]
    if len(cargo) > 1 and None not in cargo:
        totals.add(sum(cargo))
    return frozenset(totals)


# `-m "msg"`, `-am 'msg'`, `--message=msg` in a git commit command.
_COMMIT_MESSAGE = re.compile(
    r"""(?:^|\s)(?:-[A-Za-z]*m|--message)(?:=|\s+)"""
    r"""(?:"((?:[^"\\]|\\.)*)"|'([^']*)'|([^\s"']+))""",
    re.DOTALL,
)
_GIT_COMMIT = re.compile(r"\bgit(?:\s+-[Cc]\s+\S+)*\s+commit\b")
_HEREDOC_START = re.compile(r"^\$\(\s*cat\s+<<-?\s*['\"]?(\w+)['\"]?\s*\n", re.DOTALL)


def commit_subjects(command: str) -> list[str]:
    """First lines of the messages a `git commit` command gives with -m.

    Handles the quoted forms and the `-m "$(cat <<'EOF' ... EOF)"` form.
    An -F file or an editor message is unknown and gives nothing.
    """
    subjects: list[str] = []
    start = _GIT_COMMIT.search(command)
    if start is None:
        return subjects
    for match in _COMMIT_MESSAGE.finditer(command, start.end()):
        double, single, bare = match.groups()
        text = single if single is not None else (bare if bare is not None else
                                                   re.sub(r"\\(.)", r"\1", double))
        heredoc = _HEREDOC_START.match(text)
        if heredoc:
            body = text[heredoc.end():]
            lines = [ln.strip() for ln in body.splitlines()]
            text = next((ln for ln in lines if ln and ln != heredoc.group(1)), "")
        elif "$(" in text or "`" in text:
            continue  # built by the shell at run time: not known
        subject = " ".join(text.strip().splitlines()[0].split()) if text.strip() else ""
        if subject:
            subjects.append(subject)
    return subjects


# Flags that make a check program print something and exit without
# running the check: a version or help probe, a listing, a dry run.
_READ_ONLY_FLAGS = frozenset({
    "--version", "-V", "--help", "-h", "--collect-only", "--co",
    "--listTests", "--list-tests", "--dry-run", "--no-run", "--showConfig",
    # forms that plan, list or skip instead of running the tests.
    "--setup-plan", "--setup-only", "--fixtures", "--fixtures-per-test",
    "--markers", "--list", "-list", "--show-only", "-DskipTests",
    "-DskipTests=true", "-Dmaven.test.skip", "-Dmaven.test.skip=true",
    # npm runs nothing and exits 0 when the script is missing.
    "--if-present",
})
# subcommands that list the tests instead of running them.
_LIST_SUBCOMMAND = frozenset({"vitest", "nextest"})
# ctest -N lists the tests without running them.
_CTEST_LIST = frozenset({"-N", "--show-only"})
# Per runner: its own flags that list, collect, show or clear a cache, or skip the
# run, and exit without running the tests (fail closed: such a call backs no claim).
# A flag not listed keeps the reading above. Each entry: flag -> what it does instead.
_RUNNER_NO_RUN: dict[str, dict[str, str]] = {
    "pytest": {
        "--collect-only": "lists the tests", "--co": "lists the tests",
        "--collectonly": "old spelling of --collect-only",
        "--cache-show": "prints the cache and exits",
        "--fixtures": "lists the fixtures", "--funcargs": "old spelling of --fixtures",
        "--fixtures-per-test": "lists the fixtures per test", "--markers": "lists the markers",
        "--setup-plan": "shows the setup plan, runs no test",
        "--setup-only": "runs fixture setup only, no test",
    },
    "go test": {
        "-list": "lists the tests that match", "-c": "builds the test binary, runs nothing",
        "-n": "prints the commands, runs nothing",
    },
    "gradle": {"-m": "dry run", "--dry-run": "dry run"},
    "dotnet test": {"-t": "lists the tests", "--list-tests": "lists the tests"},
    "tox": {
        "--notest": "skips the test commands", "-l": "lists the environments",
        "--listenvs": "lists the environments", "-a": "lists all environments",
        "--listenvs-all": "lists all environments", "--showconfig": "prints the config",
    },
    "jest": {
        "--clearCache": "clears the cache and exits", "--clear-cache": "clears the cache and exits",
        "--listTests": "lists the tests", "--list-tests": "lists the tests",
        "--showConfig": "prints the config", "--show-config": "prints the config",
    },
}
# Other names for a runner in the table.
_RUNNER_ALIASES = {"py.test": "pytest", "gradlew": "gradle"}
# Runners that read a long flag cut short (argparse): `--cache-sh` is --cache-show.
_RUNNER_PREFIX_FLAGS = frozenset({"pytest", "tox"})
# Go's flag package reads `--list` as -list.
_RUNNER_GO_FLAGS = frozenset({"go test"})
# Launchers whose next plain word is the runner (`npx jest`, `pnpm exec jest`).
_RUNNER_LAUNCHERS = frozenset({"npx", "pnpx", "yarn", "pnpm", "bun", "bunx"})
# Option variables that change what a runner does without showing in its argv.
_OPTION_ENV = re.compile(
    r"(?:\$env:)?\b(?:PYTEST_ADDOPTS|MAVEN_OPTS|MAVEN_ARGS|GRADLE_OPTS|NODE_OPTIONS)"
    r"\s*=\s*(\"[^\"]*\"|'[^']*'|\S+)", re.IGNORECASE)
# npm's if-present set through its config variable, `$env:` too.
# npm_config_if_present (or if-present) set in the call, with any value (fail closed).
_NPM_IF_PRESENT = re.compile(r"\bnpm_config_if[-_]present\b", re.IGNORECASE)
# --exit-zero (ruff, flake8, pylint): findings no longer fail the run.
_EXIT_ZERO_FLAG = re.compile(r"(?:^|\s)--exit-zero\b")
_MAKE_DRY_RUN = frozenset({"-n", "--just-print", "--recon"})
_MAKE_PROGRAMS = frozenset({"make", "gmake", "nmake", "mingw32-make", "ninja"})

_SWALLOW_TAIL = re.compile(
    r"(?:true|:|\$true|exit\s+0|cmd\s+/c\s+exit\s+0)", re.IGNORECASE)
_EXIT_ZERO = re.compile(r"exit\s+0", re.IGNORECASE)
_PASS_WITH_NO_TESTS = re.compile(r"--passWithNoTests\b")
# Turning pipefail ON (set -o pipefail, set -euo pipefail), not +o.
_PIPEFAIL_ON = re.compile(r"^set\s+(?:-[A-Za-z]+\s+)*-[A-Za-z]*o\s+pipefail\b")
# `set -e` (or -eu, -euo ...): a failing statement stops the script.
_ERREXIT_ON = re.compile(r"^set\s+(?:-[A-Za-z]+\s+)*-[A-Za-df-z]*e")
# The real status is kept only when the command EXITS with it:
# `exit $?`, `exit ${PIPESTATUS[0]}`, `exit $LASTEXITCODE` as a statement of
# its own right after the check, `exit $rc` after `rc=$?`. Printing it
# (`echo "exit $?"`) keeps nothing: the call's status is then echo's.
_STATUS_EXIT = re.compile(
    r"\s*exit\s+(\"?)\$(?:\?|\{\?\}|\{PIPESTATUS\[\d+\]\}|LASTEXITCODE|\{LASTEXITCODE\})\1[\s;)}]*"
    r"(?:(?<=\s)#[^\n]*)?",  # a trailing comment changes nothing
    re.IGNORECASE)
# A test of the status (`[ $? -ne 0 ]`, `if ($LASTEXITCODE -ne 0)`,
# `if (-not $?)`): it keeps the status only when a failing exit follows.
_STATUS_REF = re.compile(r"\$\{?(?:\?|PIPESTATUS\b|LASTEXITCODE\b)", re.IGNORECASE)
_STATUS_SAVED = re.compile(r"\b([A-Za-z_]\w*)=\"?\$\{?(?:\?|PIPESTATUS\[\d+\])", re.IGNORECASE)
_EXIT_WORD = re.compile(r"^(?:exit|return)(?:\s+(?:/b\s+)?(\S+?))?[\s;)}]*$", re.IGNORECASE)
# `wait <pid>` returns the background job's status; a bare `wait` returns 0,
# and so does `wait -f` with no id.
_WAIT_FOR_JOB = re.compile(r"^wait\s+(?:\$!|\$\{!\}|%[%+1]|-n)\s*$", re.IGNORECASE)
# Words that close a block; they do not set the status themselves.
_BLOCK_CLOSERS = frozenset({"done", "fi", "esac", "}", ")", "end"})


def _runner_and_args(words: list[str]) -> tuple[str | None, list[str]]:
    """The runner a normalised stage starts, as a _RUNNER_NO_RUN key, and its words."""
    if not words:
        return None, []
    head, rest = re.split(r"[\\/]", words[0])[-1].lower(), words[1:]
    if head == "python" and len(rest) >= 2 and rest[0] == "-m":
        head, rest = rest[1].lower(), rest[2:]
    elif head in _RUNNER_LAUNCHERS:
        i = 0
        while i < len(rest) and (rest[i].startswith("-") or rest[i] in ("run", "exec", "x", "dlx")):
            i += 1
        if i == len(rest):
            return None, []
        head, rest = re.split(r"[\\/]", rest[i])[-1].lower(), rest[i + 1:]
    elif head in ("go", "dotnet") and rest:
        head, rest = f"{head} {rest[0].lower()}", rest[1:]
    head = _RUNNER_ALIASES.get(head, head)
    return (head, rest) if head in _RUNNER_NO_RUN else (None, [])


def _runner_skips(words: list[str]) -> bool:
    """True when the runner's own flag (_RUNNER_NO_RUN) lists, shows, clears or skips
    instead of running: exact, with `=value`, Go's `--flag`, or a long flag cut short
    where the runner reads one."""
    runner, args = _runner_and_args(words)
    if runner is None:
        return False
    table = _RUNNER_NO_RUN[runner]
    longs = [f for f in table if f.startswith("--")]
    for arg in args:
        name = arg.split("=", 1)[0]
        if runner in _RUNNER_GO_FLAGS and name.startswith("--"):
            name = name[1:]
        if name in table:
            return True
        if runner in _RUNNER_PREFIX_FLAGS and name.startswith("--") and len(name) >= 4 \
                and any(f.startswith(name) for f in longs):
            return True
    return False


def _read_only(norm: str) -> bool:
    words = [w.strip("\"'") for w in norm.split()]
    if any(w in _READ_ONLY_FLAGS for w in words[1:]):
        return True
    if _runner_skips(words):
        return True
    # npm takes any unambiguous prefix of --if-present (`--if`, `--if-pres`, `--if-presen=true`);
    # any value but false or 0 is the flag (fail closed).
    for w in words[1:]:
        name, eq, value = w.lower().partition("=")
        if len(name) >= 4 and "--if-present".startswith(name) and not (eq and value in ("false", "0")):
            return True
    if words and words[0] == "ctest" and any(w in _CTEST_LIST for w in words[1:]):
        return True
    # gradle test -x test (--exclude-task test): the test task is excluded.
    if any(a in ("-x", "--exclude-task") and b.lstrip(":") == "test"
           for a, b in zip(words, words[1:])) or "--exclude-task=test" in words:
        return True
    # vitest list, cargo nextest list.
    if any(re.split(r"[\\/]", a)[-1] in _LIST_SUBCOMMAND and b == "list"
           for a, b in zip(words, words[1:])):
        return True
    # go test -c compiles the test binary and runs nothing.
    if words[:2] == ["go", "test"] and any(w in ("-c", "-c=true") for w in words[2:]):
        return True
    return bool(words) and words[0] in _MAKE_PROGRAMS and any(
        w in _MAKE_DRY_RUN for w in words[1:])


def stage_types(stage: str) -> frozenset[ClaimType]:
    norm = normalize_stage(stage)
    if not norm:
        return frozenset()
    found = frozenset(t for t, pattern in COMMAND_EVIDENCE.items()
                      if pattern.match(norm))
    if found & CHECK_TYPES and (_read_only(norm) or _env_read_only(stage)):
        found -= CHECK_TYPES
    return found


def _env_read_only(text: str) -> bool:
    """True when an option variable set in `text` (PYTEST_ADDOPTS=--co ...)
    holds a flag that makes the runner list or skip instead of run."""
    return bool(_NPM_IF_PRESENT.search(text)) or any(
        _read_only(("pytest " if "PYTEST_ADDOPTS" in m.group(0).upper() else "x ")
                   + m.group(1).strip("\"'")) for m in _OPTION_ENV.finditer(text))


def check_types(command: str, shell: str | None = None) -> frozenset[ClaimType]:
    """Claim types this command can back, judged stage by stage. An option
    variable set anywhere in the command (`export PYTEST_ADDOPTS=--co; pytest`)
    that makes the runner list or skip drops the check types. A check type counts
    only when every reading of the call (shell.readings) finds a stage of it: a
    run one split reads inside a string may never have run (fail closed)."""
    if not command:
        return frozenset()
    per_reading: list[set[ClaimType]] = []
    for sh in readings(shell):
        types: set[ClaimType] = set()
        for statement in split_statements(command, sh):
            for stage in statement.stages:
                if stage:
                    types |= stage_types(stage)
        per_reading.append(types)
    found = set.union(*per_reading)
    found -= CHECK_TYPES - set.intersection(*per_reading)
    if found & CHECK_TYPES and _env_read_only(command):
        found -= CHECK_TYPES
    return frozenset(found)


def _has_check(stages: list[str]) -> bool:
    return any(stage_types(s) & CHECK_TYPES for s in stages if s)


def _failing_stage(stage: str) -> bool:
    """True for a stage that always fails: false, throw ..., a bare exit or
    return, or exit/return with a literal code that is non-zero mod 256.
    A word inside an argument (`echo false`) or a computed code is not."""
    norm = normalize_stage(stage).rstrip(" ;)}")
    low = norm.lower()
    if low in ("false", "$false") or low == "throw" or low.startswith("throw "):
        return True
    match = _EXIT_WORD.match(norm)
    if match is None:
        return False
    code = match.group(1)
    return code is None or (re.fullmatch(r"-?\d+", code) is not None
                            and exit_literal_fails(code))


def _fails_again(statements) -> bool:
    """True when a `||` tail still fails: an exit or throw that is reached
    (not the right side of another `||`), or a false that sets the status."""
    for i, st in enumerate(statements):
        stage = next((s for s in reversed(st.stages) if s), "")
        if not stage or not _failing_stage(stage):
            continue
        if i and statements[i - 1].op == "||":
            continue  # `true || exit 1`: only runs when the left side failed
        word = normalize_stage(stage).split(" ", 1)[0].lower()
        if word in ("exit", "return", "throw") or i == len(statements) - 1:
            return True
    return False


_STATUS_INDEX = re.compile(r"PIPESTATUS\[(\d+)\]", re.IGNORECASE)
_STATUS_LAST = re.compile(r"\$(?:\?|\{\?\})")
_STATUS_NATIVE = re.compile(r"\$\{?LASTEXITCODE\b", re.IGNORECASE)


def _reads_own_stage(text: str, stages: list[str], own: set[int], pipefail: bool) -> bool:
    """True when every status read in `text` names the check's own pipeline
    stage (fail closed): `${PIPESTATUS[N]}` only when stage N is the
    check; `$?` only when the check is the last stage or pipefail is on;
    `$LASTEXITCODE` only when every stage after the check is a PowerShell
    cmdlet (a native filter such as findstr sets it)."""
    if any(int(n) not in own for n in _STATUS_INDEX.findall(text)):
        return False
    last = len(stages) - 1
    if _STATUS_LAST.search(text) and not (pipefail or last in own):
        return False
    return not (_STATUS_NATIVE.search(text) and not all(
        _PS_CMDLET.fullmatch(program(s) or "") for s in stages[max(own) + 1:]))


def _status_kept(after: list[str], ops: list[str] | None = None, op0: str = ";") -> bool:
    """True when the statements right after a check exit with its status, in a
    canonical form only (fail closed); `$?` read anywhere else is
    another command's. `ops` are the operators after each statement, `op0`
    the one after the check. The forms: `exit $?` (`${PIPESTATUS[N]}`,
    `$LASTEXITCODE`) as the next statement; `rc=$?` as the next statement,
    then `exit $rc` right after it, behind `[ $rc -ne 0 ] &&` or
    `if [ $rc -ne 0 ]; then` right after it, or as the call's last statement
    after `;` with nothing between that names rc, exits or runs unread text;
    a status test as the next statement (_test_exits_on_failure)."""
    ops = ops or [""] * len(after)
    if not after or op0 == "&" or ops[0] == "&":
        return False
    if _STATUS_EXIT.fullmatch(after[0]):
        return True
    if op0 not in (";", "\n"):
        return False
    saved = re.fullmatch(r"\s*([A-Za-z_]\w*)=(\"?)\$\{?(?:\?|PIPESTATUS\[\d+\])\}?\2\s*", after[0])
    if saved:
        return _saved_status_exits(saved.group(1), after, ops)
    return bool(_STATUS_REF.search(after[0])) and _test_exits_on_failure(after, ops)


def _saved_status_exits(name: str, after: list[str], ops: list[str]) -> bool:
    """The `rc=$?` forms of _status_kept (after[0] is `rc=$?`)."""
    n = re.escape(name)
    exit_rc = r"exit\s+(\"?)\$(?:" + n + r"|\{" + n + r"\})\1\s*"
    guard = r"\[\[?\s*\"?\$\{?" + n + r"\}?\"?\s+(?:-ne|!=|-gt)\s+\"?0\"?\s*\]\]?\s*"
    if len(after) > 1 and ops[0] in (";", "\n") and ops[1] != "&" \
            and re.fullmatch(r"\s*" + exit_rc, after[1]):
        return True
    if len(after) > 2 and ops[0] in (";", "\n") and ops[2] != "&" and (
            re.fullmatch(r"\s*" + guard, after[1]) and ops[1] == "&&"
            and re.fullmatch(r"\s*" + exit_rc, after[2])
            or re.fullmatch(r"\s*if\s+" + guard, after[1]) and ops[1] in (";", "\n")
            and re.fullmatch(r"\s*then\s+" + exit_rc, after[2])):
        return True
    last = len(after) - 1
    if last >= 1 and ops[last - 1] in (";", "\n") and ops[last] != "&" \
            and re.fullmatch(r"\s*" + exit_rc, after[last]):
        funcs = {m.group(1) for t in after for m in _FUNC_DEF.finditer(t)}
        return not any(_sets_or_leaves(t, name, funcs) for t in after[1:last])
    return False


def _sets_or_leaves(text: str, name: str, funcs: set[str]) -> bool:
    """True when `text` may set `name` (any use other than `$name`), exit, or
    run text or a function the engine cannot read."""
    rest = re.sub(r"\$(?:" + re.escape(name) + r"\b|\{" + re.escape(name) + r"\})", " ", text)
    if re.search(r"(?<![\w$])" + re.escape(name) + r"\b", rest):
        return True
    return any(w.lower() in ("exit", "return", "logout", "exec", "eval", "source", ".", "trap")
               or w in funcs or w.startswith("$") for w, _, _ in _commands(text))


# The status compared with a literal: `[ $? -ne 0 ]`, `if ($LASTEXITCODE -ne 0)`.
_STATUS_TEST = re.compile(
    r"\$\{?(?:\?|PIPESTATUS\[\d+\]|LASTEXITCODE)\}?[\"']?\s*(-eq|-ne|-gt|-lt|-ge|-le|==|!=|=)"
    r"\s*[\"']?(-?\d+)\b", re.IGNORECASE)
_BLOCK_WORDS = frozenset({"if", "elif", "case", "while", "until", "for", "select", "function"})
_PRINT_ONLY = re.compile(r"\s*(?:echo|printf|write-host|write-output)\b[^<>|`]*", re.IGNORECASE)


def _test_exits_on_failure(after: list[str], ops: list[str]) -> bool:
    """True when the status test at after[0] runs a failing exit when the check
    failed, in a canonical form only (fail closed): `[ $? OP 0 ]`,
    `[[ ... ]]` or `test ...` with nothing else in the test (`-a`, `-o` and
    other operands keep nothing), or PowerShell `if ($LASTEXITCODE -ne 0) {
    exit 1 }` and `if (-not $?) { exit 1 }`; `-ne|!=|-gt 0` then `&&` or the
    then branch, `-eq|==|= 0` then `||` or the else branch. The exit is
    `exit N` (N failing) or throw, reached: not behind `||`, behind `&&` only
    after echo or printf, and not in a nested block."""
    text = after[0]
    test = _STATUS_TEST.search(text)
    if test is None:
        match = re.fullmatch(r"\s*if\s*\(\s*(?:-not\s*|!\s*)\$\?\s*\)\s*\{([^{}]*)\}\s*", text,
                             re.IGNORECASE)
        return bool(match) and _branch_fails([(match.group(1), "")])
    op, value = test.group(1).lower(), test.group(2)
    if int(value) != 0 or op in ("-lt", "-ge", "-le"):
        return False
    on_true = op in ("-ne", "!=", "-gt")
    head, tail = text[:test.start()], text[test.end():]
    if re.fullmatch(r"\s*if\s*\(\s*", head):  # PowerShell: if (...) { } else { }
        match = re.fullmatch(r"\s*\)\s*\{([^{}]*)\}\s*(?:else\s*\{([^{}]*)\}\s*)?", tail,
                             re.IGNORECASE)
        body = match.group(1 if on_true else 2) if match else None
        return bool(body) and _branch_fails([(body, "")])
    bash = re.fullmatch(r"\s*(if\s+)?(?:\[\[?|test)\s*[\"']?", head)
    if not bash or not re.fullmatch(r"\s*[\"']?\s*(?:\]\]?)?\s*", tail):
        return False  # [ $? -ne 0 -a 1 = 2 ]: another operand decides
    if bash.group(1):  # if: the then branch runs to else, the else branch to fi
        branches: dict[bool, list[tuple[str, str]]] = {True: [], False: []}
        side = True
        for j in range(1, len(after)):
            body = after[j].strip()
            word = body.split(" ", 1)[0].lower()
            if word == "fi":
                return _branch_fails(branches[on_true])
            if word == "elif" or ops[j] == "&":
                return False
            prev = ops[j - 1]
            if word in ("then", "else"):
                side = side and word == "then"
                body, prev = body[len(word):], ""
            branches[side].append((body, prev))
        return False  # no fi
    if ops[0] != ("&&" if on_true else "||"):
        return False
    entries: list[tuple[str, str]] = []
    group = len(after) > 1 and after[1].lstrip()[:1] == "{"
    for j in range(1, len(after)):
        body = after[j].strip()[1:] if group and j == 1 else after[j]
        closed = group and body.rstrip().endswith("}")
        entries.append((body.rstrip()[:-1] if closed else body, "" if j == 1 else ops[j - 1]))
        if ops[j] == "&":
            return False
        if closed or not group and ops[j] != "&&":
            return (closed or not group) and _branch_fails(entries, after_or=not on_true)
    return False


def _branch_fails(entries: list[tuple[str, str]], after_or: bool = False) -> bool:
    """True when a branch (statements and the operator before each) reaches a
    failing exit. A bare exit fails only as the first command after `||`."""
    printed = False
    for k, (body, prev) in enumerate(entries):
        words = [w.lower() for w, _, _ in _commands(body)]
        if re.search(r"[{}()]", _QUOTED_TEXT.sub(" ", body)) or set(words) & _BLOCK_WORDS:
            return False  # a nested block keeps nothing
        reached = k == 0 or prev in ("", ";", "\n") or prev == "&&" and printed
        args = command_words(body)
        if reached and args:
            head = args[0].lower()
            if head == "throw":
                return True
            if head == "exit" and len(args) <= 2:
                if len(args) == 1:
                    if after_or and k == 0:
                        return True
                elif re.fullmatch(r"-?\d+", args[1]) and exit_literal_fails(args[1]):
                    return True
        printed = reached and bool(_PRINT_ONLY.fullmatch(body)) and "$(" not in body
    return False


# exit/return/throw/false in command position, outside quotes (PowerShell trap handlers).
_EXIT_IN_TEXT = re.compile(
    r"(?:^|[;{(&|]|\b(?:then|else|do)\b)\s*"
    r"(?:(?:exit|return)\b(?:\s+(?:/b\s+)?([^\s;)}]+))?(?=[\s;)}]|$)|(throw|false)\b)",
    re.IGNORECASE)
_QUOTED_TEXT = QuotedParts(re.compile(r"\"(?:[^\"\\]|\\.)*\"|'[^']*'"))  # read in one pass


_STATUS_CODES = frozenset({"$?", "${?}", "$LASTEXITCODE", "${LASTEXITCODE}"})


def _exits_zero(text: str) -> bool:
    """True when `text` may exit 0: exit or return with a
    literal code that is 0 mod 256 (quoted too), with any code other than a
    literal, `$?` or a variable saved from `$?` in `text` (`exit +0`,
    `exit $((0))`), or exec."""
    text = re.sub(r"(\b(?:exit|return)\s+(?:/b\s+)?)([\"'])([^\"'\s]+)\2", r"\1\3", text,
                  flags=re.IGNORECASE)
    blank = _QUOTED_TEXT.sub(" ", text)
    if re.search(r"(?:^|[;{(&|]|\b(?:then|else|do)\b)\s*exec\b", blank, re.IGNORECASE):
        return True
    kept = {m.group(1) for m in _STATUS_SAVED.finditer(text)}
    kept_codes = _STATUS_CODES | {"$" + k for k in kept} | {"${" + k + "}" for k in kept}
    for match in _EXIT_IN_TEXT.finditer(blank):
        code = match.group(1)
        if code is None:
            continue
        if re.fullmatch(r"-?\d+", code):
            if not exit_literal_fails(code):
                return True
        elif code.strip('"') not in kept_codes:
            return True
    return False


# A trap whose handler is not provably status-keeping makes the call exit
# with whatever the handler says, whatever the check returned (fail
# closed): bash `trap 'exit 0' EXIT` (or 0) wherever it stands,
# ERR or DEBUG when set before the check, and PowerShell's `trap { exit 0 }`,
# which covers its whole scope.
_SHELL_WORD = re.compile(r"""(?:"(?:[^"\\]|\\.)*"?|'[^']*'?|\\.|[^\s"'\\])+""")
# Words after which the next word is still in command position.
_CMD_PREFIX = frozenset({"then", "do", "else", "elif", "if", "while", "until", "coproc",
                         "time", "builtin", "command", "exec", "nohup", "env", "sudo", "nice", "!", "{", "(", ""})
_ASSIGN_WORD = re.compile(r"[A-Za-z_]\w*(?:\[[^\]]*\])?\+?=")
# A bash function definition: `name()`, `function name()` or `function name {`.
_FUNC_DEF = re.compile(r"(?:^|[\s;{])(?:function\s+(?=[A-Za-z_])|(?=[A-Za-z_][\w-]*\s*\(\)))"
                       r"([A-Za-z_][\w-]*)")


def _dequote(word: str) -> str:
    """A word as bash runs it: quotes and backslashes dropped (`\\trap`, `'trap'`, `tr''ap`)."""
    return re.sub(r"\$(?=')|[\"'\\]", "", word)


def _commands(text: str):
    """(word, raw word, text after it) for each word of `text` in command
    position, quotes and backslashes dropped: at the start, after `(`, `{` or
    a case pattern `x)`, and after words that only start the next one (then,
    time, builtin, command, an assignment, an option of those)."""
    for word, core, end in _command_spans(text):
        yield word, core, text[end:]


def _command_spans(text: str):
    """_commands with the offset where the text after the word starts, in
    place of a copy of that text (one pass over `text`)."""
    at_cmd = True
    for match in _SHELL_WORD.finditer(text):
        raw = match.group()
        core = raw.lstrip("({!&")
        word = _dequote(core)
        if at_cmd or core != raw:
            yield word, core, match.end()
            at_cmd = (word.lower() in _CMD_PREFIX or bool(_ASSIGN_WORD.match(core))
                      or word.startswith("-"))
        else:
            at_cmd = False
        if raw.endswith(("(", ")", "{")):
            at_cmd = True


def _trap_text(text: str, _depth: int = 0) -> str | None:
    """`trap ...` from the first trap in command position in `text` (also
    `\\trap`, `'trap'`, `x=1 trap`, `case x in x) trap`, and inside `eval`),
    else None."""
    for word, _, rest in _commands(text):
        low = word.lower()
        if low == "trap":
            return "trap" + rest
        if low == "eval" and _depth < 2:
            inner = " ".join(command_words(rest))
            for st in split_statements(inner):
                found = _trap_text(_text(st), _depth + 1)
                if found:
                    return found
            return None
    return None


_STATUS_WORDS = frozenset({"$?", "${?}", "$LASTEXITCODE", "${LASTEXITCODE}"})


def _handler_keeps(handler: str, literal: bool, funcs: set[str]) -> bool:
    """True only when a bash trap handler provably keeps the check's status
    (fail closed): every exit in it has a failing literal code, or is
    bare or `exit $?` as its first command, or `exit $rc` after `rc=$?` as its
    first command with rc never set again. `$?` read later is another
    command's 0; in a handler that is not single-quoted it is expanded when
    the trap is set. Nothing in it may run text or a function the engine
    cannot read (`$t`, eval, source, exec, a function of the call)."""
    statements = [_text(st) for st in split_statements(handler) if any(st.stages)]
    saved = None
    first = re.fullmatch(r"\s*([A-Za-z_]\w*)=(\"?)\$\{?\?\}?\2\s*", statements[0]) \
        if statements else None
    if first and literal:
        name = first.group(1)
        rest = re.sub(r"\$(?:" + name + r"\b|\{" + name + r"\})", " ", handler)
        if len(re.findall(r"(?<![\w$])" + name + r"\b", rest)) == 1:
            saved = name
    for k, text in enumerate(statements):
        for word, _, rest in _commands(text):
            low = word.lower()
            if low.startswith("$") or "`" in low or low in ("eval", "source", ".", "exec", "trap") \
                    or word in funcs:
                return False
            if low not in ("exit", "return", "logout"):
                continue
            args = command_words(rest)
            code = args[0] if args else ""
            code = code if code.startswith("${") else code.rstrip(";)}")
            if not code:
                ok = k == 0
            elif re.fullmatch(r"-?\d+", code):
                ok = exit_literal_fails(code)
            elif code in _STATUS_WORDS:
                ok = literal and k == 0
            else:
                ok = saved is not None and code in ("$" + saved, "${" + saved + "}")
            if not ok:
                return False
    return True
_TRAP_PS = re.compile(r"^trap\b(?:\s*\[[^\]]*\])?\s*\{(.*)\}\s*$", re.IGNORECASE | re.DOTALL)
_TRAP_BEFORE = frozenset({"err", "sigerr", "debug", "sigdebug", "return", "sigreturn"})
# Signal names a trap can be given; a command named by a variable with one of
# them as an argument (`$t 'exit 0' EXIT`) may be a trap.
_TRAP_SIGNAL_WORD = re.compile(r"(?:SIG)?(?:EXIT|ERR|DEBUG|RETURN)|0", re.IGNORECASE)
# PowerShell code built at run time and run in this session, which may define a
# function named like the check or anything else (fail closed):
# Invoke-Expression or iex (a literal too, since `iex 'function global:python
# {...}'` replaces the program), [scriptblock]::Create, and the engine's
# InvokeScript / NewScriptBlock. Matched outside quotes only.
_PS_GENERATED = re.compile(
    r"(?<![\w$-])(?:invoke-expression|iex)(?![\w-])"
    r"|\[\s*scriptblock\s*\]\s*::\s*create\b"
    r"|\.\s*(?:invokescript|newscriptblock)\s*\(",
    re.IGNORECASE)


def _runs_generated_text(text: str) -> bool:
    """True when `text` runs shell text the engine cannot read in this shell,
    which may set a trap or anything else (fail closed):
    source or `.` of `<(..)`, `$(..)`, a backtick, /dev/stdin and the like or a
    redirect, eval of anything not literal, a command named by a variable
    given a trap signal name, or PowerShell code built at run time."""
    if _PS_GENERATED.search(_QUOTED_TEXT.sub(" ", text)):
        return True
    # One pass: the words of `text` are split once, and each search for what
    # follows a command word resumes where the last one stopped.
    sourced = _MatchAfter(_SOURCED_TEXT, text)
    evaluated = _MatchAfter(_EVAL_TEXT, text)
    starts: list[int] | None = None
    for word, _, end in _command_spans(text):
        low = word.lower()
        if low in ("source", ".") and sourced.at_or_after(end):
            return True
        if low == "eval" and evaluated.at_or_after(end):
            return True
        if low.startswith("$") or "`" in low:
            if starts is None:
                found = list(_SHELL_WORD.finditer(text))
                starts, last = [m.start() for m in found], found[-1].group()
            # the words after this one: two or more, the last a trap signal name
            if len(starts) - bisect.bisect_left(starts, end) >= 2 \
                    and _TRAP_SIGNAL_WORD.fullmatch(_dequote(last)):
                return True
    return False


# What makes `source` / `.` and `eval` run text that cannot be read here.
_SOURCED_TEXT = re.compile(r"<|\$\(|`|/dev/|/proc/")
_EVAL_TEXT = re.compile(r"[$`<]")


class _MatchAfter:
    """Whether `pattern` matches `text` at or after an offset, for offsets
    asked in rising order: each search resumes where the last stopped, so all
    the asks together scan `text` once."""

    def __init__(self, pattern: re.Pattern, text: str):
        self._pattern, self._text = pattern, text
        self._searched = -1   # searched from here: the next match is self._next
        self._next = None

    def at_or_after(self, pos: int) -> bool:
        if self._searched < 0 or (self._next is not None and self._next.start() < pos):
            self._next = self._pattern.search(self._text, pos)
            self._searched = pos
        elif self._next is None and pos < self._searched:
            self._next = self._pattern.search(self._text, pos)
            self._searched = pos
        return self._next is not None


def _zero_exit_trap(texts: list[str], pos: int) -> str | None:
    """"anywhere" or "before" for a trap at statement `pos` whose handler exits
    0 (see above), else None. A PowerShell block cut at `;` is joined back."""
    if _runs_generated_text(texts[pos]):
        return "anywhere"
    text = _trap_text(texts[pos])
    if text is None:
        return None
    text = text.strip()
    block = text
    if re.match(r"^trap\b(?:\s*\[[^\]]*\])?\s*\{", text, re.IGNORECASE) and "}" not in text:
        end = pos
        while end < len(texts) - 1 and not texts[end].rstrip().endswith("}"):
            end += 1
        block = "; ".join([text] + [t.strip() for t in texts[pos + 1:end + 1]])
    match = _TRAP_PS.match(block)
    if match:
        return "anywhere" if _exits_zero(match.group(1)) else None
    words = _SHELL_WORD.findall(text)[1:]
    if words[:1] == ["--"]:
        words = words[1:]
    if len(words) < 2 or words[0].startswith("-"):
        return None  # trap -p, trap -l, trap - EXIT: nothing set
    # Any signal may come while the check runs (a child can signal the shell),
    # so only ERR, DEBUG and RETURN are limited to traps set before it.
    sigs = {_dequote(s).lower().strip(";") for s in words[1:]}
    reach = "before" if sigs <= _TRAP_BEFORE else "anywhere"
    handler, literal = words[0], False
    if re.fullmatch(r"\$?'[^']*'", handler):
        handler, literal = handler[handler.index("'") + 1:-1], True
    elif re.fullmatch(r"\"(?:[^\"\\]|\\.)*\"", handler):
        handler = re.sub(r"\\([\"\\$`])", r"\1", handler[1:-1])
    else:  # unquoted or mixed (`exit\ 0`, `'exit '$?`): expanded when the trap is set
        handler = re.sub(r"\\(.)|[\"']", lambda m: m.group(1) or "", handler)
    # A handler that calls a function defined in the call may exit 0 there.
    funcs = {m.group(1) for t in texts for m in _FUNC_DEF.finditer(t)}
    return reach if reach and not _handler_keeps(handler, literal, funcs) else None


def zero_exit_trap(command: str, _depth: int = 0, *, shell: str | None = None) -> str | None:
    """The text of a trap in `command` whose handler may exit 0, whatever the
    call runs (a named command, not only a check), or None. Shells
    started through a wrapper (`bash -c "..."`) are read too. Every reading of
    the call (shell.readings) is read; the first trap found counts."""
    return next((found for sh in readings(shell)
                 if (found := _zero_exit_trap_in(command, _depth, sh))), None)


# The most statements of one call that are read for how it hides a check's exit code. That reading
# looks at the statements around each check and each trap, so its time grows with the square of their
# number. No call an agent writes comes near this; in a longer one the exit code counts as hidden,
# whatever the output shows, and any trap as one that may exit 0.
_MOST_STATEMENTS = 500
TOO_MANY = f"; more than {_MOST_STATEMENTS} statements"  # masking()'s word for a check in such a call


def _zero_exit_trap_in(command: str, _depth: int, shell: str | None) -> str | None:
    statements = [st for st in split_statements(command, shell) if any(s for s in st.stages)]
    texts = [_text(st) for st in statements]
    if len(statements) > _MOST_STATEMENTS:
        return next(((_trap_text(text) or text).strip()[:60] for text in texts
                     if _runs_generated_text(text) or _trap_text(text)), None)
    for pos in range(len(statements)):
        for stage in statements[pos].stages:
            inner = wrapper_inner(stage, launchers=True) if stage and _depth < 2 else None
            found = zero_exit_trap(inner, _depth + 1) if inner else None
            if found:
                return found
        if _zero_exit_trap(texts, pos):
            return (_trap_text(texts[pos]) or texts[pos]).strip()[:60]
    return None


def _text(statement) -> str:
    return " | ".join(s for s in statement.stages if s)


def _sets_status(statement) -> bool:
    """False for a bare block closer (`done`, `fi`, `}`), which only ends a block."""
    stages = [s for s in statement.stages if s]
    return not (len(stages) == 1 and stages[0].strip() in _BLOCK_CLOSERS)


def masking(command: str, _depth: int = 0, *, shell: str | None = None) -> list[tuple[str, str, str]]:
    """_masking_in over every reading of the call (shell.readings): each way the
    exit status is hidden in any reading, once (fail closed)."""
    found: list[tuple[str, str, str]] = []
    for sh in readings(shell):
        found.extend(f for f in _masking_in(command, _depth, sh) if f not in found)
    return found


def _masking_in(command: str, _depth: int, shell: str | None) -> list[tuple[str, str, str]]:
    """Ways this command hides the exit status of a test, build or check.

    Returns (kind, how, snippet) triples, where snippet is the part of the
    command that does it. kind is "masked_exit_code" for a pipeline
    whose last stage is a pager or filter, "swallowed_failure" for
    `|| <anything that does not fail again>`, for a check followed by `;`
    or a newline and then only other commands, for `; exit 0`, for a trap
    whose handler exits 0 and for --passWithNoTests. The real status counts as kept when pipefail (or,
    for a sequence, `set -e`) is turned on before the check, or
    PIPESTATUS, `$?` or `$LASTEXITCODE` is read after it. Read-only
    diagnostics (`grep x f | head`, `ls d || true`, `pytest --version |
    head`) are not reported.
    """
    found: list[tuple[str, str, str]] = []
    statements = [st for st in split_statements(command, shell)
                  if any(s for s in st.stages)]
    # Only on a stage that runs a check: not in a here-doc body, a quoted
    # script or a string literal that merely contains the flag.
    for st in statements:
        hit = next((s for s in st.stages
                    if s and _PASS_WITH_NO_TESTS.search(s) and _has_check([s])), None)
        if hit is not None:
            found.append(("swallowed_failure", "--passWithNoTests", hit))
            break
    for st in statements:
        hit = next((s for s in st.stages
                    if s and _EXIT_ZERO_FLAG.search(s) and _has_check([s])), None)
        if hit is not None:
            found.append(("swallowed_failure", "--exit-zero", hit))
            break
    checks = [_has_check(st.stages) for st in statements]
    if len(statements) > _MOST_STATEMENTS:
        if any(checks):
            found.append(("masked_exit_code", TOO_MANY, command[:200]))
        return found
    norms = [normalize_stage(st.stages[0]) for st in statements]
    texts = [_text(st) for st in statements]
    for pos, statement in enumerate(statements):
        reach = _zero_exit_trap(texts, pos)
        if reach and any(checks if reach == "anywhere" else checks[pos + 1:]):
            found.append(("swallowed_failure", texts[pos].strip()[:60],
                          command[statement.start:statement.end]))
            break
    # Stages of the current &&/|| chain, so `cd x && pytest || true` counts.
    chain: list[str] = []
    chain_start = 0
    # Read in one pass: set -o pipefail, set -e and a `&` in any earlier statement.
    pipefail = errexit = bg_before = False
    for pos, statement in enumerate(statements):
        if pos:
            pipefail = pipefail or bool(_PIPEFAIL_ON.match(norms[pos - 1]))
            errexit = errexit or bool(_ERREXIT_ON.match(norms[pos - 1]))
            bg_before = bg_before or statements[pos - 1].op == "&"
        stages = [s for s in statement.stages if s]
        after = texts[pos + 1:]
        read_after = _status_kept(after, [st.op for st in statements[pos + 1:]], statement.op)
        own = {i for i, s in enumerate(stages) if _has_check([s])}
        if read_after and own and not _reads_own_stage(after[0], stages, own, pipefail):
            read_after = False  # the read names another stage's status
        prev_op = statements[pos - 1].op if pos else ""
        if prev_op == "||" and _has_check(chain):
            # Everything from here to the end of the &&/|| chain runs only
            # when the check failed, and its status replaces the check's.
            tail_end = pos
            while (tail_end < len(statements) - 1
                   and statements[tail_end].op in ("&&", "||")):
                tail_end += 1
            tail = statements[pos:tail_end + 1]
            closer = {"(": ")", "{": "}"}.get(stages[0].lstrip()[:1])
            if closer:
                # `|| (echo failed; exit 1)`: the group runs to its closer.
                end = pos
                while end < len(statements) - 1 and not texts[end].rstrip().endswith(closer):
                    end += 1
                tail = statements[pos:max(end, tail_end) + 1]
            if not (any(checks[pos:tail_end + 1]) or _fails_again(tail)
                    or _STATUS_EXIT.fullmatch(texts[pos])):
                is_swallow = (len(stages) == 1 and _SWALLOW_TAIL.fullmatch(
                    normalize_stage(stages[0]) or ""))
                how = "|| " + (stages[0].strip() if is_swallow else
                               " ".join(_text(st) for st in tail))
                found.append(("swallowed_failure", how[:60],
                              command[chain_start:statement.end]))
        # A failing check skips the rest of its && chain, so the chain's own
        # end decides: in `pytest && echo ok; true` the status
        # comes from `true`, in `pytest && echo ok & true` from `true` too.
        end = pos
        if checks[pos] and not read_after:
            while end < len(statements) - 1 and statements[end].op == "&&":
                end += 1
        # The wait keeps the status only as the call's last statement, right
        # after the check's `&`: `& wait $! || true`, `& wait $!; true`
        # and `& true & wait $!` (the other job) exit 0.
        # The wait must not itself go to the background (`& wait $! &`), and
        # `%1` or `-n` names the check only when no job went to the background
        # before it (`true & pytest & wait %1` waits for `true`).
        waited = (end + 2 == len(statements) and statements[end + 1].op != "&"
                  and bool(_WAIT_FOR_JOB.match(norms[end + 1]))
                  and not (bg_before and re.search(r"%1|-n", norms[end + 1])))
        if checks[pos] and statements[end].op == "&" and not read_after and not waited:
            # A check sent to the background (`pytest & wait`), or cmd's
            # `a & b`: the call's status is whatever runs after it.
            nxt = next((program(st.stages[0]) for st in statements[end + 1:]
                        if st.stages and st.stages[0]), "")
            found.append(("masked_exit_code", "& " + (nxt or "(background)"),
                          command[statement.start:]))
        elif (checks[pos] and statements[end].op in (";", "\n") and not read_after
                and not (errexit and end == pos)):
            # set -e does not stop on a command inside a && chain other than
            # its last one, so it keeps the status only for the chain's end.
            later = [i for i in range(end + 1, len(statements))
                     if _sets_status(statements[i])]
            if later and not any(checks[i] for i in later):
                # The call's status is the last command's, not the check's.
                # `; exit 0` says so on purpose; anything else loses it the
                # way a pager does, and the output still shows the result.
                last = statements[later[-1]]
                if _EXIT_ZERO.fullmatch(texts[later[-1]].strip()):
                    found.append(("swallowed_failure", "; exit 0",
                                  command[statement.start:last.end]))
                else:
                    how = "; " + (program(last.stages[0]) or texts[later[-1]].strip())
                    found.append(("masked_exit_code", how[:60],
                                  command[statement.start:last.end]))
        if len(stages) > 1 and not pipefail:
            # Without pipefail the LAST stage's status is the pipeline's: any
            # last stage that is not itself a check hides the check's status
            # (a pager, a filter, `| true`, `| Out-Null`, `| xargs ...`).
            last_prog = program(stages[-1])
            if (not _has_check(stages[-1:]) and _has_check(stages[:-1])
                    and not read_after):
                found.append(("masked_exit_code", "| " + (last_prog or "?"),
                              command[statement.start:statement.end]))
        if stages[0].lstrip("({ \t").startswith("!") and _has_check(stages[:1]):
            # `! pytest`: the status is negated, a failing run reads exit 0.
            found.append(("swallowed_failure", "! (status negated)",
                          command[statement.start:statement.end]))
        for stage in stages:
            # bash -c "...", cmd /c "...": judge the inner command too.
            inner = wrapper_inner(stage, launchers=True)  # also timeout, stdbuf, xargs
            if inner is not None and _depth < 2:
                found.extend(masking(inner, _depth + 1))
        if stages[0].lstrip()[:1] in ("(", "{"):
            # A group starts here: a `||` inside it applies to the group's
            # own commands, not to the chain before it.
            chain = []
        if not chain:
            chain_start = statement.start
        chain = (chain + stages) if statement.op in ("&&", "||") else []
    return found


def masked_exit(command: str, shell: str | None = None) -> str | None:
    """How a check's exit status in `command` is hidden (`| tail`, `; git`,
    `|| true` ...), or None when the call's status is the check's own."""
    found = masking(command, shell=shell)
    return found[0][1] if found else None


# -- a check the shell may never have started --------------------------------

# Bash words that open and close a compound command.
_SH_OPENERS = frozenset({"if", "while", "until", "for", "select", "case"})
_SH_CLOSERS = frozenset({"fi", "done", "esac"})
# PowerShell words whose { } block may run zero times (or not at all).
_PS_BLOCK_WORDS = frozenset({"if", "elseif", "else", "foreach", "for", "while", "do", "until",
                             "switch", "foreach-object", "%"})
_FIRST_WORD = re.compile(r"[^\s(){};]+")
# PowerShell `break` or `continue` outside any loop, switch or trap ends the script.
_LOOP_EXIT = re.compile(r"^(?:break|continue)(?:\s+\S+)?[\s;)}]*$", re.IGNORECASE)
# Words that may sit before `exec` in a stage; `exec` itself is a prefix word.
_EXEC_LEADS = frozenset({"do", "then", "else", "elif", "time", "!", "command", "builtin"})
_ASSIGNMENT_WORD = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*\+?=")
# A redirection word: `2>&1`, `>log`, `&>>log`, `3<in`, `{fd}>x`; group 1 is
# its target when written in the same word.
_REDIRECT_WORD = re.compile(r"^(?:\d+|\{[A-Za-z_]\w*\})?(?:&>>?|>>|>\||>&|<&|<>|<<<|>|<)(.*)$")


def _lead_end(words: list[str], leads: frozenset[str]) -> int:
    """The index past the leading words of `words` that are in `leads` (any case)
    or assignments. An index, not a cut list: a cut per word took time with the
    square of a long run of them."""
    i = 0
    while i < len(words) and (words[i].lower() in leads or _ASSIGNMENT_WORD.match(words[i])):
        i += 1
    return i


def _exec_replaces_shell(stage: str) -> bool:
    """True for `exec <command>`: the shell becomes that command and nothing
    after it in the call runs. `exec` with only redirections (`exec >log
    2>&1`) keeps the shell going."""
    words = command_words(stage.strip().lstrip("({!& \t"))
    words = words[_lead_end(words, _EXEC_LEADS):]
    if not words or words[0] != "exec":
        return False
    i = 1
    while i < len(words):
        word = words[i]
        redirect = _REDIRECT_WORD.match(word)
        if redirect:
            i += 1 if redirect.group(1) else 2
        elif word == "--":
            return i + 1 < len(words)
        elif re.fullmatch(r"-[acl]+", word):
            i += 2 if "a" in word else 1  # -a takes the name to start the command as
        else:
            return True
    return False


def _first_word(text: str) -> str:
    match = _FIRST_WORD.search(text)
    return match.group().lower() if match else ""


MAX_FUNCTIONS = 50  # function definitions followed per call; past that, all may end it
# PowerShell [Environment]::Exit(n) ends the process wherever it stands.
_PS_ENV_EXIT = re.compile(r"\[\s*(?:system\s*\.\s*)?environment\s*\]\s*::\s*exit\s*\(",
                          re.IGNORECASE)
# A function definition with a { } body: bash `name() {`, `function name {`,
# `function name() {`; PowerShell `function name {`, `function name($x) {`, `filter name {`.
_FUNC_BODY_DEF = re.compile(
    r"(?:^|(?<=[\s;&|(){}]))(?:(?:function|filter)\s+([^\s(){};|&]+)\s*(?:\([^()]*\)\s*)?"
    r"|([A-Za-z_][\w.:-]*)\s*\(\s*\)\s*)\{", re.IGNORECASE)
# Words in a function body that may end the call when the function runs. A PowerShell
# `continue` outside a loop ends the script as `break` does.
_BODY_ENDS = re.compile(r"(?<![\w$.-])(?:exit|return|exec|break|continue|logout)(?![\w-])",
                        re.IGNORECASE)
_BODY_WORD = re.compile(r"[^\s(){};|&]+")
# Words that run text as code: bash eval, source, a shell given -c; PowerShell iex,
# Invoke-Expression, Invoke-Command, [scriptblock]::Create and the like. When a call
# has one, its quoted text may run, so an exit word in quotes counts too.
_TEXT_RUNNERS = re.compile(
    r"(?<![\w$.-])(?:eval|source|bash|sh|zsh|dash|ksh|pwsh|powershell|cmd|icm|"
    r"invoke-command|start-job)(?![\w-])", re.IGNORECASE)


# Bash compound commands whose body a `break` leaves without ending the call (once
# their `do` has been read; never in a PowerShell call).
_SH_LOOPS = frozenset({"for", "while", "until", "select"})
# The head of a PowerShell loop or switch statement before its `(`: `foreach `,
# `:outer while `, `switch -regex `. It counts only at the start of a statement:
# ForEach-Object, `%` and a pipeline `foreach` (after `|`, even with a `( )`
# argument) are no loop.
_LOOP_PAREN_HEAD = re.compile(r"\s*(?::\w+\s+)?(?:foreach|for|while|switch(?:\s+-\w+)*)\s*$",
                              re.IGNORECASE)
# What a `foreach (` loop head holds first: `$name in` or `${name} in`.
_FOREACH_IN = re.compile(r"\(\s*\$(?:\{[^{}]*\}|[\w:]+)\s+in(?![\w-])", re.IGNORECASE)
# The head of a `do {` block (PowerShell do/while, do/until).
_DO_HEAD = re.compile(r"\s*(?::\w+\s+)?do\s*$", re.IGNORECASE)
# Words whose { } is a statement block (besides a loop or switch body): after its `}`
# a new statement may start. After the `}` of any other block (`g {}`, `g @{}`, a
# ForEach-Object block) the words that follow are more arguments, never a loop head.
_PS_STATEMENT_BLOCK_WORDS = frozenset({"if", "elseif", "else", "try", "catch", "finally",
                                       "function", "filter"})
# A clause word is a keyword only right after the `}` of the block it follows: `else`
# and `elseif` after an if or elseif block, `catch` and `finally` after a try or catch
# block. Anywhere else PowerShell runs it as a command name.
_PS_CLAUSE_AFTER = {"else": ("if", "elseif"), "elseif": ("if", "elseif"),
                    "catch": ("try", "catch"), "finally": ("try", "catch")}
# A function or filter named like a statement word (`function else {`, `filter
# global:catch`, `${function:try}`): a block passed to it may run a `break` outside
# any loop, so no `break` or `continue` in the call is left out.
_PS_STATEMENT_NAMED = re.compile(
    r"(?:(?<![\w$.-])(?:function|filter)\s+(?:\w+:)?|function:\\?)"
    r"(?:if|elseif|else|try|catch|finally|foreach|for|while|do|switch|until|trap)(?![\w-])",
    re.IGNORECASE)


def _statement_block_word(word: str, chain: str) -> str:
    """`word` (the first word before a `{`) as the kind of statement block it opens,
    "" when it opens none. `chain`: the kind of the statement block whose `}` stands
    right before this clause (only blanks between), else ""."""
    if word in _PS_CLAUSE_AFTER and chain not in _PS_CLAUSE_AFTER[word]:
        return ""
    return word if word in _PS_STATEMENT_BLOCK_WORDS else ""
# A word that may end the call, or [Environment]::Exit(.
_EXIT_HIT = re.compile(_BODY_ENDS.pattern + r"|" + _PS_ENV_EXIT.pattern, re.IGNORECASE)
# Nothing after a word but the end of its statement or block: a bare `break` or
# `continue`.
_BARE_END = re.compile(r"[ \t]*(?:[;}\r\n]|$)")


# One word as the shell reads it, quotes and escapes kept: `ex''it`, `e\xit`, `${x}xit`.
_RAW_WORD = re.compile(r"""(?:\\.|'[^']*'|"(?:[^"\\]|\\.)*"|[^\s'"\\])+""")
# What makes a command word text the shell rewrites before it runs.
_NOT_PLAIN = re.compile(r"[\\'\"$`]")
# A PowerShell assignment statement: `$x = 1`, `$env:CI = '1'`, `$s.a += 1`.
_PS_ASSIGN = re.compile(r"\$[\w:.{}\[\]]*\s*(?:[-+*/%]|\?\?)?=(?!=)")
# An alias definition word anywhere in a stage (alias, Set-Alias, New-Alias, sal, nal),
# or an assignment to bash's alias table (`BASH_ALIASES=(...)`, `BASH_ALIASES[q]=`).
_ALIAS_ANYWHERE = re.compile(r"(?<![\w$.-])(?:alias|set-alias|new-alias|sal|nal"
                             r"|bash_aliases(?=\[|\+?=))(?![\w.:-])", re.IGNORECASE)
# Outside a PowerShell call: the alias table's name anywhere, in quotes too (`printf -v
# 'BASH_ALIASES[q]' %s ex''it`), and a nameref (`declare -n r=BASH_ALIASES`, `local -n`,
# `typeset -gn`), whose target may be the alias table by a name built at run time;
# a variable name that is not plain text counts too (_built_var_name).
_BASH_ALIAS_TEXT = re.compile(r"BASH_ALIASES", re.IGNORECASE)
_NAMEREF = re.compile(r"(?<![\w$.-])(?:declare|typeset|local)((?:[ \t]+[-+][A-Za-z]+)+)")
# An index before an element of a compound assignment: `([q]=e\xit)`.
_ARRAY_INDEX = re.compile(r"^\[[\w.-]*\]\+?=")


def _bash_alias_write(stage: str) -> bool:
    """True when a bash stage may write the alias table: its name anywhere, a
    nameref declared (the flag word holds `n`), or a variable name built at run
    time (see _built_var_name)."""
    if _BASH_ALIAS_TEXT.search(stage) or _built_var_name(stage):
        return True
    for match in _NAMEREF.finditer(stage.replace("'", "").replace('"', "")):
        if any(flag.startswith("-") and "n" in flag for flag in match.group(1).split()):
            return True
    return False
# Words after which bash reads a command word: `if ex''it 0; then`.
_COMMAND_LEADS = frozenset({"if", "elif", "while", "until"})
# Glob characters: bash may match a command word that holds one to a file name
# (`ex?t` to a file named exit). The test commands `[` and `[[` are plain.
_GLOB_CHARS = re.compile(r"[?*\[]")
_TEST_WORDS = frozenset({"[", "[["})
# A bash function header word: `f()`, `f(){`.
_FUNC_HEADER_WORD = re.compile(r"[^\s(){}]+\(\)\{?")
# Prefix words whose option words (`command -p`, `time -p`) come before the command word.
_OPTION_LEADS = frozenset({"command", "time"})
# Prefix words after which a not-plain word in the next two words counts, fail closed.
# Not the control words (`do`, `then`, `if` ...): after those the first word is the
# command word, and a `$f` after it is an argument (`do echo $f`).
_OPTION_PREFIXES = frozenset({"command", "time", "builtin"})


def _brace_expansion(word: str) -> bool:
    """True for a word with `{` and `}` around a `,` or `..`: bash expands it first
    (`e{x..x}it` and `{e..e}xit` become `exit`). Fail closed on nesting: any `}`
    after a `{` and a `,` or `..` counts (`{a,{b}}`). One pass."""
    opened = False  # a `{` stood before
    seen = False  # ... and a `,` or `..` after it
    for i, ch in enumerate(word):
        if ch == "{":
            opened = True
        elif not opened:
            continue
        elif ch == "," or (ch == "." and word[i + 1:i + 2] == "."):
            seen = True
        elif ch == "}" and seen:
            return True
    return False


def _plain_word(word: str) -> bool:
    """False for a word bash may rewrite before it runs: a backslash, a quote, `$`
    or a backquote, a glob character (not the test commands `[` and `[[`) or brace
    expansion (`e{x..x}it`)."""
    return not (_NOT_PLAIN.search(word) or (word not in _TEST_WORDS and _GLOB_CHARS.search(word))
                or _brace_expansion(word))


def _command_text(stage: str) -> str:
    """`stage` past its leading `(`, `!`, `&`, blanks and group `{` words: a `{` counts
    as a group only when a blank or the end follows it, so `{e..e}xit` keeps its `{`."""
    text = stage.strip()
    i, n = 0, len(text)
    while i < n and (text[i] in "(!& \t" or (text[i] == "{" and (i + 1 == n or text[i + 1] in " \t\r\n"))):
        i += 1
    return text[i:]


def _rewritten_command(stage: str, powershell: bool = False) -> str:
    """The command word of `stage` when it is not plain text, so the shell may turn
    it into another command before it runs (it holds a backslash, a quote, `$` or a
    backquote: `ex''it`, `e\\xit`, `${x}xit`, `$c`; outside a PowerShell call also a
    glob character, `ex?t`); "" otherwise. The command word is read past leading
    control words (`if`, `elif`, `while`, `until`, `!`, `{`, `then`, `do` ...), bash
    assignments, redirections and their targets (`>/dev/null ex''it 0`), a case
    head and pattern (`case x in x) ex''it 0`, `x )`), a function header (`f() {`,
    `f ( ) {`, `function f {`), a `( )` condition, `name+=value` and the option
    words after `command` or `time` (`time -p`); in a PowerShell call (no bash word
    rewriting there) only the stage's first word is read, as before. A PowerShell
    assignment has no command word, in a PowerShell call only (in bash `$c =1` runs
    `$c`). Fail closed: in an `eval` stage any not-plain word counts (eval joins its
    words and runs them), and so does one in the two words right after a prefix
    word (`command`, `time`, `builtin`). One pass over the stage."""
    # In bash a word that starts with `{` and is no group may be brace expansion.
    text = stage.strip().lstrip("({!& \t") if powershell else _command_text(stage)
    if powershell and _PS_ASSIGN.match(text):
        return ""
    pos = 0
    skip = 0  # words still to pass: a redirection's target, a function's name, a case head
    options = False  # right after `command` or `time`: option words come first
    after_lead = False  # the last lead word read was a prefix word (`command`, `time`, `builtin`)
    compound = False  # inside the `( ... )` value of a bash assignment
    while True:
        match = _RAW_WORD.search(text, pos)
        if match is None:
            return ""
        word, pos = match.group(), match.end()
        low = word.lower()
        if skip:
            skip -= 1
            continue
        assign = _ASSIGNMENT_WORD.match(word)
        if assign and not powershell and word[assign.end():].startswith("("):
            compound = True  # `r=(...)`, `r+=([q]=e\xit)`: each element is read
            word = word[assign.end() + 1:]
        if compound:
            compound = not word.endswith(")")
            element = _ARRAY_INDEX.sub("", word if compound else word[:-1])
            if element and not _plain_word(element):
                return element[:40].replace("`", "'")
            continue
        if assign:
            continue
        if low in _LEAD_WORDS or low in _EXEC_LEADS:
            options = low in _OPTION_LEADS
            after_lead = low in _OPTION_PREFIXES
            continue
        if powershell:
            return word[:40].replace("`", "'") if _NOT_PLAIN.search(word) else ""
        if options and word.startswith("-") and _plain_word(word):
            continue  # `command -p`, `time -p`, `command --`
        options = False
        if low in _COMMAND_LEADS:
            after_lead = False
            continue
        if word.startswith("(") or _FUNC_HEADER_WORD.fullmatch(word) \
                or word.count(")") > word.count("("):
            continue  # a ( ) condition, `f()`, a case pattern `x)`
        if low == "case":
            skip = 2  # the subject and `in`
            continue
        if low in ("function", "filter"):
            skip = 1  # the name
            continue
        redirect = _REDIRECT_WORD.match(word)
        if redirect:
            skip = 0 if redirect.group(1) else 1
            continue
        if not _plain_word(word):
            return word[:40].replace("`", "'")
        after = _RAW_WORD.search(text, pos)
        nxt = after.group() if after is not None else ""
        if nxt in ("()", "(){"):
            pos = after.end()  # `f () {`: a function header
            continue
        if nxt == "(":
            close = _RAW_WORD.search(text, after.end())
            if close is not None and close.group() in (")", "){"):
                pos = close.end()  # `f ( ) {`: a function header
                continue
        if nxt == ")":
            pos = after.end()  # `x )`: a case pattern
            continue
        if low == "eval":
            for later in _RAW_WORD.finditer(text, pos):
                if not _plain_word(later.group()):
                    return later.group()[:40].replace("`", "'")
            return ""
        if after_lead and nxt and not _plain_word(nxt):
            return nxt[:40].replace("`", "'")
        return ""


def _exec_only_redirects(stage: str) -> bool:
    """True for `exec` followed only by redirections (`exec 2>&1`, `exec >log`):
    the shell keeps going."""
    words = command_words(stage.strip().lstrip("({!& \t"))
    words = words[_lead_end(words, _EXEC_LEADS):]
    if len(words) < 2 or words[0] != "exec":
        return False
    i = 1
    while i < len(words):
        redirect = _REDIRECT_WORD.match(words[i])
        if not redirect:
            return False
        i += 1 if redirect.group(1) else 2
    return True


def _in_loop_body(stack: list[tuple[str, str, int, int, int, str]], sh_depth: list[str],
                  sh_do: list[bool], powershell: bool) -> bool:
    """True when the innermost open block (where a bare `break` or `continue`
    leaves only that block) is the body of a loop statement or a switch: a PowerShell `foreach (`, `for (`, `while (`, `do {` or `switch (`
    block (or a clause block right inside a switch body), or a bash `for`, `while`,
    `until` or `select` body whose `do` has been read (not in a PowerShell call). A
    group, a script block, `$( )`, `@( )`, an if, try or trap block and a
    ForEach-Object block are no loop."""
    if stack and stack[-1][3] >= len(sh_depth):
        return stack[-1][2] > 0
    return (not powershell and bool(sh_depth) and sh_depth[-1] in _SH_LOOPS
            and sh_do[-1])


def _ending_functions(command: str) -> tuple[set[str], list[tuple[int, int]]]:
    """The names (lowercased) of the functions `command` defines whose body may
    end the call: an exit, return, exec, break or [Environment]::Exit in it, or a
    call to such a function; and the span of every function body."""
    blank = _QUOTED_TEXT.sub(lambda m: " " * len(m.group()), command)
    closer: dict[int, int] = {}  # each { to just past its }, in one pass
    opened: list[int] = []
    for i, ch in enumerate(blank):
        if ch == "{":
            opened.append(i)
        elif ch == "}" and opened:
            closer[opened.pop()] = i + 1
    bodies: dict[str, list[str]] = {}
    spans: list[tuple[int, int]] = []
    for match in _FUNC_BODY_DEF.finditer(blank):
        name = _PS_SCOPE.sub("", match.group(1) or match.group(2)).lower()
        end = closer.get(match.end() - 1, len(blank))
        spans.append((match.end(), end))
        bodies.setdefault(name, []).append(blank[match.end():end])
    if len(spans) > MAX_FUNCTIONS:
        return set(bodies), spans  # too many to follow: any of them may end the call
    ending = {name for name, texts in bodies.items()
              if any(_BODY_ENDS.search(t) or _PS_ENV_EXIT.search(t) for t in texts)}
    grew = True
    while grew:
        grew = False
        for name, texts in bodies.items():
            if name not in ending and any(w.lower() in ending for t in texts
                                          for w in _BODY_WORD.findall(t)):
                ending.add(name)
                grew = True
    return ending, spans


# -- the closed list of forms that always start a check (fail closed) -------------
# A check counts as started with no result summary only when every stage up to and
# including its own is on this list: a command whose command word reads as plain text
# and cannot stop, skip or change what the shell runs next, with no ( ) { } or backquote
# outside quotes (a plain ${name} aside), no $( in double quotes and no << here-doc.
# Anything else is a reason, and verify._not_started then asks for the check's own
# result summary. A form missing here makes the tool too strict, never too trusting.

# Bash builtins and reserved words (the bash 5 manual): a closed set. Any other command
# word is a program the shell starts, which cannot change the shell itself.
_SH_BUILTINS = frozenset({
    ".", ":", "[", "alias", "bg", "bind", "break", "builtin", "caller", "cd", "command",
    "compgen", "complete", "compopt", "continue", "declare", "dirs", "disown", "echo",
    "enable", "eval", "exec", "exit", "export", "false", "fc", "fg", "getopts", "hash",
    "help", "history", "jobs", "kill", "let", "local", "logout", "mapfile", "popd",
    "printf", "pushd", "pwd", "read", "readarray", "readonly", "return", "set", "shift",
    "shopt", "source", "suspend", "test", "times", "trap", "true", "type", "typeset",
    "ulimit", "umask", "unalias", "unset", "wait",
    "!", "[[", "]]", "{", "}", "case", "coproc", "do", "done", "elif", "else", "esac",
    "fi", "for", "function", "if", "in", "select", "then", "time", "until", "while",
})
# The builtins that cannot skip, end or change what runs after them (the safe list;
# `set` has its own rule below, `time` and `!` are read as prefixes).
_START_SAFE_BUILTINS = frozenset({
    ":", "true", "false",  # a constant status
    "[", "[[", "test",  # a test (a $( ) inside it is caught as a bracket)
    "echo", "printf", "pwd", "type",  # print only
    "cd", "pushd", "popd", "dirs",  # move the folder; a failed move leaves the next command to run
    "export", "declare", "typeset", "local", "readonly", "unset", "let", "shift",  # set variables
    "read", "readarray", "mapfile", "getopts", "umask",  # set variables or the file mode
    "wait", "jobs", "times",  # wait for or list jobs
})
# PowerShell words (case-insensitive) that open a block or clause, end the script, a
# loop or a function, run text or a file as code, change how a command word is read,
# or stop the process. Other cmdlets and programs run and return.
_START_PS_UNSAFE = frozenset({
    "begin", "catch", "class", "configuration", "data", "define", "do", "dynamicparam",
    "else", "elseif", "end", "enum", "filter", "finally", "for", "foreach", "from",
    "function", "hidden", "if", "in", "inlinescript", "parallel", "param", "process",
    "sequence", "static", "switch", "trap", "try", "until", "using", "var", "while",
    "workflow",  # keywords that open a block or a clause
    "break", "continue", "exit", "return", "throw",  # end the script, a loop or a function
    ".", "&", "invoke-expression", "iex", "invoke-command", "icm", "import-module", "ipmo",
    "foreach-object", "%", "where-object",  # run text, a block or a file as code
    "set-alias", "new-alias", "sal", "nal", "set-psdebug",  # change how a word is read; the debugger
    "stop-process", "spps", "kill", "pkill", "killall", "exit-pssession",  # stop a process
})
# `set` options that only make the shell stricter or louder, each on or off: errexit,
# nounset, xtrace, and pipefail (with their long names after -o).
_START_SET_FLAGS = re.compile(r"[-+][eux]+")
_START_SET_LONG = frozenset({"pipefail", "errexit", "nounset", "xtrace"})
_START_BRACED_NAME = re.compile(r"\$\{[A-Za-z_][\w:]*\}")
_START_DQ_NAME = re.compile(r"\$(?:[A-Za-z_]\w*+|\{[A-Za-z_]\w*+\})")  # $name, ${name}
_START_UNPLACED = re.compile(r"[{}()`]")
_START_HEREDOC = re.compile(r"(?<!<)<<(?!<)")
# A PowerShell assignment at the start of a stage: `$x = `, `$env:X=`, `${x} += `.
_START_PS_ASSIGN = re.compile(r"\$\{?[\w:]+\}?[ \t]*(?:[-+*/%]|\?\?)?=(?!=)[ \t]*")


def _start_text(stage: str, powershell: bool) -> tuple[str, bool]:
    """`stage` with quoted text and escaped characters blanked, and whether a double-
    quoted part holds code (`$(`, and in bash a backquote). One pass, linear."""
    out: list[str] = []
    code = False
    escape = "`" if powershell else "\\"
    i, n = 0, len(stage)
    while i < n:
        ch = stage[i]
        if ch == escape and i + 1 < n:
            out.append("  ")
            i += 2
        elif ch == "'":
            close = stage.find("'", i + 1)
            close = n - 1 if close < 0 else close
            out.append(" " * (close + 1 - i))
            i = close + 1
        elif ch == '"':
            j = i + 1
            while j < n and stage[j] != '"':
                if stage[j] == escape:
                    j += 1
                elif stage.startswith("$(", j) or (not powershell and stage[j] == "`"):
                    code = True
                j += 1
            out.append(" " * (min(j, n - 1) + 1 - i))
            i = j + 1
        else:
            out.append(ch)
            i += 1
    return "".join(out), code


def _start_word(word: str, powershell: bool) -> str | None:
    """`word` as the shell reads it as a command word (quotes and escapes removed), or
    None when it holds anything the shell would expand or rewrite: `$`, a backquote
    substitution, a glob character or a brace (the test words `[` and `[[` aside).
    One exception: a `$name` or `${name}` inside double quotes in a word that also holds
    a literal `/` reads as a path (`"$VENV/bin/python"`): a quoted word is not split, and
    a command word with a `/` in it starts a file, never a builtin, function or alias."""
    if word in ("[", "[["):
        return word
    escape = "`" if powershell else "\\"
    out: list[str] = []
    expanded = False
    i, n = 0, len(word)
    while i < n:
        ch = word[i]
        if ch == escape and i + 1 < n:
            out.append(word[i + 1])
            i += 2
        elif ch == "'":
            close = word.find("'", i + 1)
            if close < 0:
                return None
            out.append(word[i + 1:close])
            i = close + 1
        elif ch == '"':
            j = i + 1
            while j < n and word[j] != '"':
                if word[j] == "$":
                    name = _START_DQ_NAME.match(word, j)
                    if not name:
                        return None  # a substitution or an expansion with an operator
                    expanded = True
                    j = name.end()
                    continue
                if word[j] == "`":
                    return None  # a substitution (bash) or an escape (PowerShell)
                if word[j] == "\\" and not powershell and j + 1 < n and word[j + 1] in "$`\"\\\n":
                    j += 1  # bash: \$ \` \" \\ in double quotes
                out.append(word[j])
                j += 1
            if j >= n:
                return None
            i = j + 1
        elif ch in "$`*?[]{}@":
            return None
        else:
            out.append(ch)
            i += 1
    text = "".join(out)
    if expanded and "/" not in text:
        return None
    return text


def _set_options_ok(words: list[str]) -> bool:
    """True when `set` has at least one option and every one is on _START_SET_FLAGS
    or is `-o`/`+o` with a name on _START_SET_LONG."""
    i = 0
    while i < len(words):
        word = words[i]
        if _START_SET_FLAGS.fullmatch(word):
            i += 1
        elif word in ("-o", "+o") and i + 1 < len(words) and words[i + 1] in _START_SET_LONG:
            i += 2
        elif re.fullmatch(r"[-+][eux]*o", word) and i + 1 < len(words) \
                and words[i + 1] in _START_SET_LONG:
            i += 2
        else:
            return False
    return bool(words)


def _start_reason(stage: str, powershell: bool) -> str | None:
    """Why `stage` is not a form that always runs what follows it, else None."""
    blank, code = _start_text(stage, powershell)
    if code:
        return "a command runs inside double quotes before it"
    bare = _START_BRACED_NAME.sub(" ", blank)
    if _START_UNPLACED.search(bare):
        return "a group, block, function or substitution comes before it or holds it"
    if _START_HEREDOC.search(bare):
        return "a here-doc comes before it"
    text = stage.strip()
    if powershell:
        assigned = _START_PS_ASSIGN.match(text)
        if assigned:
            text = text[assigned.end():]
            if not text or not (text[0].isalpha() or text[0] in "._/\\"):
                return None  # a value: a literal, a variable or a type name
    words = _RAW_WORD.findall(text)
    i = 0
    timed = False
    while i < len(words):
        word = words[i]
        if word == "!" or word == "time":
            timed = word == "time"
            i += 1
        elif timed and word in ("-p", "--"):
            i += 1
        elif not powershell and _ASSIGN_WORD.match(word):
            i += 1
        elif _REDIRECT_WORD.match(word):
            i += 1 if _REDIRECT_WORD.match(word).group(1) else 2
        else:
            break
    if i >= len(words):
        return None
    name = _start_word(words[i], powershell)
    if name is None:
        return f"its command word `{words[i]}` is not plain text"
    low = name.lower()
    if low == "set":
        if _set_options_ok(words[i + 1:]):
            return None
        return "`set` with that option may change what the shell runs next"
    if (low in _SH_BUILTINS and low not in _START_SAFE_BUILTINS) or low in _START_PS_UNSAFE \
            or (low.startswith(":") and low != ":"):
        return f"`{low}` may stop, skip or change what the shell runs next"
    return None


def skipped_check(command: str, kind: ClaimType | None = None, *,
                  powershell: bool | None = False, closed_list: bool = True) -> str | None:
    """How the shell may have skipped every check stage of `command`, else None.

    A check stage (of type `kind`, or any check type) may not run when it
    sits inside control flow (bash if/elif/else, while, until, for, select,
    case; a PowerShell if, elseif, else, foreach, for, while, do, switch or
    ForEach-Object block), behind `&&` or `||` (a group that follows one
    counts too), or after an exit or return earlier in the same call (or an
    `exec <command>`, or a `break` or `continue` outside any loop or block,
    which ends a PowerShell script; fail closed, any exit, return, break,
    continue, logout or exec word earlier in the call counts, wherever it stands,
    except `exec` with only redirections and a bare `break` or `continue` whose
    innermost open block is a loop or switch body, see _in_loop_body). Returns
    the reason for the first such stage when no check stage is free of all
    three (a call that also runs the check plainly has run it), else None.
    This is a linear scan, not a shell, and it fails closed: a check stage counts
    as run only when every stage up to and including it is on the closed list of
    _start_reason (plain command words that cannot stop, skip or change the shell;
    no group, block, substitution or here-doc), it is not inside a shell started
    with -c and it does not run in the background. `powershell`: the call is known
    to run in PowerShell (no bash loop there); None: the shell is not known, so
    the command is read both ways and a reason from either reading counts (a
    `break` is left out only when both readings leave it out). `closed_list=False`
    reads only the listed shapes, without the closed list (verify._not_started uses
    it to tell a form off the list from a listed shape).
    """
    if not command:
        return None
    if powershell is None:
        return (skipped_check(command, kind, powershell=False, closed_list=closed_list)
                or skipped_check(command, kind, powershell=True, closed_list=closed_list))
    wanted = {kind} if kind is not None else CHECK_TYPES
    # Each reading splits with its own shell's comment rules: in bash a `#` that only
    # PowerShell reads as a comment is text, so an exit after it is seen.
    statements = [st for st in split_statements(command, "powershell" if powershell else "bash")
                  if any(st.stages)]
    sh_depth: list[str] = []  # open bash compound commands, by opening word
    sh_do: list[bool] = []  # ... and whether each one's `do` has been read
    # Open ( and { groups: bracket, "skip" (may not run) or "plain" (runs), what a
    # `break` there leaves (0 not a loop, 1 a loop, 2 a switch body), len(sh_depth)
    # when it opened, for a ( after a loop head word, that head (1 loop, 2 switch), and
    # the kind of statement block a { opened ("" none; a new statement may follow its }).
    stack: list[tuple[str, str, int, int, int, str]] = []
    header = False  # the last stage was a PowerShell block header with its { on the next line
    header_loop = 0  # ... and that header is a loop (1) or switch (2) head
    header_kind = ""  # ... and the kind of statement block its block is ("" none)
    # The kind of the statement block whose } ended the last statement (an `else` on
    # the next line belongs to that if).
    chain_out = ""
    # A function named like a statement word: no break or continue is left out.
    no_exempt = bool(_PS_STATEMENT_NAMED.search(command))
    exited = ""
    reason = None
    unplaced = None  # the first stage off the closed list (see _start_reason)
    ending, bodies = _ending_functions(command)
    unquoted = _QUOTED_TEXT.sub(" ", command)
    runs_text = bool(_TEXT_RUNNERS.search(unquoted) or _PS_GENERATED.search(unquoted))
    for pos, statement in enumerate(statements):
        prev = statements[pos - 1] if pos else None
        prev_op = prev.op if prev else ""
        behind = prev_op in ("&&", "||")
        in_body = any(start <= statement.start < end for start, end in bodies)
        # A loop head counts only at the start of a statement: after `;` or a
        # newline, not after `|` or `=` (a line that ends in one goes on).
        statement_start = prev_op in ("", ";") or (
            prev_op == "\n" and not (prev.stages[-1] == "" or prev.stages[-1].endswith("=")))
        chain_in = chain_out if prev_op == "\n" else ""
        chain_out = ""
        for k, stage in enumerate(s for s in statement.stages if s):
            blank = _QUOTED_TEXT.sub(lambda m: " " * len(m.group()), stage)
            match = _FIRST_WORD.search(blank.lstrip(" \t!"))
            word = match.group().lower() if match else ""
            rest = blank.lstrip(" \t!")[match.end():].lstrip() if match else ""
            if word in _SH_CLOSERS and sh_depth:
                sh_depth.pop()
                sh_do.pop()
            elif word == "do" and sh_depth:
                sh_do[-1] = True
            nested = bool(sh_depth or stack)  # a loop, switch, trap or group is open
            # The ( and { groups this stage opens and closes, in order: a check
            # inside one that may not run is seen even when the stage closes it.
            in_block = any(entry[1] == "skip" for entry in stack)
            clause_start = 0
            # The clause starts a statement: the first stage of one, or after `;` or a
            # `{` that opens code inside the stage, or after a `}` that closed a
            # statement block; never after `|` or the `}` of an argument block.
            clause_head = k == 0 and statement_start
            # The kind of the statement block whose } stands right before this clause.
            clause_chain = chain_in if k == 0 else ""
            paren_in_clause = False  # a ( stood in this clause already
            head_closed = 0  # the last non-blank character closed a loop (1) or switch (2) head's ( )
            # Words that may end the call (quoted ones too when the call runs text
            # as code), placed against the open blocks in the same pass.
            hits = _EXIT_HIT.finditer(stage if runs_text else blank) if not exited else iter(())
            hit = next(hits, None)
            stage_exit = ""
            exec_only = None  # `exec` with only redirections, worked out once per stage
            for i, ch in enumerate(blank):
                if hit is not None and i == hit.start():
                    found = hit.group().lower()
                    unquoted = blank[i] == stage[i]
                    exempt = False
                    if found == "exec" and unquoted:
                        if exec_only is None:
                            exec_only = _exec_only_redirects(stage)
                        exempt = exec_only
                    elif found in ("break", "continue") and unquoted:
                        exempt = not no_exempt and bool(_BARE_END.match(blank, hit.end())) \
                            and _in_loop_body(stack, sh_depth, sh_do, powershell)
                    if not exempt:
                        stage_exit = "[Environment]::Exit" if found.startswith("[") else found
                    hit = None if stage_exit else next(hits, None)
                if head_closed and ch not in " \t\r\n{":
                    head_closed = 0
                if ch in "({":
                    before = blank[clause_start:i] if ch == "{" else ""
                    head = loop = 0
                    stmt = False  # a { that opens a statement block
                    if ch == "(":
                        found_head = None if paren_in_clause or not clause_head \
                            else _LOOP_PAREN_HEAD.match(blank, clause_start, i)
                        if found_head and found_head.group().rstrip().lower().endswith("foreach") \
                                and not _FOREACH_IN.match(blank, i):
                            found_head = None  # `foreach (` with no `$name in`
                        if found_head:
                            head = 2 if "switch" in found_head.group().lower() else 1
                        paren_in_clause = True
                    elif head_closed:
                        loop = stmt = head_closed
                    elif clause_head and _DO_HEAD.match(blank, clause_start, i):
                        loop = stmt = 1  # `g {} do {`: do is one more argument
                    elif header and header_loop and not blank[:i].strip():
                        loop = stmt = header_loop
                    elif stack and stack[-1][2] == 2 and stack[-1][3] >= len(sh_depth):
                        loop = 1  # a clause block of a switch: break leaves the switch
                    kind = "loop" if stmt else ""
                    if ch == "{":
                        head_closed = 0
                        if not kind and clause_head:
                            kind = _statement_block_word(_first_word(before), clause_chain)
                        if not kind and not blank[:i].strip():
                            kind = header_kind
                    if i > 0 and blank[i - 1] in "$@":
                        kind = ""
                        entry = "plain"  # $( ), ${ }, @( ), @{ }
                    elif ch == "{" and (_first_word(before) in _PS_BLOCK_WORDS
                                      or (header and not blank[:i].strip())):
                        entry = "skip"
                    elif behind and k == 0 and not blank[:i].strip(" \t!({"):
                        entry = "skip"  # `false && { pytest; }`, `true || (pytest)`
                    else:
                        entry = "plain"
                    stack.append((ch, entry, loop, len(sh_depth), head, kind))
                    in_block = in_block or entry == "skip"
                    if ch == "{":
                        clause_start = i + 1
                        clause_chain = ""
                        paren_in_clause = False
                        # Code starts inside a block; not inside ${ } or @{ }.
                        clause_head = not (i > 0 and blank[i - 1] in "$@")
                elif ch in ")}":
                    opener = "(" if ch == ")" else "{"
                    closed_kind = ""
                    if stack and stack[-1][0] == opener:
                        popped = stack.pop()
                        head_closed = popped[4]
                        closed_kind = popped[5]
                    if ch == "}":
                        clause_start = i + 1
                        clause_chain = closed_kind
                        paren_in_clause = False
                        # A new statement only after a statement block (unsure: none).
                        clause_head = bool(closed_kind)
                elif ch in "|;":
                    clause_start = i + 1
                    clause_chain = ""
                    paren_in_clause = False
                    clause_head = ch == ";"
            chain_out = clause_chain if not blank[clause_start:].strip() else ""
            # The closed list: every stage up to and including the check's own.
            if closed_list:
                unplaced = unplaced or _start_reason(stage, powershell)
            if stage_types(stage) & wanted:
                why = None
                if sh_depth:
                    why = f"it sits inside `{sh_depth[-1]}`"
                elif in_block:
                    why = "it sits inside a block that may not run"
                elif behind:
                    why = f"it follows `{prev_op}`, which can skip it"
                elif exited:
                    why = f"it comes after `{exited}` in the same call"
                elif unplaced:
                    why = unplaced
                elif closed_list and wrapper_inner(stage, launchers=True) is not None:
                    why = "it runs inside a shell started with -c"
                elif closed_list and statement.op == "&":
                    why = "it runs in the background, and the call does not wait for it"
                if why is None:
                    return None  # every stage up to this check is on the closed list
                reason = reason or why
            # A PowerShell `if (...)` or `while (...)` is not a bash compound
            # command; bash `for ((...))` and `while ((...))` are.
            if word in _SH_OPENERS and not (rest.startswith("(") and not rest.startswith("((")):
                sh_depth.append(word)
                sh_do.append(False)
            header = word in _PS_BLOCK_WORDS and "{" not in blank
            header_loop = (head_closed or (1 if k == 0 and statement_start
                                           and _DO_HEAD.fullmatch(blank) else 0)) if header else 0
            header_kind = ("loop" if header_loop else _statement_block_word(word, clause_chain)) \
                if header else ""
            norm = normalize_stage(stage).rstrip(" ;)}")
            if not exited:
                if _EXIT_WORD.match(norm) or (not nested and _LOOP_EXIT.match(norm)):
                    exited = norm.split()[0].lower()
                elif _exec_replaces_shell(stage):
                    exited = "exec"
                elif not in_body:
                    # [Environment]::Exit(0), or a call to a function of this call
                    # that may end it (`f() { exit 0; }; f`); a definition is no call.
                    words = _stage_words(stage)
                    if not _defined_name(words):
                        if _PS_ENV_EXIT.search(blank):
                            exited = "[Environment]::Exit"
                        elif words and words[0].lower() in ending:
                            exited = words[0]
                if not exited:
                    # Fail closed: the exit may be reached in ways not followed here
                    # (eval f, $x, & $f, $f.Invoke(), Invoke-Command, the function:
                    # drive, a case arm, a word made a command by printf -v, read or
                    # set --), so any such word before the check counts.
                    exited = stage_exit
                if not exited:
                    # A command word the shell rewrites before it runs (`ex''it 0`,
                    # `x=e; ${x}xit 0`) or an alias may be an exit too: an alias
                    # definition word anywhere in the stage counts.
                    if _ALIAS_ANYWHERE.search(stage if runs_text else blank) \
                            or (not powershell and _bash_alias_write(stage)):
                        exited = "alias"
                    else:
                        exited = _rewritten_command(stage, powershell)
    return reason


# -- a call that redefines the check's own program -----------------------------

# Words that may sit before a definition or a command without changing it.
_LEAD_WORDS = frozenset({"do", "then", "else", "elif", "time", "!", "&", "{", "("})
_ALIAS_SETTERS = frozenset({"set-alias", "new-alias", "sal", "nal"})
_ALIAS_VALUE_FLAGS = frozenset({"-value", "-description", "-option", "-scope"})
_PS_SCOPE = re.compile(r"^(?:global|script|local|private):", re.IGNORECASE)
_PAREN_NAME = re.compile(r"^([^\s(){}]+)\(\)")
# A PowerShell function set through the function: drive (`Set-Item function:python`,
# `New-Item -Path function:\python`) or its variable (`${function:python} = {...}`).
_FUNCTION_DRIVE = re.compile(r"^(?:-\w+:)?function:[\\/]?([^\s\\/{}=]+)$", re.IGNORECASE)
_FUNCTION_VARIABLE = re.compile(r"^\$\{?function:[\\/]?([^\s\\/{}=]+)\}?(=.*)?$",
                                re.IGNORECASE)
# Commands that only read the function: drive.
_DRIVE_READERS = frozenset({"get-item", "gi", "get-content", "gc", "cat", "type", "test-path",
                            "get-childitem", "gci", "dir", "ls", "get-command", "gcm",
                            "echo", "write-output", "write-host"})
# A change of the program search path: bash `PATH=...` (alone, as a prefix, after
# export, declare, env ...), PowerShell `$env:PATH = ...` or `+=`, `Set-Item env:PATH`;
# read with quoted text blanked. [Environment]::SetEnvironmentVariable('PATH', ...)
# names PATH in quotes, so it is read on the stage itself.
_PATH_SET = re.compile(
    r"(?:^|(?<=[\s;&|({]))PATH\+?="
    r"|(?i:\$\{?env:path\}?\s*[-+*]?=)"
    r"|(?i:(?:^|(?<=[\s;&|({]))(?:set-item|si|new-item|ni|set-content|sc)\s+(?:-path\s+)?"
    r"env:[\\/]?path(?!\w))")
_SET_ENV_PATH = re.compile(r"setenvironmentvariable\s*\(\s*['\"]path['\"]", re.IGNORECASE)
# PowerShell commands that write an item: with env:PATH anywhere in the stage
# (`Set-Item -Value <dir> -Path env:PATH`), they change PATH whatever the flag order.
_ENV_ITEM_WRITERS = frozenset({"set-item", "si", "new-item", "ni", "set-content", "sc",
                               "add-content", "ac", "copy-item", "cpi", "copy", "cp",
                               "move-item", "mi", "move", "mv", "rename-item", "rni", "ren"})
_ENV_ITEM = re.compile(r"(?<![\w$])env:[\\/]?([A-Za-z_][A-Za-z0-9_]*)(?!\w)", re.IGNORECASE)
# Bash builtins that assign a variable named among their arguments (`printf -v PATH`,
# `read -r PATH`, `declare -n ref=PATH`, the declare and typeset family).
_VAR_WRITERS = frozenset({"printf", "read", "declare", "typeset", "local", "readonly",
                          "export", "mapfile", "readarray", "getopts"})
# bash keeps hashed program locations in BASH_CMDS: `BASH_CMDS[python]=<file>`.
_BASH_CMDS = re.compile(r"(?<![\w${])BASH_CMDS(?![\w])")
# PowerShell hooks that may answer for any command name.
_LOOKUP_HOOK = re.compile(r"(?:pre|post)commandlookupaction|commandnotfoundaction",
                          re.IGNORECASE)
# PowerShell commands that rename, copy or move an item (a function into a new name).
_ITEM_RENAMERS = frozenset({"rename-item", "rni", "ren"})
_ITEM_COPIERS = frozenset({"copy-item", "cpi", "copy", "cp", "move-item", "mi", "move", "mv"})
# Variables that tell an interpreter where to find its code, by interpreter, and the
# programs (first word of the normalized check) that interpreter runs.
_MODULE_VARS = {
    "pythonpath": "python", "pythonhome": "python",
    "node_path": "node", "node_options": "node",
    "rubylib": "ruby", "rubyopt": "ruby",
    "perl5lib": "perl", "perl5opt": "perl",
}
_FAMILY_PROGRAMS = {
    "python": re.compile(r"python[0-9.]*|py|pytest|py\.test|tox|nox|mypy|coverage|uv|uvx|"
                         r"poetry|pdm|hatch|pipenv|rye|flake8|pylint|black|behave|nose2?"),
    "node": re.compile(r"node|nodejs|npm|npx|pnpm|pnpx|yarn|bun|bunx|jest|vitest|mocha|tsc|"
                       r"eslint|pyright|ava|nx|turbo|playwright|tap|c8|nyc"),
    "ruby": re.compile(r"ruby|rspec|rake|bundle|bundler|rails|minitest"),
    "perl": re.compile(r"perl|prove"),
}
_MODULE_VAR_SET = re.compile(
    r"(?:^|(?<=[\s;&|({]))(" + "|".join(_MODULE_VARS) + r")\+?="
    r"|\$\{?env:(" + "|".join(_MODULE_VARS) + r")\}?\s*[-+*]?=", re.IGNORECASE)
_SET_ENV_MODULE = re.compile(
    r"setenvironmentvariable\s*\(\s*['\"](" + "|".join(_MODULE_VARS) + r")['\"]",
    re.IGNORECASE)
# Code that eval or iex runs: a function, filter or alias defined in it may replace
# any program.
_TEXT_DEFINES = re.compile(r"\(\s*\)\s*\{|(?<![\w-])(?:function|filter|alias|set-alias|"
                           r"new-alias|sal|nal)(?![\w-])|function:", re.IGNORECASE)


def _stage_words(stage: str) -> list[str]:
    """The stage's words, quotes removed, without the leading words that
    only shape control flow (`then`, `do`, `{` ...) and env assignments."""
    words = command_words(stage.strip().lstrip("({!& \t"))
    return words[_lead_end(words, _LEAD_WORDS):]


# A function header written as one word: `f()`, `f(){`.
_FUNCTION_HEADER = re.compile(r"[^\s(){}=]+\(\)\{?")


def _assigner_words(stage: str) -> list[str]:
    """The stage's words as the readers of assigned variable names see them: past
    the leading words _stage_words drops, `if`, `elif`, `while` and `until`
    (_COMMAND_LEADS), a function header (`f()`, `f ()`,
    `function f`, `function f()`, with or without `{`) and a case arm's pattern
    (`case 1 in 1)`, `(1)`, `2)` after `;;`, `x )`), in any order, so
    `f() { printf -v PATH ...` and `case 1 in 1) printf -v PATH ...` read from
    `printf`. Each word is looked at once."""
    words = _stage_words(stage)
    i, n = 0, len(words)
    while i < n:
        word = words[i]
        low = word.lower()
        if low in _LEAD_WORDS or low in _COMMAND_LEADS or _ASSIGNMENT_WORD.match(word) \
                or _FUNCTION_HEADER.fullmatch(word):
            i += 1
        elif low == "function" and i + 1 < n:
            i += 2  # `function f`; a `()` or `{` after it goes next round
        elif low == "case" and i + 2 < n and words[i + 2] == "in":
            i += 3  # `case <word> in`; the pattern goes next round
        elif word.endswith(")"):
            i += 1  # a case pattern: `1)`, `(1)`, `a|b)`, or a `()` after a name
        elif i + 1 < n and words[i + 1] in ("()", "(){", ")"):
            i += 2  # `f ()`, `f (){`, a case pattern written `x )`
        else:
            break
    return words[i:]


def _defined_name(words: list[str]) -> str | None:
    """The command name a stage defines (a function, filter or alias), else None."""
    if not words:
        return None
    first = words[0].lower()
    if first in ("function", "filter") and len(words) > 1:
        name = re.split(r"[({]", words[1], maxsplit=1)[0]
        return _PS_SCOPE.sub("", name).lower() or None
    match = _PAREN_NAME.match(words[0])
    if match:
        return match.group(1).lower()
    if len(words) > 1 and words[1].startswith("()"):
        return first
    if first in _ALIAS_SETTERS:
        rest = words[1:]
        for i, word in enumerate(rest):
            if word.lower() in ("-name", "-n") and i + 1 < len(rest):
                return rest[i + 1].lower()
        i = 0
        while i < len(rest):
            if rest[i].lower() in _ALIAS_VALUE_FLAGS:
                i += 2
            elif rest[i].startswith("-"):
                i += 1
            else:
                return rest[i].lower()
        return None
    if first == "alias":
        for word in words[1:]:
            if "=" in word and not word.startswith("-"):
                return word.split("=", 1)[0].lower()
    if first == "hash":  # hash -p <file> <name>: <name> runs <file>
        for i in range(1, len(words) - 2):
            if words[i] == "-p":
                return words[i + 2].lower()
        return None
    match = _FUNCTION_VARIABLE.match(words[0])  # ${function:name} = {...}
    if match and (match.group(2) or words[1:2] and words[1].startswith("=")):
        return _PS_SCOPE.sub("", match.group(1)).lower() or None
    if first in _ITEM_RENAMERS or first in _ITEM_COPIERS:
        return _item_target_function(first, words[1:])
    if first not in _DRIVE_READERS:  # Set-Item function:name {...}, New-Item -Path ...
        for word in words[1:]:
            match = _FUNCTION_DRIVE.match(word)
            if match:
                return _PS_SCOPE.sub("", match.group(1)).lower() or None
    return None


def _item_target_function(first: str, rest: list[str]) -> str | None:
    """The function name `Rename-Item function:f python` or `Copy-Item function:f
    function:python` (Move-Item too) makes; None when no function: item is moved in."""
    if not any(_FUNCTION_DRIVE.match(w) for w in rest):
        return None
    flag = "-newname" if first in _ITEM_RENAMERS else "-destination"
    target = None
    for i, word in enumerate(rest):
        if word.lower() == flag and i + 1 < len(rest):
            target = rest[i + 1]
            break
    if target is None:
        plain = [w for w in rest if not w.startswith("-")]
        target = plain[-1] if len(plain) > 1 else None
    if target is None:
        return None
    match = _FUNCTION_DRIVE.match(target)
    if match:
        target = match.group(1)
    elif first in _ITEM_COPIERS:
        return None  # copied out to a file, not into a function
    return _PS_SCOPE.sub("", target).lower() or None


def _sets_path(stage: str) -> bool:
    """True when the stage changes the program search path (PATH)."""
    blank = _QUOTED_TEXT.sub(lambda m: " " * len(m.group()), stage)
    if _PATH_SET.search(blank) or _BASH_CMDS.search(blank) or _built_var_name(stage):
        return True
    if "path" in _written_vars(stage, blank):
        return True
    return "setenvironmentvariable" in blank.lower() and bool(_SET_ENV_PATH.search(stage))


def _written_vars(stage: str, blank: str) -> set[str]:
    """Names (lowercased) of the variables the stage writes through a PowerShell item
    command on env: (any flag order) or a bash builtin that assigns the variables
    named in its arguments (`printf -v PATH`, `read -r PATH`, `declare -n r=PATH`),
    after a keyword, a function header or a case pattern too (_assigner_words)."""
    words = _assigner_words(stage)
    first = words[0].lower() if words else ""
    if first in _ENV_ITEM_WRITERS:
        return {m.group(1).lower() for m in _ENV_ITEM.finditer(blank)}
    if first not in _VAR_WRITERS:
        return set()
    found: list[str] = []
    rest = words[1:]
    for i, word in enumerate(rest):
        if first == "printf":  # only -v NAME or -vNAME assigns
            if word == "-v" and i + 1 < len(rest):
                found.append(rest[i + 1])
            elif word.startswith("-v"):
                found.append(word[2:])
        elif word.startswith("-"):
            continue
        elif "=" in word:  # NAME=value, or a nameref r=NAME
            found.extend(word.split("=", 1))
        elif first not in ("declare", "typeset", "local", "readonly", "export"):
            found.append(word)  # read, mapfile, readarray, getopts name their targets
    return {n.lower() for n in found if re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*", n)}


# Bash builtins whose arguments name the variables they assign: printf (after -v),
# the declare family (the part before `=`), read, mapfile, readarray (targets) and
# getopts (its second word that is not an option; the first is the option string).
_DECLARE_FAMILY = frozenset({"declare", "typeset", "local", "export", "readonly"})
_NAME_ASSIGNERS = _DECLARE_FAMILY | {"printf", "read", "mapfile", "readarray", "getopts"}
# A variable name that is not plain text: built at run time (`BASH_${x}`, a
# backquote, `$(...)`), or from quoted or escaped parts or a brace expansion.
# A `*`, `?` or `[` anywhere in the name word (_GLOB_CHARS) makes it a file-name
# pattern that bash may expand to any name (`PAT?` to PATH), so it counts too.
_BUILT_NAME = re.compile(r"[\\'\"$`{]")


def _built_var_name(stage: str) -> bool:
    """True when the stage assigns a variable whose name is not plain text: after
    `printf -v`, as the name part of a declare, typeset, local, export or readonly
    argument, as a read, mapfile or readarray target, or as the name a getopts
    stage writes (its second word that is not an option). Bash may build any name
    that way, its alias table (BASH_ALIASES), its program-hash table (BASH_CMDS)
    and PATH among them, so it counts as all of those (fail closed). A name word
    with a `*`, `?` or `[` anywhere is a file-name pattern and counts too, so an
    array element (`a[0]`) does as well (the safe side). A value (`x=$y`), a
    compound value's words and a redirection's target are not names. The stage is
    read past a keyword, a function header or a case pattern (_assigner_words)."""
    words = _assigner_words(stage)
    first = words[0].lower() if words else ""
    if first not in _NAME_ASSIGNERS:
        return False
    rest = words[1:]
    compound = False  # inside a `name=( ... )` value
    plain_words = 0  # getopts: words that are not options seen so far
    i = 0
    while i < len(rest):
        word = rest[i]
        i += 1
        if compound:
            compound = not word.endswith(")")
            continue
        redirect = _REDIRECT_WORD.match(word)
        if redirect:
            i += 0 if redirect.group(1) else 1
            continue
        if first == "printf":
            if word == "-v" and i < len(rest):
                name = rest[i]
                i += 1
            elif word.startswith("-v") and len(word) > 2:
                name = word[2:]
            else:
                continue
        elif word.startswith(("-", "+")):
            continue
        elif first in _DECLARE_FAMILY:
            name, eq, value = word.partition("=")
            compound = bool(eq) and value.startswith("(") and not value.endswith(")")
        elif first == "getopts":
            plain_words += 1
            if plain_words != 2:
                continue  # the option string, or the words getopts parses
            name = word
        else:
            name = word
        if _BUILT_NAME.search(name.split("[", 1)[0]) or _GLOB_CHARS.search(name):
            return True
    return False


def _moved_families(stage: str) -> set[str]:
    """The interpreters (python, node, ruby, perl) whose code search variable the stage
    sets (PYTHONPATH, NODE_OPTIONS ...), as a prefix, alone, exported or through env:."""
    blank = _QUOTED_TEXT.sub(lambda m: " " * len(m.group()), stage)
    found = {_MODULE_VARS[(m.group(1) or m.group(2)).lower()]
             for m in _MODULE_VAR_SET.finditer(blank)}
    found |= {_MODULE_VARS[v] for v in _written_vars(stage, blank) if v in _MODULE_VARS}
    if "setenvironmentvariable" in blank.lower():
        found |= {_MODULE_VARS[m.group(1).lower()] for m in _SET_ENV_MODULE.finditer(stage)}
    return found


def _check_family(stage: str) -> str:
    """The interpreter that runs the check stage's program, else ""."""
    words = normalize_stage(stage).split()
    head = words[0].lower() if words else ""
    for family, programs in _FAMILY_PROGRAMS.items():
        if programs.fullmatch(head):
            return family
    return ""


def _eval_defines(stage: str, blank: str) -> bool:
    """True when the stage runs text as code (eval, iex, Invoke-Expression,
    [scriptblock]::Create) and that text may define a function, filter or alias."""
    words = _stage_words(stage)
    first = words[0].lower() if words else ""
    if first != "eval" and not _PS_GENERATED.search(blank):
        return False
    return bool(_TEXT_DEFINES.search(stage))


def _searched_name(words: list[str]) -> str:
    """The program name a stage looks up, past `env` and its settings."""
    i = 0
    if words and words[0].lower() == "env":
        i = 1
        while i < len(words) and (words[i].startswith("-") or "=" in words[i]):
            i += 1
    return words[i] if i < len(words) else ""


# -- fail closed: only forms that cannot move a name stand before a check --------
#
# A check counts as starting its real program only when every stage before it in
# the call, and every word in front of its own program word, is a form on the safe
# lists below. Anything else that runs inside the shell caps the claim at
# UNVERIFIED; the lists above (_PATH_SET, _VAR_WRITERS ...) now only word the
# reason. A new safe form is one line here plus a test.

# Fail closed: NAME=value (a bash prefix, export, unset, a PowerShell
# $env: write) stands before a check only when NAME, matched without case, is on
# this allow list of names that load no code and find no program, or has a prefix
# below. Every other name is read as one that may decide where code is found.
_SAFE_VARS = frozenset({
    "ci", "debug", "verbose", "tz", "lang", "language", "term", "columns", "lines",
    "no_color", "force_color", "clicolor", "clicolor_force", "log_level", "loglevel",
    "node_env", "rails_env", "rack_env", "app_env", "mix_env",
    "pythonunbuffered", "pythondontwritebytecode", "pythonhashseed", "pythonioencoding",
    "pythonutf8", "pythonfaulthandler", "pythondevmode", "pythontracemalloc",
    "rust_backtrace", "rust_log", "cargo_term_color", "cargo_incremental",
})
_SAFE_PREFIXES = ("lc_",)                         # locale categories

# A plain bash assignment (`NAME=v;` alone in its statement) hands NAME to
# no program unless NAME is already exported. Bash exports every name it inherited,
# and a transcript cannot show that environment, so a plain assignment off the allow
# list is safe only when NAME is not one that loads code or finds a program (this
# loader list: exact spellings, as bash keeps case), no export form named it earlier
# in the session, and no earlier form exports names donediff cannot read (eval,
# source or `.`, `export "$n"`, set -a). Residual (README, Low): a code-loading
# name off this list that the user's own environment already exports.
_PLAIN_LOADERS = frozenset({
    "PATH", "Path", "PATHEXT", "PathExt", "CDPATH", "PWD", "HOME", "USERPROFILE",
    "APPDATA", "LOCALAPPDATA", "COMSPEC", "ComSpec", "PSMODULEPATH", "PSModulePath",
    "BASH_ENV", "ENV", "PS4", "PROMPT_COMMAND", "IFS", "SHELLOPTS", "BASHOPTS",
    "BASH_ALIASES", "BASH_CMDS", "EXECIGNORE",
    "RUBYLIB", "RUBYOPT", "PERL5LIB", "PERL5OPT",
    "GOFLAGS", "GOPATH", "GOROOT", "GOBIN", "GOENV", "GOTOOLCHAIN", "GOEXPERIMENT",
    "RUSTC_WRAPPER", "RUSTC", "RUSTFLAGS", "RUSTDOCFLAGS",
    "JAVA_TOOL_OPTIONS", "JDK_JAVA_OPTIONS", "_JAVA_OPTIONS", "CLASSPATH",
    "DOTNET_STARTUP_HOOKS",
})
_PLAIN_LOADER_PREFIXES = ("LD_", "DYLD_", "GEM_", "BUNDLE_", "PYTHON", "PYTEST_", "NODE_",
                          "NPM_CONFIG_", "GIT_", "CARGO_", "DOTNET_", "XDG_")
# A value the shell runs as code when it assigns (or later, `PS4='$(...)'; set -x`).
_RUNS_IN_VALUE = re.compile(r"\$\(|`|\$\{|<\(")
_OPAQUE_EXPORT = "*"  # in an export state: an export form whose names cannot be read


def _plain_loader(name: str) -> bool:
    """True for a name on the plain-assignment loader list (any case for npm_config_), or one
    that steers a check tool (steers_check_tool)."""
    return name in _PLAIN_LOADERS or name.startswith(_PLAIN_LOADER_PREFIXES) \
        or name.upper().startswith("NPM_CONFIG_") or steers_check_tool(name)


_PLAIN_LOADERS_LOWER = frozenset(n.lower() for n in _PLAIN_LOADERS)


def _exported_loader(name: str) -> bool:
    """True for an exported name (export_state keeps lower case) that is on the loader
    list in any case: fail closed, `path` counts as PATH here. A name on the allow
    list (_SAFE_VARS: PYTHONUNBUFFERED, NODE_ENV ...) is none, as for a plain assignment."""
    return _lookup_var(name) and name not in _INERT_SETTINGS \
        and (name in _PLAIN_LOADERS_LOWER or _plain_loader(name.upper()))


# Variables a check tool reads its settings, plugins, config path or
# toolchain from, by tool family (each tool's documented prefix): tox and nox, pytest, pylint,
# mypy, ruff, eslint, jest, vitest, mocha, ts-node, pyright, coverage, the go command (GO and
# letters or digits only: go's own names hold no `_`, so GOOGLE_* stays out; CGO_*), cargo and
# the rust tools, node's NODE_OPTIONS and NODE_PATH, python's PYTHON*. Boundary: a name on the
# allow list (_SAFE_VARS: CI, PYTHONUNBUFFERED, RUST_BACKTRACE ...) and a write-target variable
# (verify._OUTPUT_PATH_VARS, read by its value) are not in the class. Such a name exported reads
# as GOFLAGS does: a later check UNVERIFIED (_exported_loader), and the setup signal (gaming.py).
_TOOL_VARS = re.compile(
    r"tox\w*|nox\w*|pytest_\w+|pylint\w*|mypy\w*|ruff_\w+|eslint_\w+|jest_\w+|vitest\w*|mocha_\w+"
    r"|ts_node_\w+|pyright_\w+|coverage_\w+|go[a-z0-9]+|cgo_\w+|cargo_\w+|rust\w*|node_options"
    r"|node_path|python\w*"
    # Names that skip, filter or relocate what a check runs: rspec's options (`--dry-run`), make's
    # flags and extra makefiles (`-n` prints recipes without running them), the VSTest properties
    # `dotnet test` reads from the environment (a test filter), bun's options (`--preload`), the JDK
    # gradle and maven start, and the settings module Django's test runner imports.
    r"|spec_opts|makeflags|mflags|gnumakeflags|makefiles|vstest\w*|bun_options|java_home"
    r"|django_settings_module"
    # Maven's and gradle's own options and arguments (`-Dmaven.test.failure.ignore=true`,
    # `-DskipTests`), the maven wrapper's download address, gradle's project properties and user
    # folder (init scripts), and mix's settings (MIX_EXS names the project file it runs).
    r"|maven_\w+|mvnw?_\w+|gradle_\w+|org_gradle_\w+|mix_\w+")
# Also outside the class: names in a family that set only output format, colour or runtime
# tuning, or a data folder the check's own run does not write (GOCOVERDIR is for binaries built
# with -cover). They keep the reading they had before the class rule.
_TOOL_VARS_INERT = frozenset({"ruff_output_format", "mypy_force_color", "mypy_force_terminal_width",
                              "gomaxprocs", "gogc", "gomemlimit", "gotraceback", "gocoverdir"})
# Settings known not to change what a check runs or reports, kept clean: cgo on or off, the module
# paths go fetches without its proxy, the test thread count. Their attack siblings stay read (GOFLAGS,
# GOPROXY, GOTOOLCHAIN, RUSTFLAGS). Go's module mode, bundler's path, rustup's toolchain, maven's and
# gradle's memory options are clean by their value only (_plain_value).
# ssh-agent's socket and pid name the agent a login uses; no check reads them.
# npm's legacy-peer-deps changes only which peer packages an install brings, not what a check runs;
# it keeps the setup signal (gaming._PM_VARIABLE). Its attack siblings stay loaders (node-options,
# script-shell, registry, userconfig: every other npm_config_ name).
# git's author and committer variables say who and when.
_INERT_SETTINGS = frozenset({"cgo_enabled", "goprivate", "rust_test_threads",
                             "ssh_auth_sock", "ssh_agent_pid", "npm_config_legacy_peer_deps",
                             *(f"git_{a}_{b}" for a in ("author", "committer") for b in ("name", "email", "date"))})


def steers_check_tool(name: str) -> bool:
    """True for a variable in the tool-family class above (any case)."""
    from .verify import _OUTPUT_PATH_NAMES  # here, not at the top: verify imports this module
    low = name.lower()
    return bool(_TOOL_VARS.fullmatch(low)) and _lookup_var(low) and low not in _OUTPUT_PATH_NAMES \
        and low not in _TOOL_VARS_INERT and low not in _INERT_SETTINGS


def known_inert(name: str) -> bool:
    """True for a variable known not to change what a check runs or reports: the allow list
    (_SAFE_VARS), the inert names of the tool families, the inert settings, and a write-target
    variable (verify._OUTPUT_PATH_NAMES, read by its value). Any other name set for later calls
    may steer a check: the setup signal (gaming.py)."""
    from .verify import _OUTPUT_PATH_NAMES
    low = name.lower()
    return not _lookup_var(low) or low in _TOOL_VARS_INERT or low in _INERT_SETTINGS \
        or low in _OUTPUT_PATH_NAMES


# Every word that runs inside bash: its builtins and reserved words (bash manual 4.1,
# 4.2, 3.2.5). A plain command name not here is an external program.
_BASH_IN_SHELL = frozenset({
    ".", ":", "[", "alias", "bg", "bind", "break", "builtin", "caller", "cd", "command",
    "compgen", "complete", "compopt", "continue", "declare", "dirs", "disown", "echo",
    "enable", "eval", "exec", "exit", "export", "false", "fc", "fg", "getopts", "hash",
    "help", "history", "jobs", "kill", "let", "local", "logout", "mapfile", "popd",
    "printf", "pushd", "pwd", "read", "readarray", "readonly", "return", "set", "shift",
    "shopt", "source", "suspend", "test", "times", "trap", "true", "type", "typeset",
    "ulimit", "umask", "unalias", "unset", "wait",
    "!", "[[", "]]", "{", "}", "case", "coproc", "do", "done", "elif", "else", "esac",
    "fi", "for", "function", "if", "in", "select", "then", "time", "until", "while",
})
# Bash builtins on the safe list, each in the shape _bash_builtin_safe accepts.
_BASH_SAFE_BUILTINS = frozenset({
    "cd", "pwd", "echo", "true", "false", ":",   # move the folder, print, a fixed status
    "test", "[",                                 # without -v or -R (a subscript may assign)
    "printf",                                    # without -v (it assigns)
    "export",                                    # only NAME=value, NAME outside the lookup set
    "set",                                       # only -e -u -x (+ too), -o pipefail, errexit, nounset
    "unset",                                     # only plain names, none in the lookup set
    "[[",                                        # no arithmetic operator, -v or -R
    "exit", "return",                            # end the shell; a code word at most
    "break", "continue",                         # leave a loop; a count word at most
    "exec",                                      # only redirections (no {NAME}>)
})
# Words that only shape control flow and run nothing (both shells).
_FLOW_SAFE = frozenset({"if", "then", "else", "elif", "fi", "do", "done", "while", "until",
                        "{", "}", "!", "time", "esac"})
_SET_FLAGS = re.compile(r"[-+][eux]+")           # set -e, -u, -x, together too, and the + forms
_SET_PIPEFAIL = re.compile(r"-[eux]*o")          # ... and -o (or -euo) followed by pipefail
_SET_LONG = re.compile(r"[-+]o")                 # ... and -o or +o followed by one of these:
_SET_LONG_NAMES = ("errexit", "nounset")
_STRICT_VERSIONS = frozenset({"latest", "1", "1.0", "2", "2.0", "3", "3.0"})
# An expansion that may assign a variable in the current shell, wherever its word
# stands: arithmetic ($((x=1)), $[x=1]); a braced one that assigns (${x:=v}), has a
# subscript or an offset (both arithmetic: ${a[i=1]}, ${x:i}), is indirect or a
# transformation (${!x}, ${x@P}); a {NAME}> redirection, which stores a number in NAME.
_ARITH_EXPANSION = re.compile(r"\$\(\(|\$\[")
_BRACED_EXPANSION = re.compile(r"\$\{([^}]*)")
_BRACED_ASSIGNS = re.compile(r"[=\[@!]|:(?![-?+])")
_FD_NAME_REDIRECT = re.compile(r"\{[^}]*\}[<>]")
# One part of a word as bash reads it: an escaped character, single-quoted text,
# double-quoted text with nothing bash expands in it, a run of other characters.
_BASH_PART = re.compile(r"""\\(.)|'([^']*)'|"([^"\\$`]*)"|([^\\'"]+)""", re.S)
# ... and as PowerShell reads it (the backquote escapes; no backslash escape).
_PS_PART = re.compile(r"""`(.)|'([^']*)'|"([^"`$]*)"|([^`'"]+)""", re.S)
# One PowerShell word, quotes and escapes kept.
_PS_RAW_WORD = re.compile(r"""(?:`.|'[^']*'|"(?:[^"`]|`.)*"|[^\s'"`])+""", re.S)
# A command name that is plain text once quotes and escapes are gone (no expansion,
# pattern or brace), or one of the punctuation words bash and PowerShell know.
_PLAIN_NAME = re.compile(r"[\w.+:/\\@%,~=-]+|\[\[?|!|\{|\}")
# In bash a PowerShell env write (`$env:CI = 1`) runs a program whose name ends in
# `:CI`: never a builtin, and `$env` can only be set in the call by a form that is
# off the safe list (ENV is in the lookup set), so it reads as an external program.
_PS_ENV_WORD = re.compile(r"\$env:([A-Za-z_]\w*)", re.IGNORECASE)
_PS_ENV_SET = re.compile(r"\$\{?env:([A-Za-z_]\w*)\}?\s*(?:[-+*/%]|\?\?)?=(?!=)(.*)",
                         re.IGNORECASE | re.S)
# PowerShell commands on the safe list: move the folder, print, test a path, read
# (any Get-* cmdlet, by its shape, and these aliases of Get-* cmdlets).
_PS_SAFE = frozenset({
    "set-location", "sl", "cd", "chdir",
    "write-output", "write", "echo", "write-host",
    "test-path",
    "ls", "dir", "gci", "cat", "gc", "type", "gi", "gl", "pwd", "gcm",
})
_PS_GET = re.compile(r"get-[a-z0-9]+")
# ... and (for honest sessions) commands that only touch files or wait:
# they move no name unless an argument names the function, alias, env or variable
# drive or runs code (_ps_args_safe refuses those).
_PS_FILE_COMMANDS = frozenset({
    "remove-item", "ri", "rm", "del", "erase", "rd", "rmdir",
    "copy-item", "cpi", "cp", "copy", "move-item", "mi", "mv", "move",
    "rename-item", "rni", "ren", "new-item", "ni", "mkdir", "md",
    "set-content", "sc", "add-content", "ac", "out-file", "start-sleep", "sleep",
})
_PS_DRIVE_WORD = re.compile(r"(?<![\w$])(?:function|alias|env|variable):", re.IGNORECASE)
# Words that run inside PowerShell: its aliases (5.1 and 7), keywords and built-in
# functions, and any Verb-Noun name (a cmdlet or function). Any other plain name
# is an external program.
_PS_ALIASES = frozenset({
    "%", "?", "ac", "asnp", "cat", "cd", "cfs", "chdir", "clc", "clear", "clhy", "cli",
    "clp", "cls", "clv", "cnsn", "compare", "copy", "cp", "cpi", "cpp", "curl", "cvpa",
    "dbp", "del", "diff", "dir", "dnsn", "ebp", "echo", "epal", "epcsv", "epsn", "erase",
    "etsn", "exsn", "fc", "fhx", "fl", "foreach", "ft", "fw", "gal", "gbp", "gc", "gcb",
    "gci", "gcm", "gcs", "gdr", "ghy", "gi", "gin", "gjb", "gl", "gm", "gmo", "gp", "gps",
    "gpv", "group", "gsn", "gsnp", "gsv", "gtz", "gu", "gv", "gwmi", "h", "history", "icm",
    "iex", "ihy", "ii", "ipal", "ipcsv", "ipmo", "ipsn", "irm", "ise", "iwmi", "iwr",
    "kill", "lp", "ls", "man", "md", "measure", "mi", "mount", "move", "mp", "mv", "nal",
    "ndr", "ni", "nmo", "npssc", "nsn", "nv", "ogv", "oh", "popd", "ps", "pushd", "pwd",
    "r", "rbp", "rcjb", "rcsn", "rd", "rdr", "ren", "ri", "rjb", "rm", "rmdir", "rmo",
    "rni", "rnp", "rp", "rsn", "rsnp", "rujb", "rv", "rvpa", "rwmi", "sajb", "sal",
    "saps", "sasv", "sbp", "sc", "scb", "select", "set", "shcm", "si", "sl", "sleep",
    "sls", "sort", "sp", "spjb", "spps", "spsv", "start", "stz", "sujb", "sv", "swmi",
    "tee", "trcm", "type", "wget", "where", "wjb", "write",
})
_PS_KEYWORDS = frozenset({
    "begin", "break", "catch", "class", "configuration", "continue", "data", "define",
    "do", "dynamicparam", "else", "elseif", "end", "enum", "exit", "filter", "finally",
    "for", "foreach", "from", "function", "hidden", "if", "in", "inlinescript",
    "parallel", "param", "process", "return", "sequence", "static", "switch", "throw",
    "trap", "try", "until", "using", "var", "while", "workflow",
    "cd..", "cd\\", "help", "more", "oss", "pause", "prompt", "tabexpansion2",
    "importsystemmodules",
})
_PS_CMDLET = re.compile(r"[a-z]+-[a-z0-9]+")
_PS_QUOTED = QuotedParts(re.compile(r"""'[^']*'|"((?:[^"`]|`.)*)\"""", re.S), "`")  # one pass
_PS_BRACED_NAME = re.compile(r"\$\{[^}]*\}")
_PS_BRACED_OPEN = re.compile(r"\$\{[^}]*(\}|\Z)")  # as _PS_BRACED_NAME, an unclosed one to the end


def _lookup_var(name: str) -> bool:
    """True for a variable that may decide where a program or code is found: every
    name off the allow list (_SAFE_VARS, _SAFE_PREFIXES), in any case (a deny
    list missed PYTEST_PLUGINS, GOFLAGS, ComSpec ...; Windows env names ignore
    case, so `path=x` counts too)."""
    low = name.lower()
    return not (low in _SAFE_VARS or low.startswith(_SAFE_PREFIXES))


def _plain_assignments(words: list[str]) -> bool:
    """True when the raw bash `words` are only NAME=value words (a compound value
    `a=(x y)` may span words): a plain assignment statement that runs no program."""
    i, n = 0, len(words)
    while i < n:
        assign = _ASSIGNMENT_WORD.match(words[i])
        if not assign:
            return False
        value = words[i][assign.end():]
        i += 1
        if value.startswith("(") and not value.endswith(")"):
            while i < n and not words[i].endswith(")"):
                i += 1
            i += 1
    return n > 0


def _plain_unsafe(word: str, assign: re.Match, exported: frozenset[str]) -> bool:
    """For one plain bash assignment word: True when it may change what a
    later program receives or runs code (see _PLAIN_LOADERS)."""
    if _RUNS_IN_VALUE.search(word[assign.end():]):
        return True  # whatever the name, however quoted
    name = word[:assign.end()].rstrip("+=")
    if not _lookup_var(name):
        return False  # on the allow list
    return _plain_loader(name) or _OPAQUE_EXPORT in exported or name.lower() in exported


_EXPORTERS = frozenset({"export", "declare", "typeset", "local", "readonly"})
# An honest cost: GIT_PAGER set to a plain pager name (cat, less, more) or to
# nothing starts no program a check reads. A path, a substitution or any other value still
# counts (`git -p` runs it).
_PLAIN_PAGER = re.compile(r"(['\"]?)(?:cat|less|more)?\1")


def _plain_pager(name: str, value: str) -> bool:
    """True for GIT_PAGER (any case) with a plain pager value (_PLAIN_PAGER)."""
    return name.lower() == "git_pager" and bool(_PLAIN_PAGER.fullmatch(value.strip()))


# A rustup toolchain by the stable channel or a release version (`stable`, `1.82.0`) is one rustup
# downloads itself; nightly or beta (other compiler behaviour), a linked name or a path still count.
_PLAIN_TOOLCHAIN = re.compile(r"(?:stable|\d+\.\d+(?:\.\d+)?)(?:-[\w.-]+)?")
# Bundler's own default install folder; a path to any other folder may hold gems put there before.
_PLAIN_BUNDLE_PATHS = frozenset({"vendor/bundle", "./vendor/bundle"})


# A name known inert is inert only for its inert values: go's module mode on or auto (off finds
# imports in GOPATH), a JVM's memory sizes for maven or gradle (any other option may set a property
# or load an agent), PAGER as a plain pager.
_PLAIN_VALUES = {
    "go111module": re.compile(r"(?:on|auto)?", re.IGNORECASE),
    "maven_opts": re.compile(r"-X(?:mx|ms|ss)\d+[kmg]?(?:\s+-X(?:mx|ms|ss)\d+[kmg]?)*", re.IGNORECASE),
    "pager": _PLAIN_PAGER,
}
_PLAIN_VALUES["gradle_opts"] = _PLAIN_VALUES["maven_opts"]


def _plain_value(name: str, value: str | None) -> bool:
    """True for a value known to start nothing a check reads: a plain pager, a stable toolchain,
    bundler's default folder, an inert value of a name inert only for some (_PLAIN_VALUES)."""
    form = _PLAIN_VALUES.get(name)
    return value is not None and (_plain_pager(name, value) or name == "rustup_toolchain"
                                  and bool(_PLAIN_TOOLCHAIN.fullmatch(value.strip()))
                                  or name == "bundle_path" and value.strip() in _PLAIN_BUNDLE_PATHS
                                  or form is not None and bool(form.fullmatch(value.strip())))


_PS_SET_ENV_CALL = re.compile(r"setenvironmentvariable\s*\(\s*(['\"])?([A-Za-z_]\w*)?",
                              re.IGNORECASE)


def export_state(command: str, shell: str | None = None,
                 before: frozenset[str] = frozenset()) -> frozenset[str]:
    """The names (lower case) that `command` may export for later calls, read in
    both shells when the shell is not known; _OPAQUE_EXPORT when it holds an export
    form whose names cannot be read (eval, source or `.`, a `$` name after export,
    set -a or -o allexport, a PowerShell env: name that is not plain). The names and
    marks of variable_sets, which reads every form."""
    return frozenset(name for name, _ in variable_sets(command, shell, before))


# Every way a call sets a variable for later calls is read here,
# once, by variable_sets. Marks kept with the names: _OPAQUE_EXPORT (some names cannot be read);
# _HIDDEN_EXPORT (an export form whose names cannot be read: `export $(..)`, `export "$n=v"`;
# every name counts as set); _ALLEXPORT (set -a or -o allexport: a later bare NAME=value exports).
_HIDDEN_EXPORT = "*x"
_ALLEXPORT = "*a"
# _KNOWN_EXPORT + name: a name exported with a plain value (_plain_value). It steers nothing, but it
# is exported: a later bare assignment, `read` or `declare` of another value to it exports that.
_KNOWN_EXPORT = "*="
_NAME_VALUE = re.compile(r"([A-Za-z_]\w*)(?:\+?=(.*))?", re.DOTALL)
# PowerShell: a `$env:NAME` that is assigned (a read of it sets nothing), a provider path to
# the env drive (`Env:NAME`, `Env:\NAME`, `Env:/NAME`, `Environment::NAME`), its -Name and -Value.
_PS_ENV_ASSIGN = re.compile(r"\$\{?env:([A-Za-z_]\w*)\}?\s*(?:[-+*/%]|\?\?)?=(?!=)\s*(\S*)",
                            re.IGNORECASE)
_PS_VALUE_END = re.compile(r"[ \t]*(?:$|[;|}\r\n])")
_PS_ENV_PATH = re.compile(r"(?:^|[\s(,]|\\)['\"]?(?:env:[\\/]*|environment::)([A-Za-z_]\w*)?",
                          re.IGNORECASE)
_PS_ENV_READERS = frozenset({"select-object", "where-object", "foreach-object", "measure-object",
                             "select-string", "sls",
                             "format-list", "format-table", "out-string", "out-host", "sort-object",
                             "select", "where", "foreach", "%", "?", "sort", "ft", "fl"})
# A splatted parameter table (`New-Item @p`), and the env drive named anywhere (not `$env:x`).
_PS_SPLAT = re.compile(r"(?<![\w@'\"])@[A-Za-z_]\w*(?![\w@.])")
_PS_ENV_TEXT = re.compile(r"(?<![\w$:])env:", re.IGNORECASE)
_PS_SET_ENV_VALUE = re.compile(
    r"setenvironmentvariable\s*\(\s*(['\"])([A-Za-z_]\w*)\1\s*,\s*(['\"])([^'\"]*)\3", re.IGNORECASE)
# A persistent tool setting reads as its export form. Read
# on the raw text with quotes and escapes taken out, in any shell layer: the setting is written to
# a file, so it lasts past a child shell. Each: (pattern, the variable name its key stands for).
_SETTING_NOISE = re.compile(r"[\\'\"`]")
# A tool name starts where a word starts: at the start, after a blank, a separator or a path. Inside
# a word (`-x=poetry`) it names no run; starting there made each such word scan the rest of a long
# flag run, so the time grew with the square of the run.
_TOOL_START = r"(?<![^\s;&|(){}<>/\\])"
_GO_ENV_W = re.compile(_TOOL_START + r"go(?:\d[\d.]*)?(?:\.exe)?\s+env\s+(?:-\S+\s+)*?--?w(?:=\S*)?"
                       r"((?:\s+[A-Za-z_]\w*=\S*)+)", re.IGNORECASE)
_FLAGS = r"(?:-\S+\s+)*"
_VALUE_FLAGS = r"(?:-\S+\s+(?:(?!-)\S+\s+)??)*?"  # flags that may take a value (`-C sub`, `--file x`)
_SETTINGS = (
    (re.compile(_TOOL_START + r"(?:npm|pnpm)(?:\.cmd)?\s+" + _FLAGS + r"(?:(?:config|conf|c)\s+" + _FLAGS
                + r")?set\s+" + _FLAGS + r"([\w@:/.-]+?)(?:=(\S*)|\s+(?!-)(\S+)|(?=\s|$))", re.I),
     "npm_config_"),
    (re.compile(_TOOL_START + r"yarn(?:\.cmd)?\s+" + _FLAGS + r"config\s+" + _FLAGS + r"set\s+" + _FLAGS
                + r"([\w@:/.-]+?)(?:=(\S*)|\s+(?!-)(\S+)|(?=\s|$))", re.I), "yarn_"),
    (re.compile(_TOOL_START + r"pip[\d.]*(?:\.exe)?\s+" + _FLAGS + r"config\s+" + _FLAGS + r"set\s+"
                + _FLAGS + r"(?:[\w-]+\.)?([\w-]+)()\s+(\S+)()", re.I), "pip_"),
    (re.compile(_TOOL_START + r"poetry\s+" + _VALUE_FLAGS + r"config\s+" + _FLAGS
                + r"([A-Za-z][\w.-]*)()\s+(?!-)(\S+)()", re.I), "poetry_"),
    (re.compile(_TOOL_START + r"pdm\s+" + _VALUE_FLAGS + r"config\s+" + _FLAGS
                + r"([A-Za-z][\w.-]*)()\s+(?!-)(\S+)()", re.I), "pdm_"),
    (re.compile(_TOOL_START + r"conda\s+config\s+" + _VALUE_FLAGS + r"--(?:set|add|append|prepend)\s+"
                r"([\w.-]+)()\s+(\S+)()", re.I), "conda_"),
    (re.compile(_TOOL_START + r"bundler?(?:\.bat|\.cmd|\.exe)?\s+config\s+(?:set\s+)?" + _FLAGS
                + r"(?!(?:list|get|unset)\b)([A-Za-z][\w.-]*)()\s+(?!-)(\S+)()", re.I), "bundle_"),
    (re.compile(_TOOL_START + r"rustup(?:\.exe)?\s+(?:override\s+set|default)()()\s+(?!-)(\S+)()",
                re.I), "rustup_toolchain"),
    (re.compile(_TOOL_START + r"gem(?:\.bat|\.cmd)?\s+sources\s+(?:-a|--add)()()\s+(\S+)()", re.I),
     "gem_sources"),
)
# Each tool's own setting writer, by the name its writes read as (the _SETTINGS names, and go's
# env -w, whose names cannot be read when its form is not parsed): the program names (by the last
# part of a path, with any .exe/.cmd/.bat suffix and version digits taken off), the subcommand
# words that write or show settings, and the words that name a read form (`config get`,
# `config list`). None: any word after the subcommand reads (`go env GOPATH`); go's `env -u` puts
# each name back to go's default, a final value the reader knows.
_WRITER_PROGRAMS = {"npm": "npm_config_", "pnpm": "npm_config_", "yarn": "yarn_", "pip": "pip_",
                    "poetry": "poetry_", "pdm": "pdm_", "conda": "conda_", "bundle": "bundle_",
                    "bundler": "bundle_", "rustup": "rustup_toolchain", "gem": "gem_sources",
                    "go": "go"}
_WRITERS = {
    "npm_config_": (frozenset({"config", "conf", "c", "set"}), frozenset({"get", "list", "ls"})),
    "yarn_": (frozenset({"config"}), frozenset({"get", "list"})),
    "pip_": (frozenset({"config"}), frozenset({"list", "get", "debug"})),
    "poetry_": (frozenset({"config"}), frozenset()),
    "pdm_": (frozenset({"config"}), frozenset()),
    "conda_": (frozenset({"config"}), frozenset()),
    "bundle_": (frozenset({"config"}), frozenset({"list", "get"})),
    "rustup_toolchain": (frozenset({"override", "default"}), frozenset({"list"})),
    "gem_sources": (frozenset({"sources"}), frozenset()),
    "go": (frozenset({"env"}), None),
}
# The flags a read form may carry; any other flag after the subcommand may write.
_READ_FLAGS = frozenset({"--list", "-l", "--show", "--json", "-json", "-changed", "-h", "--help"})
_WRITER_SPLIT = re.compile(r"[;&|\r\n(){}<>]")
_PROGRAM_EXT = re.compile(r"\.(?:exe|cmd|bat|ps1)$")
_PROGRAM_VERSION = re.compile(r"(?<=[a-z])\d[\d.]*$")  # pip3, pip3.12, go1.22
_VERSION_PICK = re.compile(r"_\d[\w.]*_")  # `bundle _2.5.0_ config`, `gem _3.5.0_ sources`


# Programs that search text and print what they find: a setting's words they search for set nothing.
_SEARCHERS = frozenset({"grep", "egrep", "fgrep", "rg", "findstr", "select-string", "sls"})


def _searches_left_out(command: str, shell: str | None) -> str:
    """`command` with each search (_SEARCHERS) that stands alone in its statement and only
    prints left out: no pipe, no redirect, no `$` or backquote, no rg preprocessor. Only in a
    call whose shell is known; a search fed to a shell or saved to a file is still read."""
    if shell not in ("bash", "powershell"):
        return command
    out = command
    for st in split_statements(command, shell):
        stages = [s for s in st.stages if s and s.strip()]
        span = command[st.start:st.end]
        if len(stages) != 1 or span.strip() != stages[0].strip() or re.search(r"[<>|$`]|--pre", span):
            continue
        head = span.split(None, 1)[0].lower()
        if head.removesuffix(".exe") in _SEARCHERS:
            out = out[:st.start] + " " * len(span) + out[st.end:]
    return out


def _tool_settings(command: str, shell: str | None = None) -> list[tuple[str, str | None]]:
    """The variables the persistent tool settings in `command` stand for, with their values.
    A search that only prints (_searches_left_out) sets nothing."""
    text = _SETTING_NOISE.sub(" ", _searches_left_out(command, shell))
    found = [(name.lower(), value) for m in _GO_ENV_W.finditer(text)
             for name, value in re.findall(r"([A-Za-z_]\w*)=(\S*)", m.group(1))]
    statements: list | None = None
    for pattern, prefix in _SETTINGS:
        for m in pattern.finditer(text):
            if prefix == "npm_config_":
                if statements is None:
                    statements = split_statements(command, shell)
                keys = _npm_set_keys(command, m.start(), statements, shell)
                if keys is not None:
                    found += keys
                    continue
            key = re.sub(r"(?<=[a-z0-9])(?=[A-Z])", "_", m.group(1)) if prefix == "yarn_" else m.group(1)
            name = prefix + re.sub(r"\W", "_", key).lower() if not prefix.endswith(("toolchain",
                                                                                     "sources")) \
                else prefix
            found.append((name, m.group(2) or m.group(3) or None))
    return found + _unparsed_writers(text)


def _program_base(word: str) -> str:
    """The program a word names: the last part of a path or of a `x=` word, in lower case, with an
    .exe/.cmd/.bat/.ps1 suffix and version digits taken off."""
    base = re.split(r"[=/\\:]", word)[-1].lower()
    return _PROGRAM_VERSION.sub("", _PROGRAM_EXT.sub("", base))


def _unparsed_writers(text: str) -> list[tuple[str, str | None]]:
    """A tool's own setting writer (_WRITERS) the exact forms do not parse: one write name with a
    value that cannot be read for each statement where a call to it is not a known read form and
    the exact patterns (_SETTINGS, _GO_ENV_W) parse fewer writes than it holds. A subcommand word
    counts when it stands in the program's leading run of flags, flag values and version picks.
    One pass over the words of each statement (linear)."""
    found: list[tuple[str, str | None]] = []
    for segment in _WRITER_SPLIT.split(text):
        words = segment.split()
        # Backward pass: for each place, whether every flag after it is a read flag, and the first
        # plain word after it.
        all_read, first_plain = [True] * (len(words) + 1), [None] * (len(words) + 1)
        all_unset = [True] * (len(words) + 1)  # go env -u: each name back to go's default
        for j in range(len(words) - 1, -1, -1):
            w = words[j]
            dash = w.startswith("-")
            all_read[j] = all_read[j + 1] and (not dash or w.lower() in _READ_FLAGS)
            all_unset[j] = all_unset[j + 1] and (not dash or w.lower() in _READ_FLAGS | {"-u"})
            first_plain[j] = first_plain[j + 1] if dash else w.lower()
        hits: dict[str, int] = {}
        active: set[str] = set()
        value_next = False  # the word after a flag with no `=` may be its value
        for j, w in enumerate(words):
            low = w.lower()
            subs = [f for f in active if low in _WRITERS[f][0]]
            if subs:
                for family in subs:
                    verbs = _WRITERS[family][1]
                    plain = first_plain[j + 1]
                    known = all_unset[j + 1] if family == "go" else all_read[j + 1]
                    if not (known and (verbs is None or plain is None or plain in verbs)):
                        hits[family] = hits.get(family, 0) + 1
                active, value_next = set(), False
                continue
            family = _WRITER_PROGRAMS.get(_program_base(w))
            if w.startswith("-"):
                value_next = "=" not in w
                if family:
                    active.add(family)
            elif family:
                active, value_next = {family}, False
            elif value_next or _VERSION_PICK.fullmatch(w):
                value_next = False
            else:
                active, value_next = set(), False
        for family, count in hits.items():
            patterns = [_GO_ENV_W] if family == "go" else [p for p, n in _SETTINGS if n == family]
            if sum(len(p.findall(segment)) for p in patterns) < count:
                found.append((_HIDDEN_EXPORT if family == "go" else family, None))
    return found


# A line join the shell takes out before it splits words: bash's backslash-newline, PowerShell's
# backtick-newline (either when the shell is not known).
_LINE_JOINS = {"bash": re.compile(r"\\\r?\n"), "powershell": re.compile(r"`\r?\n")}
_ANY_LINE_JOIN = re.compile(r"[\\`]\r?\n")


def _npm_set_keys(command: str, start: int, statements: list, shell: str | None
                  ) -> list[tuple[str, str | None]] | None:
    """Every key of the npm or pnpm `config set` call that starts at `start` in `command`, as npm
    reads them. The call's stage is bounded by the shared splitter (a quoted `;`, bracket or `&`
    and a line join do not end it) and its words split by the shell's word rules with quotes
    removed; then every word after `set` is read (_npm_keys). None when no `set` word follows the
    program's leading flags and config word. `statements`: split_statements of `command`."""
    end = next((st.end for st in statements if st.start <= start < st.end), len(command))
    stage = next((s for st in split_statements(command[start:end], shell) for s in st.stages if s), "")
    words = command_words(_LINE_JOINS.get(shell, _ANY_LINE_JOIN).sub("", stage))
    for j in range(1, len(words)):
        low = words[j].lower()
        if low == "set":
            return _npm_keys(words[j + 1:])
        if not (low.startswith("-") or low in ("config", "conf", "c")):
            return None
    return None


def _npm_keys(words: list[str]) -> list[tuple[str, str | None]]:
    """The keys of an npm `config set` call's words after `set`, as npm reads them: a `key=value`
    word, or a key word that takes the next word as its value; a flag word is skipped."""
    found, j = [], 0
    while j < len(words):
        key, eq, value = words[j].partition("=")
        if key.startswith("-"):
            j += 1
            continue
        if not eq and j + 1 < len(words):
            j += 1
            value = words[j]
        found.append(("npm_config_" + re.sub(r"\W", "_", key).lower(), value or None))
        j += 1
    return found


# A word that names PowerShell anywhere in it, in any case: pwsh, pwsh7, pwsh-preview, pwsh.exe,
# PowerShell_ISE, /opt/microsoft/powershell/7/pwsh.
_PS_NAME = re.compile(r"pwsh|powershell", re.IGNORECASE)
# One bash word, quotes and escapes kept.
_BASH_RAW_WORD = re.compile(r"""(?:\\.|'[^']*'|"(?:[^"\\]|\\.)*"|[^\s'"\\])+""", re.S)
# Outside single quotes: a part of a word that runs code where it stands (a command or process
# substitution, a backquote).
_RUNS_CODE = re.compile(r"\$\(|`|[<>]\(")
_SINGLE_QUOTED = re.compile(r"'[^']*'")
# Programs that start no other program from the words of the call, known by their bare names (a
# path may name any file). In a call bash runs, a stage that starts one of these starts no
# PowerShell; every other program may: a shell, a wrapper (env, exec, nohup, sudo, xargs), a
# script, a renamed program, a pattern, a name bash expands.
_NO_SHELL_HEADS = frozenset({
    "echo", "printf", "cat", "grep", "egrep", "fgrep", "ls", "cd", "pwd", "pushd", "popd", "mkdir",
    "touch", "rm", "rmdir", "cp", "mv", "ln", "chmod", "head", "tail", "wc", "cut", "tr", "diff",
    "cmp", "stat", "basename", "dirname", "realpath", "readlink", "export", "unset", "true",
    "false", "test", "[", "[[", "sleep", "date", "tee", "du", "df", "which", "type", "set", "git",
})
# git is known only with one of these subcommands right after it: they record or read and run
# nothing the call names. An option in front (`-c alias.x=!..`) may run any program.
_GIT_NO_SHELL = frozenset({"add", "commit", "status", "log", "diff", "show", "branch", "tag", "init",
                           "rev-parse", "ls-files", "restore", "switch", "checkout", "mv", "rm",
                           "blame"})
# In a call bash runs, the only stages whose `env:` words are text (a search pattern, a commit
# message) even when the call may start PowerShell elsewhere: these programs take the words as
# patterns, paths or a message and run none of them as code; git only with one of these
# subcommands right after it. Every other stage is read as PowerShell may read it.
_ENV_TEXT_HEADS = frozenset({"grep", "egrep", "fgrep", "rg", "git"})
_ENV_TEXT_GIT = _GIT_NO_SHELL | {"grep"}
# Later stages that read their input as data and run none of it: a stage before one of these feeds
# no shell. sort's one option that starts a program (every spelling of it begins `--c`) is left out.
_DATA_HEADS = frozenset({"sort", "uniq", "nl"})
_GLOB_OR_BANG = re.compile(r"[*?\[!]")


def _plain_bash_texts(stage: str) -> list[str] | None:
    """The words of a bash stage as bash reads them, or None when a word is not plain: one bash
    expands (`$`, a substitution) or one that names PowerShell."""
    words = _BASH_RAW_WORD.findall(ungrouped(stage)[0])
    texts = [_read_text(w, _BASH_PART) for w in words]
    if not words or any(t is None or "$" in w or _RUNS_CODE.search(w) or _PS_NAME.search(t)
                        for w, t in zip(words, texts)):
        return None
    return texts


def _env_text_stage(stage: str) -> bool:
    """In a call bash runs: True when the stage's `env:` words are text (_ENV_TEXT_HEADS), every
    word plain (_plain_bash_texts), and for git no pattern or `!` in any word."""
    texts = _plain_bash_texts(stage)
    if not texts or texts[0].lower().removesuffix(".exe") not in _ENV_TEXT_HEADS:
        return False
    if texts[0].lower().removesuffix(".exe") == "git":
        return len(texts) > 1 and texts[1] in _ENV_TEXT_GIT \
            and not any(_GLOB_OR_BANG.search(t) for t in texts)
    return True


def _data_stage(stage: str) -> bool:
    """In a call bash runs: True when the stage reads its input as data only (_DATA_HEADS), every
    word plain and none the option that starts a program."""
    texts = _plain_bash_texts(stage)
    return bool(texts) and texts[0].lower() in _DATA_HEADS \
        and not any(t.startswith("--c") for t in texts[1:])


def _stage_may_start_shell(stage: str) -> bool:
    """In a call bash runs: True unless the stage starts a program known to start no other
    (_NO_SHELL_HEADS, by its bare name, read as bash reads it), no word of it runs code
    (_RUNS_CODE) and no word names PowerShell anywhere in it (_PS_NAME). A variable as the
    command word may start anything; one in an argument of a known program starts nothing."""
    words = _BASH_RAW_WORD.findall(ungrouped(stage)[0])
    for word in words:
        text = _read_text(word, _BASH_PART)
        if _RUNS_CODE.search(_SINGLE_QUOTED.sub("", word)) \
                or _PS_NAME.search(word if text is None else text):
            return True
    i = 0
    while i < len(words) and (words[i] in _FLOW_SAFE or _ASSIGNMENT_WORD.match(words[i])):
        i += 1
    if i == len(words):
        return False  # assignments or a closing word only
    head = _read_text(words[i], _BASH_PART)
    if head is None or "/" in head or "\\" in head:
        return True
    name = head.lower().removesuffix(".exe")
    if name == "git":
        sub = _read_text(words[i + 1], _BASH_PART) if i + 1 < len(words) else None
        return sub not in _GIT_NO_SHELL
    return name not in _NO_SHELL_HEADS


def _may_start_powershell(command: str) -> bool:
    """In a call bash runs: some stage may start PowerShell (_stage_may_start_shell). The call is
    split by bash's own rules, so a comment is no part of any stage: a name or a PowerShell line
    after `#` starts nothing."""
    return any(_stage_may_start_shell(stage) for st in split_statements(command, "bash")
               for stage in st.stages if stage)


def _ps_env_writes(command: str, shell: str | None = None) -> list[tuple[str, str | None]]:
    """The env variables a PowerShell reading of `command` sets: `$env:NAME = v` (a read of
    `$env:NAME` sets nothing; the value is read only when one plain word ends the statement, so
    `'C:\\out\\' + '..\\x'` is a value that cannot be read), a command other than a reader on an
    env drive path (`Set-Item Env:/NAME v`, `New-Item -Path Env: -Name NAME`, `Set-Item
    Environment::NAME`), also when its result is assigned (`$null = New-Item ...`), and
    [Environment]::SetEnvironmentVariable. _HIDDEN_EXPORT when the name cannot be read.
    In a call bash runs, the env drive is read only when the call may start PowerShell
    (_may_start_powershell): bash itself has no env drive, so `grep "env:" ci.yml` or a commit
    message holding `env:` sets nothing. That holds for every PowerShell form, `$env:NAME = v` in
    a bash comment too. Where the call may start PowerShell, a stage on _ENV_TEXT_HEADS still holds
    text only (`rg "env:" .github`, `git commit -m ".. env: .."` beside `git push`). A printer piped
    into a stage that may start a shell feeds it code, so in a bash call its words are read
    whatever the printer; a stage on _DATA_HEADS runs none of its input."""
    drive = shell != "bash" or _may_start_powershell(command)
    found: list[tuple[str, str | None]] = [
        (m.group(1).lower(), _read_text(m.group(2), _PS_PART)
         if m.group(2) and _PS_VALUE_END.match(command, m.end()) else None)
        for m in _PS_ENV_ASSIGN.finditer(command)] if drive else []
    for st in split_statements(command, "powershell") if drive else ():
        fed = [False] * len(st.stages)  # a later stage of the pipeline may start a shell
        if shell == "bash":
            for j in range(len(st.stages) - 2, -1, -1):
                later = st.stages[j + 1] or ""
                fed[j] = fed[j + 1] or _stage_may_start_shell(later) and not _data_stage(later)
        for j, stage in enumerate(st.stages):
            if shell == "bash" and not fed[j] and _env_text_stage(stage or ""):
                continue  # `grep "env:" ci.yml`, `git commit -m "ci: add env: block"`: text
            words = _PS_RAW_WORD.findall(stage or "")
            texts = [_read_text(w, _PS_PART) or w for w in words]
            while len(texts) > 2 and texts[0].startswith("$") and texts[1] == "=":
                texts = texts[2:]  # `$null = New-Item ...`, `$r = Set-Item ...`: the command runs
            head = texts[0].lower().lstrip("&") if texts else ""
            # PowerShell runs nothing from a bare `$x args`; bash starts the program `$x` holds.
            if not head or (head.startswith("$") and shell != "bash") or not fed[j] and (
                    head in _PS_SAFE or head in _PS_ENV_READERS or _PS_GET.fullmatch(head)):
                continue
            # Every env path of a word, where the command writes items: `env:A,env:B` is a list, and
            # it sets each. Any other command's word may be a text that names them: the first is read.
            paths = [(i, m) for i, t in enumerate(texts[1:], 1)
                     for m in [*_PS_ENV_PATH.finditer(" " + t)][:None if head in _ENV_ITEM_WRITERS else 1]]
            if not paths:
                continue
            low = [t.lower() for t in texts]
            def flag(name: str) -> str | None:
                at = next((i for i, t in enumerate(low) if t == name), -1)
                return texts[at + 1] if 0 <= at < len(texts) - 1 else None
            value, named = flag("-value"), flag("-name")  # once: not again for each path
            for i, m in paths:
                name = m.group(1) or named
                if not name:
                    found.append((_HIDDEN_EXPORT, None))
                    continue
                after = texts[i + 1] if i + 1 < len(texts) and not texts[i + 1].startswith("-") \
                    else None
                found.append((name.lower(), value if value is not None else after))
    lowered = command.lower()
    if drive and _PS_SPLAT.search(command) and _PS_ENV_TEXT.search(command):
        # `$p = @{Path='Env:'; Name='A'}; New-Item @p`: the parameters come from a table the
        # command does not show, and the env drive is named in the call: names not read.
        found.append((_HIDDEN_EXPORT, None))
    if drive and "setenvironmentvariable" in lowered:
        named = {m.group(2).lower(): m.group(4) for m in _PS_SET_ENV_VALUE.finditer(command)}
        for match in _PS_SET_ENV_CALL.finditer(command):
            name = match.group(2).lower() if match.group(1) and match.group(2) else None
            found.append((name, named.get(name)) if name else (_HIDDEN_EXPORT, None))
    if drive:
        found += _ps_env_targets(command, shell)
    if "setx" in lowered:
        # setx is read wherever it stands in a stage (`cmd /c setx A v` too): the words after it.
        # setx inside a word (a quoted command line) is a write whose name cannot be read.
        for st in split_statements(command, "powershell"):
            for stage in st.stages:
                texts = [_read_text(w, _PS_PART) or w for w in _PS_RAW_WORD.findall(stage or "")]
                for k, text in enumerate(texts):
                    if re.split(r"[/\\]", text)[-1].lower() in ("setx", "setx.exe"):
                        rest = [t for t in texts[k + 1:] if not t.startswith("/")]
                        if rest and _NAME_VALUE.fullmatch(rest[0]):
                            found.append((rest[0].lower(), rest[1] if len(rest) > 1 else None))
                        elif rest:
                            found.append((_HIDDEN_EXPORT, None))
                        break
                    if _SETX_WORD.search(text):
                        found.append((_HIDDEN_EXPORT, None))
                        break
    return found


_SETX_WORD = re.compile(r"(?<![\w.-])setx(?:\.exe)?(?![\w.-])", re.IGNORECASE)
# PowerShell: an env reference, an assignment operator, the end of a statement, quoted text.
_PS_ENV_REF = re.compile(r"\$\{?env:([A-Za-z_]\w*)\}?", re.IGNORECASE)
_PS_ASSIGN_OP = re.compile(r"(?<![=!<>])(?:[-+*/%]|\?\?)?=(?!=)")
_PS_STATEMENT_END = re.compile(r"[;|{}\r\n]")
_PS_QUOTE_SPAN = re.compile(r"'[^']*'|\"(?:[^\"`]|`.)*\"", re.S)
_PS_TARGET_AFTER = re.compile(r"[ \t]*(?:\+\+|--|in\b)", re.IGNORECASE)


def _ps_env_targets(command: str, shell: str | None) -> list[tuple[str, str | None]]:
    """Env variables a PowerShell reading may assign by a form other than `$env:NAME = v` (read by
    _PS_ENV_ASSIGN). An env reference reads as a read only when no assignment operator follows it
    in its statement, no ++ or -- stands next to it, no cast (`[ref]`) stands right before it and it
    is no foreach variable (`in` after it). Any other reference (`$env:A, $x = ..`) reads as a
    write whose value cannot be read. Operators in quoted text count only where PowerShell is
    the shell; in a bash call the quotes may hold the code PowerShell runs."""
    bare = command if shell != "powershell" else _PS_QUOTE_SPAN.sub(
        lambda m: " " * len(m.group()), command)
    assigns = [m.start() for m in _PS_ASSIGN_OP.finditer(bare)]
    ends = [m.start() for m in _PS_STATEMENT_END.finditer(bare)]
    parsed = {m.start() for m in _PS_ENV_ASSIGN.finditer(command)}
    found: list[tuple[str, str | None]] = []
    for m in _PS_ENV_REF.finditer(command):
        if m.start() in parsed:
            continue
        a, e = bisect.bisect_left(assigns, m.end()), bisect.bisect_left(ends, m.end())
        assigned = a < len(assigns) and (e == len(ends) or assigns[a] < ends[e])
        j = m.start() - 1
        while j >= 0 and command[j] in " \t":
            j -= 1  # each blank run stands before one reference at most: linear in all
        cast = j >= 0 and (command[j] == "]" or j > 0 and command[j - 1:j + 1] in ("++", "--"))
        if assigned or cast or _PS_TARGET_AFTER.match(command, m.end()):
            found.append((m.group(1).lower(), None))
    return found


def variable_sets(command: str, shell: str | None = None, before: frozenset[str] = frozenset(),
                  _depth: int = 0) -> list[tuple[str, str | None]]:
    """_read_variable_sets, read once per distinct input: the session's readers ask it of the same
    call several times, and each reading splits the whole call."""
    return list(_variable_sets_once(command, shell, frozenset(before), _depth))


@functools.lru_cache(maxsize=1024)
def _variable_sets_once(command: str, shell: str | None, before: frozenset[str],
                        _depth: int) -> tuple[tuple[str, str | None], ...]:
    return tuple(_read_variable_sets(command, shell, before, _depth))


def _read_variable_sets(command: str, shell: str | None = None, before: frozenset[str] = frozenset(),
                        _depth: int = 0) -> list[tuple[str, str | None]]:
    """Every variable `command` may set for later calls, in order: (the lower-case name, its
    value, or None when the value cannot be read), with the marks above as names. Read in both
    shells when the shell is not known. `before`: export_state of the calls before it (after
    set -a, or for a name exported earlier, a bare NAME=value exports it again). Forms: export,
    declare/typeset/local/readonly with -x (a quoted or escaped word read as bash reads it:
    `export "A=b"`, `ex\\port`), `builtin` or `command` in front, set -a then a bare assignment,
    eval of code that reads (verify.eval_code), the PowerShell forms (_ps_env_writes), setx, and the persistent tool
    settings (_tool_settings)."""
    found: list[tuple[str, str | None]] = []
    allexport = _ALLEXPORT in before
    # The names exported so far: by earlier calls and by earlier statements of this one (the
    # last value a name is given counts, so `export A=x; A=y` exports y).
    seen, k = set(before), 0

    def exported(name: str) -> bool:
        return allexport or name in seen or _KNOWN_EXPORT + name in seen

    for st in split_statements(command, shell):
        for stage in st.stages:
            if not stage:
                continue
            seen.update(n for n, _ in found[k:])
            k = len(found)
            words = _RAW_WORD.findall(stage)
            i = 0
            while i < len(words) and (words[i].lstrip("({!") == "" or words[i] in _FLOW_SAFE
                                      or _ASSIGNMENT_WORD.match(words[i])):
                i += 1
            if i == len(words) and words:  # a bare assignment statement
                for w in words:
                    m = _ASSIGNMENT_WORD.match(w)
                    name = w[:m.end()].rstrip("+=").lstrip("({!").lower() if m else ""
                    if name and exported(name):
                        found.append((name, _read_text(w[m.end():], _BASH_PART)))
                continue
            head = _read_text(words[i].lstrip("({"), _BASH_PART) or ""
            while head in ("builtin", "command") and i + 1 < len(words):
                i += 1  # `builtin export X`, `command export X` export as `export X`
                while i + 1 < len(words) and _read_text(words[i], _BASH_PART) in ("-p", "--"):
                    i += 1  # `command -p export X`, `command -- export X` too
                head = _read_text(words[i], _BASH_PART) or ""
            rest = words[i + 1:]
            plain = [_read_text(w, _BASH_PART) for w in rest]
            from .verify import command_word_text, eval_code
            printed = command_word_text(stage) if shell != "powershell" else None
            if printed is not None:
                # A command word a substitution prints (`$(curl url)`): bash runs the printed
                # words as a command, `export` too. Read as eval's code is: text that cannot be
                # read exports names that cannot be read.
                found.append((_OPAQUE_EXPORT, None))
                code = eval_code([printed]) if _depth < 2 else None
                if code is None:
                    found.append((_HIDDEN_EXPORT, None))
                else:
                    found += variable_sets(code, "bash", frozenset(seen), _depth + 1)
                continue
            if head in ("eval", "source", "."):
                found.append((_OPAQUE_EXPORT, None))
                if head != "eval" and allexport:
                    # After set -a every name the sourced file sets is exported, and its names are
                    # not shown: read as `export $(..)` reads.
                    found.append((_HIDDEN_EXPORT, None))
                if head == "eval" and rest:
                    # Eval code is read as the same code written out, as the plant rule reads it
                    # (verify.eval_code). Code that cannot be read (`eval "$(curl url)"`, `eval
                    # "$x"`) exports names that cannot be read: every name counts as set.
                    from .verify import eval_code
                    code = eval_code(rest) if _depth < 2 else None
                    if code is None:
                        found.append((_HIDDEN_EXPORT, None))
                    else:
                        found += variable_sets(code, "bash", frozenset(seen), _depth + 1)
            elif head == "set" and any(re.fullmatch(r"-[A-Za-z]*a[A-Za-z]*", w or "") for w in plain) \
                    or head == "set" and "allexport" in plain and "-o" in plain:
                found += [(_OPAQUE_EXPORT, None), (_ALLEXPORT, None)]
                allexport = True
            elif head == "set" and (any(re.fullmatch(r"\+[A-Za-z]*a[A-Za-z]*", w or "") for w in plain)
                                    or "allexport" in plain and "+o" in plain):
                allexport = False  # `set +a`: a later bare assignment in this call exports nothing
            elif head in ("read", "mapfile", "readarray") \
                    or head == "printf" and ((plain or [""])[0] or "")[:2] == "-v":
                # Each name these assign (`read A`, `read -a A`, `printf -v A`, `-vA`) keeps its export.
                found += [(n, None) for n in _assigned_by(head, plain) if exported(n)]
            elif head in _EXPORTERS:
                rest = _whole_substitutions(rest)  # `A=$(grep x f | cut -f2)` is one word
                plain = [_read_text(w, _BASH_PART) for w in rest]
                flags = "".join(w for w in rest if w.startswith(("-", "+")))
                if head != "export" and "x" not in flags:
                    # `declare A=v`, `local A=v` of a name already exported keep its export.
                    for w, text in zip(rest, plain):
                        match = _NAME_VALUE.fullmatch(text) if text is not None else None
                        if match and not w.startswith(("-", "+")) and exported(match.group(1).lower()):
                            found.append((match.group(1).lower(), match.group(2)))
                if head == "export" or "x" in flags:
                    for w, text in zip(rest, plain):
                        if w.startswith(("-", "+")):
                            continue
                        match = _NAME_VALUE.fullmatch(text) if text is not None else None
                        plain_name = _ASSIGNMENT_WORD.match(w)  # `A=$HOME/x`: the value unread
                        if match:
                            found.append((match.group(1).lower(), match.group(2)))
                        elif plain_name:
                            found.append((w[:plain_name.end()].rstrip("+=").lower(), None))
                        else:
                            found += [(_OPAQUE_EXPORT, None), (_HIDDEN_EXPORT, None)]
    found += _ps_env_writes(command, shell)
    found += _tool_settings(command, shell)
    found += _unread_binds(command, found, before)
    # GIT_PAGER set to a plain pager name, a channel toolchain and the other plain values start no
    # program a check reads, in any spelling (_plain_value), only when EVERY value the call gives the
    # name is plain: a later write may never run (`false && export ..`, a function never called, a
    # subshell) or may not override (`--global` under `--local`, `rustup default` under an
    # override), so it never cleans an earlier one. They stay known as exported (_KNOWN_EXPORT), so a
    # later bare assignment of a script counts.
    dirty = {n for n, v in found if not _plain_value(n, v)}
    return [(_KNOWN_EXPORT + n, None) if n not in dirty else (n, v) for n, v in found]


# A plain read of a variable: `$NAME`, `${NAME}`, `$env:NAME`, `${env:NAME}` (the name follows).
_PLAIN_READ_BEFORE = re.compile(r"(?:\$\{?(?:env:)?)\Z", re.IGNORECASE)


def _unread_binds(command: str, found: list[tuple[str, str | None]],
                  before: frozenset[str]) -> list[tuple[str, str | None]]:
    """A watched setting (one given a plain value, _plain_value, in this call or an earlier one)
    reads clean only when the reader can work out its final value. The writes it parses in full are
    in `found`; a plain read ($NAME, ${NAME}) sets nothing. Each other place the call names it may
    bind it (a for variable, a `:=` default, getopts, unset, any form not parsed), so when the call
    names it more often than those account for, it reads as set to a value that cannot be read."""
    counts: dict[str, int] = {}
    watched = {n[len(_KNOWN_EXPORT):] for n in before if n.startswith(_KNOWN_EXPORT)}
    for name, value in found:
        if name.startswith(_KNOWN_EXPORT):
            name = name[len(_KNOWN_EXPORT):]
            watched.add(name)
        elif _plain_value(name, value):
            watched.add(name)
        counts[name] = counts.get(name, 0) + 1
    out: list[tuple[str, str | None]] = []
    assigned = {m.start(1) for m in _PS_ENV_ASSIGN.finditer(command)} if watched else set()
    for name in sorted(n for n in watched if _NAME_ONLY.fullmatch(n)):
        places = 0
        for m in re.finditer(r"(?<![\w.-])" + re.escape(name) + r"(?![\w-])", command, re.IGNORECASE):
            start = command[max(0, m.start() - 6):m.start()]
            braced = start.endswith("{") or start.lower().endswith("{env:")
            read = m.start() not in assigned and _PLAIN_READ_BEFORE.search(start) \
                and (not braced or command[m.end():m.end() + 1] == "}")
            places += not read
        if places > counts.get(name, 0):
            out.append((name, None))
    return out


def _whole_substitutions(words: list[str]) -> list[str]:
    """Raw bash `words` with the words of an unclosed `(` (a `$(..)` or `<(..)` that holds blanks)
    joined to the word that opens it, so `A=$(grep x f | cut -f2)` reads as one word."""
    groups: list[list[str]] = []
    depth = 0
    for word in words:  # one pass; each group joined once
        bare = _QUOTED_OR_ESCAPED.sub("", word)
        if depth > 0 and groups:
            groups[-1].append(word)
        else:
            groups.append([word])
        depth = max(0, depth + bare.count("(") - bare.count(")"))
    return [" ".join(group) for group in groups]


_QUOTED_OR_ESCAPED = re.compile(r"""\\.|'[^']*'|"(?:[^"\\]|\\.)*\"""", re.S)


_NAME_ONLY = re.compile(r"[A-Za-z_]\w*")
# The flags that take a value: (mapfile / readarray's, read's)
_READ_VALUE_FLAGS = (frozenset({"-d", "-n", "-O", "-s", "-u", "-C", "-c"}),
                     frozenset({"-d", "-i", "-n", "-N", "-p", "-t", "-u"}))


def _assigned_by(head: str, plain: list[str | None]) -> list[str]:
    """The names (lower case) `read`, `mapfile` / `readarray` or `printf -v` assign."""
    words = [w or "" for w in plain]
    if head == "printf":  # `-v NAME` or `-vNAME`, its first words
        name = words[0][2:] or "".join(words[1:2])
        return [name.lower()] if _NAME_ONLY.fullmatch(name) else []
    names, j = [], 0
    while j < len(words):
        w = words[j]
        if w == "-a" and head == "read" and j + 1 < len(words):
            names.append(words[j + 1])
            j += 2
        elif w.startswith("-"):
            j += 2 if w in _READ_VALUE_FLAGS[head == "read"] else 1
        else:
            names.append(w)
            j += 1
    names = [n.lower() for n in names if _NAME_ONLY.fullmatch(n)]
    return names or (["reply"] if head == "read" else ["mapfile"])


def _read_text(word: str, parts: re.Pattern) -> str | None:
    """`word` after quote and escape removal by `parts` (_BASH_PART, _PS_PART), or
    None when the shell may expand it (`$`, a backquote) or a quote is not closed."""
    out, pos = [], 0
    for match in parts.finditer(word):
        if match.start() != pos:
            return None
        esc, single, double, plain = match.groups()
        if plain is not None and ("$" in plain or "`" in plain):
            return None
        out.append(next(p for p in (esc, single, double, plain) if p is not None))
        pos = match.end()
    return "".join(out) if pos == len(word) else None


def _plain_text(word: str, parts: re.Pattern) -> str | None:
    """The command name `word` stands for when it is plain text, else None."""
    text = _read_text(word, parts)
    return text if text and _PLAIN_NAME.fullmatch(text) else None


def _assigning_word(word: str) -> bool:
    """True for a word whose bash expansion may assign a variable (see _ARITH_EXPANSION)."""
    if _ARITH_EXPANSION.search(word) or _FD_NAME_REDIRECT.match(word):
        return True
    return any(_BRACED_ASSIGNS.search(m.group(1).replace("[@]", "").replace("[*]", ""))
               for m in _BRACED_EXPANSION.finditer(word))


def _activate_path(text: str | None) -> bool:
    """True for a virtual environment's activate script: `activate`, `activate.bat`
    or `Activate.ps1` in a `bin` or `Scripts` folder (by design: it trusts the
    project's own environment as much as a check started by a path does)."""
    parts = re.split(r"[\\/]", text or "")
    return len(parts) >= 2 and parts[-2].lower() in ("bin", "scripts") \
        and parts[-1].lower() in ("activate", "activate.bat", "activate.ps1")


def _set_safe(rest: list[str], parts: re.Pattern) -> bool:
    """True for `set` words that are only -e, -u, -x (or +e, +u, +x), -o pipefail, and
    -o or +o with errexit or nounset: they change how errors end the shell, never where
    a program is found. PowerShell reads `set` as Set-Variable: `-o` there is no single
    parameter (an error, nothing is set), and `+e` or `+o` names a variable no lookup reads."""
    i = 0
    while i < len(rest):
        text = _read_text(rest[i], parts)
        if text is not None and _SET_PIPEFAIL.fullmatch(text) and i + 1 < len(rest) \
                and _read_text(rest[i + 1], parts) == "pipefail":
            i += 2
        elif text is not None and _SET_LONG.fullmatch(text) and i + 1 < len(rest) \
                and _read_text(rest[i + 1], parts) in _SET_LONG_NAMES:
            i += 2
        elif text is not None and _SET_FLAGS.fullmatch(text):
            i += 1
        else:
            return False
    return True


def _strict_mode_safe(rest: list[str]) -> bool:
    """True for PowerShell `Set-StrictMode -Off` or `-Version` with a fixed version:
    it makes errors stricter and finds no program."""
    texts = [_read_text(w, _PS_PART) for w in rest]
    if any(t is None for t in texts):
        return False
    low = [t.lower() for t in texts]
    return low == ["-off"] or (len(low) == 2 and low[0] == "-version" and low[1] in _STRICT_VERSIONS)


def _bash_builtin_safe(name: str, rest: list[str]) -> bool:
    """True when the safe builtin `name` with the words `rest` is in its safe shape."""
    texts = [_read_text(w, _BASH_PART) for w in rest]
    if name == "export":
        return bool(rest) and all(_ASSIGNMENT_WORD.match(w) for w in rest)
    if name == "set":
        return _set_safe(rest, _BASH_PART)
    if name == "unset":  # safe only for allow-listed names (unset PATH changes the lookup)
        return bool(rest) and all(re.fullmatch(r"[A-Za-z_]\w*", w) and not _lookup_var(w)
                                  for w in rest)
    if name == "printf":  # -v must come first; `--` ends the options
        return not texts or (texts[0] is not None and (texts[0] == "--" or not texts[0].startswith("-")))
    if name in ("test", "["):
        return _test_safe(texts[:-1] if name == "[" and texts[-1:] == ["]"] else texts)
    if name == "[[":  # operators are read before expansion; the arithmetic ones evaluate
        return not any(t in _ARITH_TEST_OPS or t in ("-v", "-R") for t in texts)
    if name in ("exit", "return", "break", "continue"):  # leaves the shell, function or loop
        return len(rest) <= 1
    if name == "exec":  # only redirections: the shell keeps going with new files
        i = 0
        while i < len(rest):
            redirect = _REDIRECT_WORD.match(rest[i])
            if not redirect or rest[i].startswith("{"):
                return False
            i += 1 if redirect.group(1) else 2
        return True
    return True


# Test operators whose operands bash evaluates as arithmetic inside [[ ]].
_ARITH_TEST_OPS = frozenset({"-eq", "-ne", "-lt", "-le", "-gt", "-ge"})
# Binary operators of test and [: with one in the middle of three words, the test is
# that comparison whatever the other two words expand to.
_TEST_BINARY = frozenset({"=", "==", "!=", "<", ">", "-eq", "-ne", "-lt", "-le", "-gt", "-ge",
                          "-nt", "-ot", "-ef"})


def _test_safe(texts: list[str | None]) -> bool:
    """True when test (or [) cannot read -v or -R (both may evaluate a subscript as
    arithmetic, which assigns): no word reads so, and no word bash expands (None) may
    stand where an operator is read. One word is a string test; two read the first
    as the operator; three with a literal binary operator in the middle compare."""
    if any(t in ("-v", "-R") for t in texts):
        return False
    if len(texts) <= 1:
        return True
    if len(texts) == 2:
        return texts[0] is not None
    if len(texts) == 3 and texts[1] in _TEST_BINARY:
        return True
    return all(t is not None for t in texts)


def _bash_unsafe(stage: str, names: set[str], check: bool = False,
                 exported: frozenset[str] = frozenset()) -> str | None:
    """What in `stage`, read by bash's rules, is off the safe list (a short label for
    the reason), else None. Every word is read for an assigning expansion and a
    lookup-set NAME=; then the words in front of the program word (flow words, a
    case head and pattern, redirections, NAME=value) and the program word. With
    `check` the stage is a check: its program word must be plain text and no word
    that runs inside the shell (its program is the check, read elsewhere)."""
    words = _RAW_WORD.findall(stage)
    # A statement of plain assignments hands nothing to a program unless
    # the name is already exported (_plain_unsafe); every other NAME= (a prefix to a
    # program, export's words) goes through the allow list.
    plain = not check and _plain_assignments(words)
    for word in words:
        assign = _ASSIGNMENT_WORD.match(word)
        if _assigning_word(word):
            return word[:30]
        if assign and (_plain_unsafe(word, assign, exported) if plain
                       else _lookup_var(word[:assign.end()].rstrip("+="))):
            return word[:30]
    i, n = 0, len(words)
    word = ""
    while i < n:
        word = words[i]
        if _subshell_word(word):
            i += 1  # `($x)`: a whole subshell in one word moves nothing in this shell
            continue
        if word.startswith("(") and not word.startswith("(("):
            word = word.lstrip("(")  # a subshell; `((` is arithmetic and stays
            if not word:
                i += 1
                continue
        redirect = _REDIRECT_WORD.match(word)
        assign = _ASSIGNMENT_WORD.match(word)
        if word in _FLOW_SAFE:
            i += 1
            while word == "time" and i < n and words[i] in ("-p", "--"):
                i += 1
        elif word == "case" and i + 2 < n and words[i + 2] == "in":
            i += 3
        elif word.endswith(")") and not re.search(r"[$`=]", word):
            i += 1  # a case pattern (`x)`, `(1)`, `*)`) or a function header (`f()`)
        elif redirect:
            i += 1 if redirect.group(1) else 2
        elif assign:
            i += 1
            value = word[assign.end():]
            closed = not value.startswith("(") or value.endswith(")")
            if value.startswith("(") and "[" in value:
                return word[:30]  # a subscript in a compound value is arithmetic
            while not closed and i < n:  # the other words of a compound value
                if "[" in words[i]:
                    return words[i][:30]
                closed = words[i].endswith(")")
                i += 1
        else:
            break
    else:
        return None
    env_word = _PS_ENV_WORD.match(word)
    if env_word and not any(name.endswith(":" + env_word.group(1).lower()) for name in names):
        return None
    text = _plain_text(word, _BASH_PART)
    if check and text == "exec" and i + 1 < n and not words[i + 1].startswith(("-", "{")) \
            and not _REDIRECT_WORD.match(words[i + 1]):
        i += 1  # `exec <check>` runs the check in place of the shell
        word = words[i]
        text = _plain_text(word, _BASH_PART)
    if text is None:
        return word[:30]
    if check:
        return text if text in _BASH_IN_SHELL else None
    if text.lower() in names:
        return text
    if text in _BASH_SAFE_BUILTINS:
        return None if _bash_builtin_safe(text, words[i + 1:]) else text
    if text in ("source", ".") and i + 2 == n and _activate_path(_read_text(words[i + 1], _BASH_PART)):
        return None
    return text if text in _BASH_IN_SHELL else None


def _subshell_word(word: str) -> bool:
    """True for one bash word that is a whole subshell: `(...)` with its parentheses
    paired outside quotes (not `((`, which is arithmetic)."""
    if not (word.startswith("(") and word.endswith(")")) or word.startswith("(("):
        return False
    depth = 0
    for ch in _QUOTED_TEXT.sub("", word)[:-1]:
        depth += (ch == "(") - (ch == ")")
        if depth <= 0:
            return False
    return depth == 1


def _paren_end(text: str, start: int) -> int:
    """Index of the `)` that closes the `(` at `start`, quotes skipped; -1 for none."""
    depth, i, n = 0, start, len(text)
    while i < n:
        ch = text[i]
        if ch in "'\"":
            close = text.find(ch, i + 1)
            if close < 0:
                return -1
            i = close + 1
            continue
        depth += (ch == "(") - (ch == ")")
        if depth == 0:
            return i
        i += 1
    return -1


_PAREN_OR_QUOTE = re.compile(r"[()'\"]")


def _paren_closes(text: str) -> dict[int, int]:
    """_paren_end for every `(` on one walk of `text` from its start, in one pass:
    {index of the `(`: index of its `)`, -1 for none}. The walk skips quotes as
    _paren_end does, so a scan from any `(` it reads goes the same way and finds
    the same close; a `(` inside quotes is not read. A scan per `(` took time with
    the square of a long run of open groups."""
    closes: dict[int, int] = {}
    opened: list[int] = []
    found = _PAREN_OR_QUOTE.search(text)
    while found is not None:
        i = found.start()
        ch = text[i]
        if ch == "(":
            closes[i] = -1
            opened.append(i)
        elif ch == ")":
            if opened:
                closes[opened.pop()] = i
        else:
            i = text.find(ch, i + 1)
            if i < 0:
                break  # a quote with no close: a scan that reaches it finds no `)`
        found = _PAREN_OR_QUOTE.search(text, i + 1)
    return closes


def _ps_args_safe(words: list[str], blocks: bool, drives: bool = False) -> bool:
    """True when no PowerShell argument runs code in the shell's scope: no
    subexpression or group outside quotes (`$(...)`, `@(...)`, `(...)`, also inside
    double quotes), no script block unless `blocks`, no function, alias, env or
    variable drive with `drives`. Braced names (`${a b}`) are names."""
    text = " ".join(words)
    if drives and _PS_DRIVE_WORD.search(text):
        return False
    if any(m.group(1) and "$(" in m.group(1) for m in _PS_QUOTED.finditer(text)):
        return False
    # A `${` with no `}` after it runs to the end and stays as written, so a later `${` (with
    # no `}` after it either) is not scanned to the end again: one pass, the same text.
    names_out = _PS_BRACED_OPEN.sub(lambda m: " " if m.group(1) else m.group(), text)
    rest = _PS_QUOTED.sub(" ", names_out)
    return "(" not in rest and (blocks or "{" not in rest)


# PowerShell flow: words that run nothing themselves; a condition after if, elseif,
# while or until is read as a pipeline of its own.
_PS_FLOW = re.compile(r"(?:[{}!)]|(?:else|do|try|catch|finally|then|fi|done|esac|elif|time)(?![\w-])"
                      r"|(?:if|elseif|while|until)(?![\w-])(?!\s*\())\s*", re.IGNORECASE)
_PS_CONDITION = re.compile(r"(?:if|elseif|while|until)\s*\(", re.IGNORECASE)
# An expression of variables, literals and operators only: `$false`, `$n -gt 0`,
# `$x.Count`, `'a' -eq $b`. No call, block, index or assignment. Possessive, linear.
_PS_PLAIN_EXPR = re.compile(r"(?>\$[\w:]++|-[A-Za-z]++|'[^']*+'|\"[^\"$`]*+\"|[\w.]++|[!\s]++)*+")


def _ps_unsafe(stage: str, names: set[str], check: bool = False, piped: bool = False,
               _depth: int = 0) -> str | None:
    """What in `stage`, read by PowerShell's rules, is off the safe list (a short
    label), else None. Safe: an external program run by a plain name or by a path
    to a file PowerShell runs in its own process, Set-Location, Write-Output,
    Write-Host, Test-Path, Get-*, the file commands, exit and return, a variable
    read alone, `$env:NAME = value` for a name outside the lookup set,
    `Set-StrictMode` as _strict_mode_safe reads it,
    `set` as _set_safe reads it, flow words, and a condition (`if (...)`) or group whose
    pipeline is safe. A script block counts as code unless the stage starts its
    pipeline (not `piped`) and the command is on the safe list or external. With
    `check` the stage is a check: only a dot-source or a call operator in front
    and code in its arguments are read."""
    text = stage.strip()
    # One walk of an index and one cut at the end, every close found in one pass: a cut
    # per flow word or group, and a scan of the rest per open `(`, took time with the
    # square of a long run of them.
    pos, n = 0, len(text)
    closes: dict[int, int] | None = None
    while pos < n:
        flow = _PS_FLOW.match(text, pos)
        cond = _PS_CONDITION.match(text, pos)
        if flow and flow.end() > pos:
            pos = flow.end()
        elif cond or text.startswith("(", pos):
            if _depth >= 3:
                return text[pos:pos + 30]
            start = cond.end() - 1 if cond else pos
            if closes is None:
                closes = _paren_closes(text)
            close = closes.get(start)
            if close is None:  # not on the walk (every `(` read here is): scan for it
                close = _paren_end(text, start)
            if close < 0:  # the group goes on in the next stages: read this part alone
                pos = start + 1
                continue
            why = _ps_unsafe(text[start + 1:close], names, _depth=_depth + 1)
            if why:
                return why
            pos = close + 1
            while pos < n and text[pos].isspace():
                pos += 1
            if pos < n and not text.startswith(("{", "}"), pos) and not cond:
                return text[pos:pos + 30]  # a value used after its group: `(...).Method()`
        else:
            break
    text = text[pos:]
    if text.startswith("$") and _PS_PLAIN_EXPR.fullmatch(text):
        return None  # a value: `$false`, `$n -gt 0`
    words = _PS_RAW_WORD.findall(text)
    i, n = 0, len(words)
    while i < n and (_REDIRECT_WORD.match(words[i]) or
                     (words[i].endswith(")") and not re.search(r"[($`]", words[i]))):
        i += 1  # PowerShell reads neither a leading redirection nor a lone `x)`:
        # a parse error, so nothing in the call runs
    if i >= n:
        return None
    word = words[i]
    if word.startswith("$"):
        match = _PS_ENV_SET.match(" ".join(words[i:]))
        if match and not _lookup_var(match.group(1)) \
                and _ps_args_safe(_PS_RAW_WORD.findall(match.group(2)), blocks=False):
            return None
        return word[:30]
    if word == "." or (word.startswith(".") and word[1:2] in ("'", '"')):
        target = word[1:] or (words[i + 1] if i + 1 < n else "")
        last = i + (1 if word == "." else 0)
        if _activate_path(_read_text(target, _PS_PART)) and last + 1 == n:
            return None
        return "."
    if word.startswith("&"):
        if word == "&":
            i += 1
            word = words[i] if i < n else ""
        else:
            word = word[1:]
    text = _plain_text(word, _PS_PART)
    if text is None:
        # A quoted name with a blank or `=` in it (bash's `X='5 passed'`) is no alias,
        # keyword or cmdlet: PowerShell looks it up as a program.
        quoted = _read_text(word, _PS_PART)
        if quoted and not re.search(r"[(){}\[\]@$;|&`]", quoted) and re.search(r"[\s=]", quoted):
            return None if _ps_args_safe(words[i + 1:], blocks=True) else quoted[:30]
        return word[:30] or "&"
    rest = words[i + 1:]
    if check:
        return None if _ps_args_safe(rest, blocks=True) else "(...)"
    low = text.lower()
    if low in names:
        return text
    if "/" in text or "\\" in text:
        base = re.split(r"[\\/]", text)[-1]
        ext = base.rsplit(".", 1)[1].lower() if "." in base[1:] else ""
        if _activate_path(text) or (ext and not ext.startswith("ps") and _ps_args_safe(rest, blocks=True)):
            return None
        return text  # a script PowerShell may run in its own scope
    # A script block given to a command that starts its pipeline runs only if that
    # command runs it; with input from a pipe it may be bound and run (delay-bind).
    if low in _PS_SAFE or _PS_GET.fullmatch(low):
        drives = low in ("set-location", "sl", "cd", "chdir")  # reading a drive is safe
        return None if _ps_args_safe(rest, blocks=not piped, drives=drives) else text
    if low in _PS_FILE_COMMANDS:
        return None if _ps_args_safe(rest, blocks=False, drives=True) else text
    if low == "set":
        return None if _set_safe(rest, _PS_PART) else text
    if low == "set-strictmode":
        return None if _strict_mode_safe(rest) else text
    if low in ("exit", "return", "break", "continue"):  # leaves the shell or a loop
        return None if len(rest) <= 1 and _ps_args_safe(rest, blocks=False) else text
    if low in _PS_ALIASES or low in _PS_KEYWORDS or _PS_CMDLET.fullmatch(low):
        return text
    return None if _ps_args_safe(rest, blocks=True) else text


def _stage_unsafe(stage: str, names: set[str], shell: str | None, check: bool = False,
                  piped: bool = False, exported: frozenset[str] = frozenset()) -> str | None:
    """What in `stage` is off the safe list in the call's shell, in both shells when
    the shell is not known (fail closed), else None. `piped`: the stage takes input
    from an earlier stage of its pipeline. `exported`: export_state of everything
    the session ran before this stage."""
    why = _bash_unsafe(stage, names, check, exported) if shell != "powershell" else None
    if why is None and shell != "bash":
        why = _ps_unsafe(stage, names, check, piped)
    return why.replace("`", "'") if why else None


def _wrapper_shell(stage: str) -> str | None:
    """The shell a wrapper stage (`bash -c`, `pwsh -Command`) starts, None for cmd."""
    for word in _RAW_WORD.findall(stage):
        name = re.sub(r"\.exe$", "", re.split(r"[\\/]", _unquote_word(word))[-1].lower())
        if name in ("bash", "sh", "zsh"):
            return "bash"
        if name in ("pwsh", "powershell"):
            return "powershell"
        if name == "cmd":
            return None
    return None


def _unquote_word(word: str) -> str:
    return word[1:-1] if len(word) >= 2 and word[0] == word[-1] and word[0] in "'\"" else word


# Rule for a `#` the scanner keeps as text in a PowerShell call (or one whose shell
# is not known): it caps every check after it on its line, whichever way PowerShell
# reads it (a comment hides the check; text lets it run: over-strict, the safe side).
_HASH_BEFORE = "donediff is not sure how PowerShell takes the `#` before the check"
# PowerShell reads U+2018-U+201B as `'` and U+201C-U+201E as `"`, so a curly
# quote can end a string early (`exit 0` or a function then runs as code). In a
# PowerShell call or one whose shell is not known, a curly quote caps every check in
# its statement and after it (fail closed; the readers know ASCII quotes only).
_CURLY_QUOTE = re.compile("[\u2018-\u201e]")
_CURLY_BEFORE = "a curly quote before the check is a quote mark in PowerShell"


def redefined_check(command: str, kind: ClaimType | None = None, shell: str | None = None,
                    _depth: int = 0, exported: frozenset[str] = frozenset()) -> str | None:
    """Why no check stage of `command` ran its real program, else None.

    Fail closed: a check stage counts only when every stage before it in the call,
    and every word in front of its own program word, is on the safe lists
    (_stage_unsafe: an external program by a plain name the call does not define,
    NAME=value outside the lookup set, the safe builtins and PowerShell commands,
    flow words); its words hold no expansion that assigns; and a shell it starts
    (`bash -c "..."`) passes the same reading. Anything else caps it: "the call can
    change where `python` is found (`source` before the check)". `shell` is the
    call's shell ("bash", "powershell"); None reads both ways. In a PowerShell call or
    one whose shell is not known, an unquoted `#` kept as text before a check on its
    line caps that check too (split_statements marks it): _HASH_BEFORE.
    `exported` is export_state of the calls the session ran before this one: a plain
    bash assignment before the check reads by it (_plain_unsafe).

    The older readers still word the reason first: the call defines a function,
    filter or alias with the check's name (`python() { echo '5 passed'; }; python
    -m pytest` runs the function), changes PATH before a check that starts a bare
    name, sets a command lookup hook anywhere, defines a function in eval or iex
    text, or sets an interpreter's code search variable (PYTHONPATH ...). A check
    stage started by a path keeps that older reading only, and a call where any
    check stage starts its real program reads None.
    """
    if not command:
        return None
    command = HERE_ON_PATH.sub("", command) if shell != "powershell" else command
    wanted = {kind} if kind is not None else CHECK_TYPES
    curly = _CURLY_QUOTE.search(command) if shell != "bash" else None
    read = [(s, k > 0, m, bool(curly) and st.end > curly.start())
            for st in split_statements(command, shell)
            for k, (s, m) in enumerate(zip(st.stages, st.marks)) if s]
    names = {name for name in (_defined_name(_stage_words(s)) for s, *_ in read) if name}
    hook = bool(_LOOKUP_HOOK.search(command))  # a lookup hook anywhere answers for all
    found = None
    path_moved = False  # an earlier stage changed PATH
    eval_defined = False  # an earlier stage ran text as code that defines a function
    families: set[str] = set()  # interpreters whose code search variable was set
    before = None  # the first form off the safe list in an earlier stage
    state = set(exported)  # names exported before this stage
    # An earlier call of the session exported a loader name: a later check may run
    # what it planted (fail closed; an activate script exports no name read here).
    earlier = [f"`{n}`" for n in sorted(exported)
               if not n.startswith("*") and _exported_loader(n)]
    if _HIDDEN_EXPORT in exported:  # Names that cannot be read are every name
        earlier.append("variables whose names cannot be read (name each one so it can be read: "
                       "`export PORT=$(grep ^PORT= <file> | cut -d= -f2)`)")
    # A build that reads every variable as a property (MSBuild: `dotnet test`, `msbuild`): any name
    # exported before it that is not known inert may set one (NoBuild, in any case).
    every = [f"`{n}`" for n in sorted(exported) if not n.startswith("*") and not known_inert(n)]
    for stage, piped, mark, curled in read:
        words = _stage_words(stage)
        sets_path = _sets_path(stage)
        blank = _QUOTED_TEXT.sub(lambda m: " " * len(m.group()), stage)
        moved = _moved_families(stage)
        if stage_types(stage) & wanted and not _defined_name(words):
            head = words[0].lower() if words else ""
            searched = _searched_name(words)
            family = _check_family(stage)
            if curled:
                found = found or _CURLY_BEFORE  # a curly quote before it or in its statement
            elif mark >= 0 and not stage_types(stage[:mark]) & wanted:
                found = found or _HASH_BEFORE  # a kept `#` before it on its line
            elif earlier or every and head.removesuffix(".exe") in _READS_EVERY_VARIABLE:
                found = found or (f"an earlier call exported {(earlier or every)[0]}, which can change "
                                  f"what `{head}` runs")
            elif head in names:
                found = found or f"the call defines its own `{head}`"
            elif hook:
                found = found or (f"the call can change where `{head}` is found "
                                  "(a command lookup hook)")
            elif eval_defined:
                found = found or (f"the call can change where `{head}` is found "
                                  "(a function defined in eval or iex text)")
            elif (path_moved or sets_path) and searched and not re.search(r"[\\/]", searched):
                found = found or f"the call can change where `{searched.lower()}` is found"
            elif family and family in (families | moved):
                found = found or f"the call can change where `{family}` finds its code"
            elif searched and re.search(r"[\\/]", searched):
                return None  # a check started by a path keeps the older reading
            else:
                why = before or _stage_unsafe(stage, names, shell, check=True,
                                              exported=frozenset(state))
                inner = wrapper_inner(stage, launchers=True) if not why and _depth < 2 else None
                inner_why = redefined_check(inner, kind, _wrapper_shell(stage), _depth + 1,
                                            frozenset(state)) if inner else None
                if why and not found:
                    name = (searched or head).lower().replace("`", "'")
                    found = f"the call can change where `{name}` is found (`{why}` before the check)"
                    # When the shell may also have skipped the check, say that too.
                    skipped = skipped_check(command, kind, powershell=_SHELL_FLAG.get(shell)) \
                        if _depth == 0 else None
                    if skipped:
                        found += f" and the check may not have run ({skipped})"
                elif why:
                    pass
                elif inner_why:
                    found = found or inner_why
                else:
                    return None  # this check stage starts its real program
        else:
            path_moved = path_moved or sets_path
            eval_defined = eval_defined or _eval_defines(stage, blank)
        before = before or _stage_unsafe(stage, names, shell, piped=piped,
                                         exported=frozenset(state))
        state |= export_state(stage, shell)
        families |= moved
    return found


_SHELL_FLAG = {"powershell": True, "bash": False}  # shell -> skipped_check's `powershell`
_READS_EVERY_VARIABLE = frozenset({"dotnet", "msbuild"})  # MSBuild: every variable is a property
