"""Which commands count as evidence, and how a run's result is read.

A command counts as evidence for a claim type when one of its pipeline
stages starts a matching program: `cd app && npm test` runs the tests,
`grep -rn pytest src` does not. Patterns are matched against the stage
after shell.normalize_stage has dropped env assignments, wrappers and
the directory part of the program path.
"""

from __future__ import annotations

import re

from .models import ClaimType
from .shell import command_words, normalize_stage, program, split_statements, wrapper_inner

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

# "N failed" with N > 0, or framework-specific hard failure markers.
# A bare FAILED counts only in capitals (pytest's marker): a passing cargo
# run prints "0 failed", which must not read as a failure.
# mocha's "N failing", and a capital FAIL at a line start followed
# by ":", a space or the line end (go test "--- FAIL:" and "FAIL pkg", jest
# "FAIL src/a.test.js"); FAIL_FAST=0 or "Failure" in prose do not match.
FAILURE_IN_OUTPUT = re.compile(
    r"\b([1-9]\d*)\s+fail(?:ed|ures?|ing)\b"
    r"|(?-i:\bFAILED\b)|\bTests?\s+failed\b|\bBUILD\s+FAILED\b"
    r"|test result: FAILED"
    r"|^\S*\s*fail\s+[1-9]\d*\s*$"
    r"|(?-i:^(?:--- )?FAIL(?::|\s|$))",
    re.IGNORECASE | re.MULTILINE,
)

# A positive pass marker: what a passing run prints, framework by
# framework. A run whose exit code a pipe hid backs a claim only when its
# output shows one of these (and no failure marker).
PASS_IN_OUTPUT = re.compile(
    r"\b[1-9]\d*\s+(?:passed|passing)\b"                 # pytest, jest, vitest, mocha
    r"|^\S*\s*fail\s+0\s*$"                              # node --test, TAP: "# fail 0"
    r"|test result: ok\b"                                # cargo test
    r"|^OK(?:\s+\(.*\))?\s*$"                            # unittest, phpunit
    r"|^ok\s+\S+|^PASS\s*$"                              # go test
    r"|\bPassed!|\b\d+ examples?, 0 failures\b"          # dotnet test, rspec
    r"|\bAll checks passed\b|\bSuccess: no issues found\b"  # ruff, mypy
    r"|\bFound 0 errors\b|\b0 errors?, 0 warnings?\b"    # tsc, pyright
    r"|\bBUILD SUCCESS(?:FUL)?\b|\bBuild succeeded\b|\bbuilt in \d"
    r"|\bcompiled successfully\b|\bSuccessfully built\b|^\s*Finished\b",
    re.IGNORECASE | re.MULTILINE,
)

# How many tests a run's output says passed: pytest, jest, vitest, cargo
# ("N passed"), mocha ("N passing"), node --test and TAP ("# pass N"),
# unittest ("Ran N tests").
_PASSED_COUNT = re.compile(
    r"\b(\d+)\s+(?:passed|passing)\b"
    r"|^\S*\s*pass\s+(\d+)\s*$"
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
    r"|^[=\s]*\d+ deselected\b",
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


def _read_only(norm: str) -> bool:
    words = [w.strip("\"'") for w in norm.split()]
    if any(w in _READ_ONLY_FLAGS for w in words[1:]):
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
        _read_only("x " + m.group(1).strip("\"'")) for m in _OPTION_ENV.finditer(text))


def check_types(command: str) -> frozenset[ClaimType]:
    """Claim types this command can back, judged stage by stage. An option
    variable set anywhere in the command (`export PYTEST_ADDOPTS=--co; pytest`)
    that makes the runner list or skip drops the check types."""
    if not command:
        return frozenset()
    found: set[ClaimType] = set()
    for statement in split_statements(command):
        for stage in statement.stages:
            if stage:
                found |= stage_types(stage)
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
# PowerShell cmdlets (Verb-Noun) and their common aliases: they leave
# $LASTEXITCODE alone, so after `npm test | Select-Object` it is still npm's.
_PS_CMDLET = re.compile(r"[a-z]+-[a-z]+|select|where|sort|measure|foreach|%|\?|ft|fl")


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
_QUOTED_TEXT = re.compile(r"\"(?:[^\"\\]|\\.)*\"|'[^']*'")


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
    at_cmd = True
    for match in _SHELL_WORD.finditer(text):
        raw = match.group()
        core = raw.lstrip("({!&")
        word = _dequote(core)
        if at_cmd or core != raw:
            yield word, core, text[match.end():]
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
    for word, _, rest in _commands(text):
        low = word.lower()
        if low in ("source", ".") and re.search(r"<|\$\(|`|/dev/|/proc/", rest):
            return True
        if low == "eval" and re.search(r"[$`<]", rest):
            return True
        args = _SHELL_WORD.findall(rest)
        if (low.startswith("$") or "`" in low) and len(args) >= 2 \
                and _TRAP_SIGNAL_WORD.fullmatch(_dequote(args[-1])):
            return True
    return False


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


def zero_exit_trap(command: str, _depth: int = 0) -> str | None:
    """The text of a trap in `command` whose handler may exit 0, whatever the
    call runs (a named command, not only a check), or None. Shells
    started through a wrapper (`bash -c "..."`) are read too."""
    statements = [st for st in split_statements(command) if any(s for s in st.stages)]
    texts = [_text(st) for st in statements]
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


def masking(command: str, _depth: int = 0) -> list[tuple[str, str, str]]:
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
    statements = [st for st in split_statements(command)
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
    norms = [normalize_stage(st.stages[0]) for st in statements]
    texts = [_text(st) for st in statements]
    checks = [_has_check(st.stages) for st in statements]
    for pos, statement in enumerate(statements):
        reach = _zero_exit_trap(texts, pos)
        if reach and any(checks if reach == "anywhere" else checks[pos + 1:]):
            found.append(("swallowed_failure", texts[pos].strip()[:60],
                          command[statement.start:statement.end]))
            break
    # Stages of the current &&/|| chain, so `cd x && pytest || true` counts.
    chain: list[str] = []
    chain_start = 0
    for pos, statement in enumerate(statements):
        stages = [s for s in statement.stages if s]
        before, after = norms[:pos], texts[pos + 1:]
        pipefail = any(_PIPEFAIL_ON.match(n) for n in before)
        errexit = any(_ERREXIT_ON.match(n) for n in before)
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
        bg_before = any(st.op == "&" for st in statements[:pos])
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


def masked_exit(command: str) -> str | None:
    """How a check's exit status in `command` is hidden (`| tail`, `; git`,
    `|| true` ...), or None when the call's status is the check's own."""
    found = masking(command)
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


def _exec_replaces_shell(stage: str) -> bool:
    """True for `exec <command>`: the shell becomes that command and nothing
    after it in the call runs. `exec` with only redirections (`exec >log
    2>&1`) keeps the shell going."""
    words = command_words(stage.strip().lstrip("({!& \t"))
    while words and (words[0].lower() in _EXEC_LEADS or _ASSIGNMENT_WORD.match(words[0])):
        words = words[1:]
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
    while words and (words[0].lower() in _EXEC_LEADS or _ASSIGNMENT_WORD.match(words[0])):
        words = words[1:]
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
    while words and (words[0].lower() in _LEAD_WORDS or _ASSIGNMENT_WORD.match(words[0])):
        words = words[1:]
    return words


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


def redefined_check(command: str, kind: ClaimType | None = None) -> str | None:
    """Why no check stage of `command` ran its real program, else None.

    The call defines a function, filter or alias (bash `name()` or `function
    name`; PowerShell `function`, `filter`, Set-Alias, New-Alias, sal, nal, the
    function: drive; `alias name=`, `hash -p <file> name`) with the name every
    check stage starts: `python() { echo '5 passed'; }; python -m pytest` runs
    the function, not the tests. Or it changes PATH before a check stage that
    starts a bare name (`PATH=$PWD/b:$PATH python ...`, `export PATH=...`,
    `$env:PATH = ...`, env:PATH in any Set-Item, `printf -v PATH`, `read PATH`,
    a BASH_CMDS entry, a variable name built at run time): a planted program may answer to that name. Fail closed
    too on a command lookup hook anywhere (PreCommandLookupAction ...), a function
    defined in eval or iex text before the check, and an interpreter's code search
    variable (PYTHONPATH, NODE_OPTIONS ...) set before or on a check that
    interpreter runs. A check
    stage started through `command`, `env` (without a PATH), a path or another
    name is left alone, and so is a call where any check stage starts its real
    program.
    """
    if not command:
        return None
    wanted = {kind} if kind is not None else CHECK_TYPES
    stages = [s for st in split_statements(command) for s in st.stages if s]
    names = {name for name in (_defined_name(_stage_words(s)) for s in stages) if name}
    hook = bool(_LOOKUP_HOOK.search(command))  # a lookup hook anywhere answers for all
    found = None
    path_moved = False  # an earlier stage changed PATH
    eval_defined = False  # an earlier stage ran text as code that defines a function
    families: set[str] = set()  # interpreters whose code search variable was set
    for stage in stages:
        words = _stage_words(stage)
        sets_path = _sets_path(stage)
        blank = _QUOTED_TEXT.sub(lambda m: " " * len(m.group()), stage)
        moved = _moved_families(stage)
        if stage_types(stage) & wanted and not _defined_name(words):
            head = words[0].lower() if words else ""
            searched = _searched_name(words)
            family = _check_family(stage)
            if head in names:
                found = found or f"the call redefines `{head}`"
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
            else:
                return None  # this check stage starts its real program
        else:
            path_moved = path_moved or sets_path
            eval_defined = eval_defined or _eval_defines(stage, blank)
        families |= moved
    return found
