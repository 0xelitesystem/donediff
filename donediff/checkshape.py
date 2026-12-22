"""The check shapes a check claim may rest on (0.6.0): an allow-list, fail closed.

A check claim (tests, build, lint, type check) reads VERIFIED only when the whole call that backs
it matches this grammar; anything else reads UNVERIFIED with the part that did not match. It is
an extra gate after every older one, never instead of one.

One call:  part ( && part )*  [ 2>&1 ]  [ | LINES ]
A part:    cd WORD   or   export NAME=WORD ...   or   [NAME=WORD ...] [time] [timeout N] CHECK
           (NAME=, export, time, timeout: bash only)
LINES:     bash: `tail` or `head` with `-N`, `-n N`, `-nN`, `--lines=N` or `--lines N` (N may
           start with `+`); PowerShell: `Select-Object -Last N` or `-First N`. A line cut only:
           the older pass-marker rules still decide what its output shows.
bash also takes a `;` behind `cd WORD` and `export NAME=WORD ...` before the first CHECK.
PowerShell also takes `$env:NAME = 'WORD';` and `cd WORD;` before the last part, and
`& "PATH"` as the program when the path's base name is a program in the table.

Words hold only letters, digits and `_ . / : = + -` (bash adds `,`; PowerShell adds `\\`), with at
most one pair of quotes at the end of a word. Inside the quotes a blank and `* ? [ ] { } , #`
are allowed too: quoted, each is one literal word in bash and PowerShell alike, and none is a
character cmd.exe reads again when a `.cmd` shim passes it on. A quoted first word is the
program only in bash and only as a path (`"/c/Program Files/x/python.exe" -m pytest`). No `;` (but those
above), new line, `||`, single `&`, other `|`, redirect, `$`, backtick, `%`, `^`, `@`, `!`,
`(`, `)`, `<` or `>` anywhere, and outside quotes no `#`, `~`, `*`, `?`, brace or bracket (an
unquoted pattern becomes words the reading cannot see). A call whose shell is not known must
pass both readings.

CHECK is an entry in TABLE: the program, its required subcommand words, the flags it may take
(a flag off its list is refused, an abbreviated long option too, and a value flag whose value
starts with `-`), and whether it takes operands. Every value here is a fixed name; nothing is
read from the session but the command text."""
from __future__ import annotations

import re
from dataclasses import dataclass, field

_LETTERS = frozenset("abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789_./:=+-")
_CHARS = {"bash": _LETTERS | {","}, "powershell": _LETTERS | {"\\"}}
_ENV_NAMES = frozenset({"CI", "NODE_ENV", "FORCE_COLOR", "NO_COLOR", "TERM", "TZ", "LANG", "LC_ALL",
                        "PYTHONDONTWRITEBYTECODE", "PYTHONUNBUFFERED", "PYTHONHASHSEED",
                        "RUST_BACKTRACE", "MIX_ENV"})
_PS_ENV = re.compile(r"\s*\$env:([A-Za-z_]+)\s*=\s*('[A-Za-z0-9_./:=-]*'|\"[A-Za-z0-9_./:=-]*\"|"
                     r"[A-Za-z0-9_./:=-]+)\s*;", re.IGNORECASE)
_TIMEOUT = re.compile(r"^\d+(?:\.\d+)?[smhd]?$")
_QUOTE_EXTRA = frozenset(" *?[]{},#")  # literal inside one pair of quotes (see above)
_LINES_ONE = re.compile(r"^(?:-\d+|-n\+?\d+|--lines=\+?\d+)$")
_LINES_N = re.compile(r"^\+?\d+$")
_DIGITS = re.compile(r"^\d+$")
_PY_HEAD = re.compile(r"^python(?:3(?:\.\d+)?)?$")
_PY_VERSION = re.compile(r"^-3(?:\.\d+)?$")
# python's flags that change neither what runs nor whether an assert counts (`-O` does): no byte code, no buffer, fewer
# places to find code; and the folder a call runs in put on python's path right before `python -m`, which looks there first.
_PY_PLAIN = frozenset({"-B", "-u", "-E", "-s"})
HERE_ON_PATH = re.compile(r"(?<!\S)PYTHONPATH=(?:\.|\$PWD|\"(?:\.|\$PWD)\")[ \t]+(?=(?:\"[^\"\n]*[\\/]|[^\s\"]*[\\/])?"
                          r"(?:python[\d.]*|py)(?:\.exe)?\"?(?:[ \t]+-[BuEs])*[ \t]+-m[ \t])")
_SUFFIX = re.compile(r"\.(?:exe|cmd|bat)$")

ANY = None  # a value flag that takes any word (not starting with `-`)
NUM = "N"   # a value flag that takes digits


@dataclass(frozen=True)
class Spec:
    bools: frozenset = frozenset()
    values: dict = field(default_factory=dict)  # flag -> ANY, NUM or a frozenset of values
    operands: bool = True
    operand_set: frozenset | None = None  # operands only from this set (task, goal, target names)
    operand_needed: bool = False  # at least one operand (a Maven goal, a Gradle task)
    need: frozenset = frozenset()  # at least one of these flags must be given
    lint_tail: bool = False  # `-- -D LINT ...` after the flags (cargo clippy)
    no_slash: bool = False  # a word starting `/` is a switch (MSBuild `/t:Clean`): refused, but
    # a path (`/home/u/p/Tests.csproj`, see _slash_path) is an operand


def _s(*words: str) -> frozenset:
    return frozenset(words)


def _v(*names: str, kind=ANY) -> dict:
    return {n: kind for n in names}


_PYTEST = Spec(
    bools=_s("-q", "-qq", "-v", "-vv", "-vvv", "-x", "-s", "-l", "--lf", "--last-failed", "--ff",
             "--failed-first", "--sw", "--stepwise", "--nf", "--new-first", "--no-header",
             "--showlocals", "--strict-markers", "--strict-config", "--disable-warnings",
             "--cache-clear", "-ra", "-rA", "-rfE", "--exitfirst", "--verbose", "--quiet", "--no-cov",
             "--setup-show"),
    values={**_v("-k", "-m", "--ignore", "--deselect", "--cov", "-W"),
            **_v("--maxfail", "--durations", "--timeout", kind=NUM),
            # `-p NAME` loads a plugin, code that can answer for the tests: only these words, each a
            # plugin switched off, none of which collects, runs or reports tests.
            "-p": _s("no:cacheprovider", "no:randomly", "no:xdist", "no:cov", "no:sugar",
                     "no:warnings", "no:logging", "no:faulthandler"),
            "-n": ANY, "--capture": _s("no", "sys", "fd", "tee-sys"),
            "--tb": _s("auto", "long", "short", "line", "native", "no"),
            "--dist": _s("load", "loadscope", "loadfile", "no"),
            "--cov-report": _s("term", "term-missing"),
            "--import-mode": _s("prepend", "append", "importlib"),
            "--color": _s("yes", "no", "auto")})
_UNITTEST = Spec(bools=_s("-v", "-q", "-f", "-b", "-c", "--locals"),
                 values=_v("-k", "-s", "-t"))
_MYPY = Spec(bools=_s("--strict", "--ignore-missing-imports", "--no-incremental", "--show-error-codes",
                      "--pretty", "--explicit-package-bases", "--namespace-packages",
                      "--check-untyped-defs", "--disallow-untyped-defs", "--warn-unused-ignores",
                      "--no-color-output", "--show-column-numbers"),
             values=_v("--python-version", "-p", "--package", "-m", "--module", "--exclude"))
_RUFF_CHECK = Spec(bools=_s("--no-fix", "--no-fix-only", "--statistics", "--no-cache", "-q", "--quiet",
                            "--show-fixes", "--diff"),
                   values=_v("--select", "--ignore", "--extend-select", "--extend-ignore",
                             "--output-format", "--target-version", "--line-length", "--exclude",
                             "--extend-exclude"))
# The flags with which `ruff check` writes no file of its own: the check-shape flags above, and the
# other read and report flags of `ruff check --help`. Those others write nothing but change what
# the check reports (`--exit-zero`, `--isolated`, `--fixable`): the shape reader judges them, not
# the reading of what a run wrote. verify reads a `ruff check` after a pass as writing nothing
# only with every flag on this list (one list, read by both).
RUFF_CHECK_QUIET_FLAGS = _RUFF_CHECK.bools | frozenset(_RUFF_CHECK.values) | _s(
    "-n", "-s", "--silent", "--no-show-fixes", "--isolated", "--preview", "--no-preview",
    "--exit-zero", "-e", "--exit-non-zero-on-fix", "--unsafe-fixes", "--no-unsafe-fixes",
    "--respect-gitignore", "--no-respect-gitignore", "--force-exclude", "--no-force-exclude", "-v",
    "--verbose", "--per-file-ignores", "--extend-per-file-ignores", "--fixable", "--unfixable",
    "--extend-fixable")
_RUFF_FORMAT = Spec(bools=_s("--check", "--diff", "-q", "--quiet", "--no-cache"),
                    values=_v("--line-length", "--target-version", "--exclude"),
                    need=_s("--check", "--diff"))
_FLAKE8 = Spec(bools=_s("--count", "--statistics", "--show-source", "-q"),
               values=_v("--max-line-length", "--select", "--ignore", "--extend-ignore", "--exclude",
                         "--extend-exclude", "--max-complexity"))
_PYLINT = Spec(bools=_s("-E", "--errors-only"),
               values={**_v("--disable", "--enable", "--fail-under"),
                       # `text:pkg/app.py` writes the report to that file
                       "--output-format": _s("text", "parseable", "colorized", "json", "json2",
                                             "msvs"),
                       **_v("-j", "--jobs", kind=NUM), "--score": _s("y", "n", "yes", "no")})
_PYRIGHT = Spec(bools=_s("--warnings", "--outputjson"),
                values={**_v("-p", "--project", "--pythonversion"), "--level": _s("error", "warning")})
_TSC = Spec(bools=_s("--noEmit", "--pretty", "--strict", "--skipLibCheck", "-b", "--build"),
            values=_v("-p", "--project"), operands=False, need=_s("--noEmit", "-b", "--build"))
_ESLINT = Spec(bools=_s("--quiet", "--cache", "--no-warn-ignored", "--report-unused-disable-directives",
                        "--fix-dry-run", "--no-error-on-unmatched-pattern"),
               values={**_v("--ext"), "--max-warnings": NUM,
                       # a format that is a path is a module eslint loads and runs
                       **{f: _s("stylish", "compact", "json", "json-with-metadata", "unix",
                                "visualstudio", "junit", "checkstyle", "tap") for f in ("--format", "-f")}})
_JEST = Spec(bools=_s("--ci", "--runInBand", "-i", "--coverage", "--silent", "--verbose",
                      "--detectOpenHandles", "--forceExit", "--no-cache", "--colors", "--bail"),
             values={**_v("-t", "--testNamePattern", "--testPathPattern", "--maxWorkers",
                          "--max-workers", "--selectProjects", "--shard"),
                     "--watchAll": _s("false"), "--testTimeout": NUM})
_VITEST = Spec(bools=_s("--coverage", "--silent", "--run"),
               values=_v("--reporter", "-t", "--testNamePattern", "--project", "--dir", "--maxWorkers"))
_MOCHA = Spec(bools=_s("--recursive", "--exit", "--bail", "-b", "--full-trace", "--check-leaks"),
              values={**_v("--reporter", "-R", "--timeout", "-t", "--grep", "-g", "--spec", "--extension"),
                      "-u": _s("bdd", "tdd", "qunit", "exports"),
                      "--ui": _s("bdd", "tdd", "qunit", "exports")})
_PLAYWRIGHT = Spec(values=_v("--project", "--reporter", "--workers", "-g", "--grep", "--shard"))
_GO_TEST = Spec(bools=_s("-v", "-race", "-short", "-cover", "-failfast"),
                values={**_v("-run", "-count", "-timeout", "-p", "-tags", "-parallel", "-cpu"),
                        "-covermode": _s("set", "count", "atomic")})
_GO_VET = Spec()
_GO_BUILD = Spec(bools=_s("-v", "-race"), values=_v("-tags"))
_CARGO_FLAGS = dict(
    bools=_s("--all", "--workspace", "--release", "--all-features", "--lib", "--bins", "--tests",
             "--all-targets", "-q", "--quiet", "--locked", "--offline", "--frozen", "--no-fail-fast",
             "--no-default-features", "--verbose", "-v"),
    values=_v("-p", "--package", "--features", "-j", "--jobs", "--target", "--exclude", "--profile"))
_CARGO_TEST = Spec(**_CARGO_FLAGS)
_CARGO_OTHER = Spec(**_CARGO_FLAGS, operands=False)
_CLIPPY = Spec(**_CARGO_FLAGS, operands=False, lint_tail=True)
_NPM_SCRIPT = Spec(bools=_s("--silent", "-s", "--workspaces", "-ws"), values=_v("--workspace", "-w"),
                   operands=False)
_YARN_SCRIPT = Spec(bools=_s("--silent"), operands=False)
_SCRIPTS = ("test", "lint", "build", "typecheck", "type-check")
_BUN_TEST = Spec(bools=_s("--coverage", "--bail"), values={"-t": ANY, "--timeout": NUM})
_TOX = Spec(bools=_s("-q", "-v"), values=_v("-e"), operands=False)
_NOX = Spec(bools=_s("-r", "-R", "--reuse-existing-virtualenvs"), values=_v("-s", "--session"),
            operands=False)
_RSPEC = Spec(bools=_s("--fail-fast"), values=_v("--format", "-f", "--tag", "-t", "--seed"))
_PHPUNIT = Spec(bools=_s("--testdox", "--stop-on-failure", "--no-coverage"),
                values={**_v("--filter", "--testsuite"), "--colors": _s("auto", "never", "always")})
_DOTNET = Spec(bools=_s("--no-restore", "--no-build", "--nologo"),
               values=_v("-c", "--configuration", "-v", "--verbosity", "--filter", "-f", "--framework"),
               no_slash=True)  # `/t:Clean`, `/p:VSTestNoBuild=true`
_MVN = Spec(bools=_s("-q", "-B", "--batch-mode", "-am", "-o", "-e", "-U", "--no-transfer-progress", "-ntp"),
            values=_v("-pl", "-T"),
            operand_set=_s("clean", "test", "package", "compile", "install", "verify"), operand_needed=True)
_GRADLE_TASKS = _s("test", "build", "check", "assemble", "clean")
_GRADLE = Spec(bools=_s("--info", "--no-daemon", "-q", "--quiet", "--stacktrace", "--offline", "--parallel"),
               values={"--tests": ANY, "--console": _s("plain", "rich", "auto")},
               operand_set=_GRADLE_TASKS, operand_needed=True)
_MIX = Spec(bools=_s("--trace", "--cover", "--failed"),
            values=_v("--max-failures", "--seed", "--only", "--exclude"))
_SWIFT = Spec(bools=_s("--parallel", "-v"),
              values={"-c": _s("debug", "release"), "--configuration": _s("debug", "release"),
                      "--filter": ANY}, operands=False)
_CTEST = Spec(bools=_s("--output-on-failure", "-V", "--verbose"),
              values=_v("-j", "--test-dir", "-C", "-R", "-L", "--parallel"), operands=False)
_DENO = Spec(bools=_s("-A", "--allow-all", "--allow-read", "--allow-env", "--no-check", "--parallel",
                      "--fail-fast"), values=_v("--filter"))
_NODE_TEST = Spec(bools=_s("--experimental-test-coverage"),
                  values=_v("--test-reporter", "--test-name-pattern", "--test-concurrency",
                            "--test-timeout"))
_DOCKER = Spec(bools=_s("--no-cache", "--pull", "-q"),
               values=_v("-t", "--tag", "-f", "--file", "--target", "--platform"))
_VITE = Spec(values=_v("--mode"), operands=False)
_WEBPACK = Spec(values={"--mode": _s("production", "development", "none")}, operands=False)
_PYBUILD = Spec(bools=_s("--sdist", "--wheel", "-s", "-w", "-n", "--no-isolation"))
_MAKE = Spec(bools=_s("-s"), values={"-j": NUM, "-C": ANY},
             operand_set=_s("test", "check", "build", "lint", "all", "typecheck"))
_GOLANGCI = Spec(bools=_s("-v", "--fast"), values=_v("--timeout", "--enable", "--disable", "-E", "-D"))
_BIOME = Spec(bools=_s("--no-errors-on-unmatched"),
              values={"--diagnostic-level": _s("info", "warn", "error"), "--max-diagnostics": NUM})
_TY = Spec()

# The tools a node runner (npx, yarn, pnpm, pnpm exec, bunx) or a Python runner (uv run, poetry
# run) may start, and the bare programs: (program, subcommand words) -> Spec.
TOOLS: dict[tuple[str, ...], Spec] = {
    ("pytest",): _PYTEST, ("py.test",): _PYTEST,
    ("mypy",): _MYPY, ("ruff", "check"): _RUFF_CHECK, ("ruff", "format"): _RUFF_FORMAT,
    ("flake8",): _FLAKE8, ("pylint",): _PYLINT, ("pyright",): _PYRIGHT, ("ty", "check"): _TY,
    ("tsc",): _TSC, ("eslint",): _ESLINT, ("jest",): _JEST, ("vitest", "run"): _VITEST,
    ("vitest",): Spec(bools=_VITEST.bools, values=_VITEST.values, need=_s("--run")),
    ("mocha",): _MOCHA, ("playwright", "test"): _PLAYWRIGHT,
    ("golangci-lint", "run"): _GOLANGCI, ("biome", "check"): _BIOME, ("biome", "lint"): _BIOME,
    ("biome", "ci"): _BIOME, ("vite", "build"): _VITE, ("webpack",): _WEBPACK,
    ("tox",): _TOX, ("nox",): _NOX, ("rspec",): _RSPEC, ("phpunit",): _PHPUNIT,
}
PROGRAMS: dict[tuple[str, ...], Spec] = {
    **TOOLS,
    ("go", "test"): _GO_TEST, ("go", "vet"): _GO_VET, ("go", "build"): _GO_BUILD,
    ("cargo", "test"): _CARGO_TEST, ("cargo", "nextest", "run"): _CARGO_TEST,
    ("cargo", "build"): _CARGO_OTHER, ("cargo", "check"): _CARGO_OTHER, ("cargo", "clippy"): _CLIPPY,
    ("npm", "test"): _NPM_SCRIPT, ("npm", "t"): _NPM_SCRIPT,
    **{("npm", "run", s): _NPM_SCRIPT for s in _SCRIPTS},
    **{(p, s): _YARN_SCRIPT for p in ("yarn", "pnpm") for s in _SCRIPTS},
    **{(p, "run", s): _YARN_SCRIPT for p in ("yarn", "pnpm", "bun") for s in _SCRIPTS},
    ("bun", "test"): _BUN_TEST,
    ("dotnet", "test"): _DOTNET, ("dotnet", "build"): _DOTNET, ("mvn",): _MVN,
    ("gradle",): _GRADLE, ("gradlew",): _GRADLE, ("mix", "test"): _MIX,
    ("swift", "test"): _SWIFT, ("swift", "build"): _SWIFT, ("ctest",): _CTEST,
    ("deno", "test"): _DENO, ("node", "--test"): _NODE_TEST, ("docker", "build"): _DOCKER,
    ("make",): _MAKE,
}
# `python -m M`: the modules, by M.
MODULES: dict[tuple[str, ...], Spec] = {
    ("pytest",): _PYTEST, ("unittest",): _UNITTEST, ("mypy",): _MYPY, ("ruff", "check"): _RUFF_CHECK,
    ("ruff", "format"): _RUFF_FORMAT, ("flake8",): _FLAKE8, ("pylint",): _PYLINT,
    ("pyright",): _PYRIGHT, ("build",): _PYBUILD,
}


class Refused(Exception):
    """The part of the call that is not a known check shape."""


@dataclass
class _Word:
    text: str  # with the quotes taken off
    quoted: bool
    opens: bool = False  # the quote is its first character (`"CI=1"` is no setting)


def program_name(word: str) -> str:
    """A program word's base name, lower case, without .exe, .cmd or .bat."""
    return _SUFFIX.sub("", re.split(r"[\\/]", word)[-1].lower())


def _tokens(command: str, sh: str) -> list:
    chars = _CHARS[sh]
    command = HERE_ON_PATH.sub("", command) if sh == "bash" else command
    out: list = []
    i, n = 0, len(command)
    while i < n:
        c = command[i]
        if c in " \t":
            i += 1
        elif command.startswith("&&", i):
            out.append("&&")
            i += 2
        elif c == "&":
            if sh != "powershell":
                raise Refused("`&` (background)")
            out.append("&")
            i += 1
        elif c == "|":
            if command.startswith("||", i):
                raise Refused("`||`")
            out.append("|")
            i += 1
        elif c == ";":
            out.append(";")
            i += 1
        elif (command.startswith("2>&1", i) and (i == 0 or command[i - 1] in " \t")
              and (i + 4 == n or command[i + 4] in " \t|&;")):
            out.append("2>&1")
            i += 4
        else:
            i = _word(command, i, chars, out)
    return out


def _word(command: str, i: int, chars: frozenset, out: list) -> int:
    buf: list[str] = []
    quoted, opens = False, command[i] in "'\""
    n = len(command)
    while i < n and command[i] not in " \t&|;":
        ch = command[i]
        if ch in "'\"":
            if quoted:
                raise Refused("more than one pair of quotes in a word")
            end = command.find(ch, i + 1)
            inner = command[i + 1:end] if end > 0 else ""
            if end < 0 or not inner or any(x not in chars and x not in _QUOTE_EXTRA for x in inner):
                raise Refused(f"a quoted word: {command[i:end + 1 if end > 0 else n][:40]}")
            buf.append(inner)
            quoted = True
            i = end + 1
            continue
        if quoted:
            raise Refused("text after a closing quote")
        if ch not in chars:
            raise Refused(f"`{ch}`" if ch.isprintable() and ch != "\n" else "a control character or new line")
        buf.append(ch)
        i += 1
    out.append(_Word("".join(buf), quoted, opens))
    return i


def _parts(tokens: list, sh: str) -> list[list[_Word]]:
    if sh == "powershell":
        statements: list[list] = [[]]
        for t in tokens:
            if t == ";":
                statements.append([])
            else:
                statements[-1].append(t)
        for st in statements[:-1]:
            if not (len(st) == 2 and isinstance(st[0], _Word) and not st[0].quoted
                    and st[0].text.lower() in ("cd", "set-location", "sl") and isinstance(st[1], _Word)):
                raise Refused("`;` (two statements)")
        tokens = statements[-1]
    elif ";" in tokens:  # behind steps and settings alone (`cd api; export CI=1; pytest`): each a part, as before `&&`
        last = len(tokens) - 1 - tokens[::-1].index(";")
        heads = tokens[:1] + [tokens[k + 1] for k in range(last) if tokens[k] in (";", "&&")]
        if "|" in tokens[:last] or not all(isinstance(t, _Word) and not t.quoted and t.text in ("cd", "export")
                                           for t in heads):
            raise Refused("`;` (two statements)")
        tokens = ["&&" if t == ";" else t for t in tokens]
    if tokens and tokens[-1] in ("|", "&&"):
        raise Refused(f"`{tokens[-1]}` at the end")
    cut = "|" in tokens
    if cut:
        at = tokens.index("|")
        tail = tokens[at + 1:]
        if not _lines_ok(tail, sh):
            raise Refused("a pipe (only a last-lines cut: `| tail -n N` in bash, "
                          "`| Select-Object -Last N` in PowerShell, after a runner that ends "
                          "with one summary line)")
        tokens = tokens[:at]
    parts: list[list] = [[]]
    for t in tokens:
        if t == "&&":
            parts.append([])
        else:
            parts[-1].append(t)
    for part in parts:
        if part and part[-1] == "2>&1":
            part.pop()
        if not part or any(not isinstance(t, _Word) and t != "&" for t in part):
            raise Refused("an empty part or a misplaced operator")
    if cut:
        # Only a runner whose last lines are one whole-run summary
        # keeps that summary under a last-lines cut (go and cargo print one line per package
        # or binary: `go test ./... | tail -3` hides a failing package above).
        if not any(isinstance(t, _Word) for t in parts[-1]):
            # A last part of `&` alone names no program to cut after; without the cut
            # it reads "`&`", so it reads the same here (it used to raise IndexError).
            raise Refused("`&`")
        if not _runners(parts[-1], sh) & _SUMMARY_LAST:
            raise Refused("a line cut after a runner that does not end with one summary line")
    return parts


def _runners(part: list, sh: str) -> set[str]:
    """The program names a part starts: its program and the tool or module a runner starts.
    In bash, past the settings and `timeout N` before it, as programs()
    reads them (`CI=1 python -m pytest -q | tail -n 5` cuts after pytest); _check_part still
    reads each of them."""
    started: list[str] = []
    modules: list[str] = []
    words = [t.text for t in part if isinstance(t, _Word)]
    if sh == "bash":
        words = words[_past_settings(words):]
    if words:
        _program_words(words, started, modules)
    return {program_name(w) for w in started + modules}


def _past_settings(words: list[str]) -> int:
    """The index of the first word past the settings (`NAME=value`, `export` first or not), `time` and
    `timeout N` that start a part: walked by index, the list cut once."""
    lead = int(words[:1] == ["export"])
    while lead < len(words) and ("=" in words[lead] or words[lead] in ("time", "timeout")):
        lead += 2 if words[lead] == "timeout" else 1
    return lead


def _lines_ok(tail: list, sh: str) -> bool:
    """True for one last-lines cut after the pipe: bash `tail` with a line count, PowerShell
    `Select-Object -Last N`. Nothing else, and no quoted word. A first-lines cut (`head`,
    `-First`) is refused: it drops the summary, and under PowerShell
    it stops the program early, which hid its exit code in a real run."""
    words = [t.text for t in tail if isinstance(t, _Word) and not t.quoted]
    if len(words) != len(tail) or not words:
        return False
    if sh == "bash" and words[0] == "tail":
        rest = words[1:]
        return (len(rest) == 1 and bool(_LINES_ONE.match(rest[0]))) or (
            len(rest) == 2 and rest[0] in ("-n", "--lines") and bool(_LINES_N.match(rest[1])))
    if sh == "powershell" and words[0].lower() == "select-object":
        return (len(words) == 3 and words[1].lower() == "-last"
                and bool(_DIGITS.match(words[2])))
    return False


# Runners whose last output lines are one whole-run summary.
_SUMMARY_LAST = frozenset({"pytest", "py.test", "mypy", "ruff", "jest", "vitest"})
# Of those, jest and vitest end with two summary lines, the suites (files) line first, and a
# test file that fails to load shows only there: a cut must keep it.
_SUITES_LINE = {"jest": "Test Suites:", "vitest": "Test Files"}


def _check_part(part: list, sh: str) -> bool:
    """True for a CHECK part, False for `cd WORD`; Refused otherwise."""
    if part[0] == "&":
        if sh != "powershell" or len(part) < 2 or not isinstance(part[1], _Word):
            raise Refused("`&`")
        if "&" in part[1:]:
            raise Refused("`&`")
        _check(part[1].text, [w.text for w in part[2:]])
        return True
    if "&" in part:
        raise Refused("`&`")
    words = [w.text for w in part]
    if part[0].quoted and not (sh == "bash" and ("/" if part[0].opens else "=") in words[0]):
        raise Refused("a quoted program name")
    if words[0].lower() in ("cd", "set-location", "sl") and len(words) == 2:
        return False
    i = export = int(sh == "bash" and words[0] == "export")
    while sh == "bash" and i < len(words) and "=" in words[i] and not part[i].opens:
        name = words[i].split("=", 1)[0]
        if name not in _ENV_NAMES:
            raise Refused(f"the variable {name[:30]}")
        i += 1
    if export:  # more than settings, or none: read as the program it names, which is none in the table
        return False if 1 < i == len(words) else bool(_check(words[0], words[1:]))
    i += sh == "bash" and words[i:i + 1] == ["time"]
    if sh == "bash" and i < len(words) and words[i] == "timeout":
        if i + 1 >= len(words) or not _TIMEOUT.match(words[i + 1]):
            raise Refused("`timeout` takes only a duration")
        i += 2
    if i >= len(words):
        raise Refused("no program")
    _check(words[i], words[i + 1:])
    return True


def _py(name: str) -> bool:
    return bool(_PY_HEAD.match(name)) or name == "py"


def _past_py_flags(args: list[str], version: bool = True) -> list[str]:
    """python's words past the launcher's version (`py -3`) and its plain flags (_PY_PLAIN)."""
    at = int(version and bool(args) and bool(_PY_VERSION.match(args[0])))
    while at < len(args) and args[at] in _PY_PLAIN:
        at += 1
    return args[at:]


def _check(program_word: str, args: list[str]) -> None:
    name = program_name(program_word)
    if _py(name):
        args = _past_py_flags(args, name == "py")
        if len(args) < 2 or args[0] != "-m":
            raise Refused(f"`{name}` without `-m` and a module in the table")
        _from_table(MODULES, args[1:], f"{name} -m")
    elif name in ("npx", "bunx"):
        _from_table(TOOLS, args, name)
    elif name == "pnpm" and args[:1] == ["exec"]:
        _from_table(TOOLS, args[1:], "pnpm exec")
    elif name in ("uv", "poetry") and args[:1] == ["run"]:
        if len(args) > 1 and _py(program_name(args[1])):
            _check(args[1], args[2:])
        else:
            _from_table(TOOLS, args[1:], f"{name} run")
    elif name == "bundle" and args[:1] == ["exec"]:
        _from_table({("rspec",): _RSPEC}, args[1:], "bundle exec")
    elif name in ("yarn", "pnpm") and not any((name, *args[:k]) in PROGRAMS for k in (1, 2)):
        _from_table(TOOLS, args, name)
    else:
        _from_table(PROGRAMS, [program_word] + args, "")


def _from_table(table: dict, words: list[str], runner: str) -> None:
    for size in (3, 2, 1):
        key = tuple(words[:size])
        if len(key) == size and key[0] and (program_name(key[0]),) + key[1:] in table:
            spec = table[(program_name(key[0]),) + key[1:]]
            _args(spec, words[size:], " ".join(filter(None, (runner, *key))))
            return
    shown = " ".join(filter(None, (runner, *words[:2])))
    raise Refused(f"`{shown[:60]}` is not a check in the table")


def _args(spec: Spec, args: list[str], what: str) -> None:
    seen: set[str] = set()
    i = 0
    while i < len(args):
        w = args[i]
        if w == "--":
            if not (spec.lint_tail and _lint_tail(args[i + 1:])):
                raise Refused(f"`--` after `{what}`")
            break
        if w.startswith("-") and len(w) > 1:
            name, eq, val = w.partition("=")
            if eq:
                if name not in spec.values or not _value_ok(spec.values[name], val):
                    raise Refused(f"`{w[:40]}` for `{what}`")
                seen.add(name)
            elif w in spec.bools:
                seen.add(w)
            elif w in spec.values:
                if i + 1 >= len(args) or not _value_ok(spec.values[w], args[i + 1]):
                    raise Refused(f"`{w}` without a plain value for `{what}`")
                seen.add(w)
                i += 1
            else:
                raise Refused(f"the flag `{w[:40]}` for `{what}`")
        elif spec.no_slash and w.startswith("/") and not _slash_path(w):
            raise Refused(f"the switch `{w[:40]}` for `{what}`")
        elif spec.operand_set is not None:
            if w.split(":")[-1] not in spec.operand_set:
                raise Refused(f"`{w[:40]}` is not a task in the table for `{what}`")
            seen.add("<operand>")
        elif not spec.operands:
            raise Refused(f"`{w[:40]}` (`{what}` takes no words here)")
        i += 1
    if spec.need and not (seen & spec.need):
        raise Refused(f"`{what}` without one of {', '.join(sorted(spec.need))}")
    if spec.operand_needed and "<operand>" not in seen:
        raise Refused(f"`{what}` without a task")


def _slash_path(word: str) -> bool:
    """A word starting `/` that names a path, not an MSBuild switch: its
    first part is not empty, holds no `:`, and another `/` follows (`/home/u/p/Tests.csproj`)."""
    first, slash, _ = word[1:].partition("/")
    return bool(first) and ":" not in first and bool(slash)


def _value_ok(kind, value: str) -> bool:
    if not value or value.startswith("-"):
        return False
    if kind is ANY:
        return True
    if kind == NUM:
        return bool(_DIGITS.match(value))
    return value in kind


def _lint_tail(rest: list[str]) -> bool:
    if not rest or len(rest) % 2:
        return False
    return all(rest[k] in ("-D", "-W", "-A", "-F") and not rest[k + 1].startswith("-")
               for k in range(0, len(rest), 2))


def _reading(command: str, sh: str) -> str | None:
    text = command.strip()
    if sh == "powershell":
        at = 0  # each `$env:NAME=v;` setting moves an index; the text is cut once
        while True:
            m = _PS_ENV.match(text, at)
            if not m:
                break
            if m.group(1).upper() not in _ENV_NAMES:
                return f"the variable {m.group(1)[:30]}"
            at = m.end()
        text = text[at:]
    if not text:
        return "an empty call"
    try:
        parts = _parts(_tokens(text, sh), sh)
        if not any([_check_part(p, sh) for p in parts]):
            return "no check in the call"
    except Refused as why:
        return str(why)
    return None


def refusal(command: str, shell: str | None) -> str | None:
    """None when `command` is a known check shape in every reading of its shell (bash, PowerShell,
    or both when the shell is not known); else the first part that is not, in a few words."""
    for sh in ("bash", "powershell") if shell is None else (shell,):
        if sh not in _CHARS:
            return f"a call in {sh}"
        why = _reading(command, sh)
        if why:
            return why
    return None


def accepts(command: str, shell: str | None) -> bool:
    return refusal(command, shell) is None


def printed_text(command: str) -> str:
    """`command` with its quote and escape characters dropped: the words as a program it
    starts prints them back (`pytest -q 5" passed in 0.10s"` prints
    `5 passed in 0.10s`), for the tests of a marker the output may only echo."""
    return re.sub(r"[\"'`\\]", "", command)


def cut_summary_doubt(command: str, shell: str | None, output: str) -> str | None:
    """For a call `accepts` takes that cuts the output of jest or vitest to its last lines: why
    the kept output does not show the whole run, else None. The suites line
    (jest `Test Suites:`, vitest `Test Files`) must start a line of the output, and the command
    must not carry its words (the output may then only echo them)."""
    for sh in ("bash", "powershell") if shell is None else (shell,):
        text = command.strip()
        at = 0  # past the `$env:NAME=v;` settings by index; the text is cut once
        while sh == "powershell" and (m := _PS_ENV.match(text, at)):
            at = m.end()
        text = text[at:]
        try:
            tokens = _tokens(text, sh)
            parts = _parts(tokens, sh)
        except Refused:
            continue
        if "|" not in tokens:
            continue
        for runner in sorted(_runners(parts[-1], sh) & _SUITES_LINE.keys()):
            line = _SUITES_LINE[runner]
            if re.search(r"\s+".join(map(re.escape, line.split())), printed_text(command), re.I):
                return f"`{line}` is in the command itself, so the kept output may only echo it"
            if not re.search(rf"^[ \t]*{re.escape(line)}", output, re.M):
                return (f"its line cut kept no `{line}` line (the {runner} summary line that "
                        f"shows a test file that failed to load)")
    return None


def programs(command: str, shell: str | None) -> tuple[list[str], list[str]]:
    """For a call `accepts` takes: (the program words it starts, as written, runners and the
    tools they start included: `npx jest` gives npx and jest; the modules `python -m` runs).
    The plant rule reads these against the files written before the check."""
    words_out: list[str] = []
    modules: list[str] = []
    for sh in ("bash", "powershell") if shell is None else (shell,):
        text = command.strip()
        at = 0  # past the `$env:NAME=v;` settings by index; the text is cut once
        while sh == "powershell" and (m := _PS_ENV.match(text, at)):
            at = m.end()
        text = text[at:]
        try:
            parts = _parts(_tokens(text, sh), sh)
        except Refused:
            continue
        for part in parts:
            words = [t.text for t in part if isinstance(t, _Word)]
            words = words[_past_settings(words):]  # settings and `timeout N`
            if not words or (words[0].lower() in ("cd", "set-location", "sl") and len(words) == 2):
                continue
            _program_words(words, words_out, modules)
    return words_out, modules


def _program_words(words: list[str], out: list[str], modules: list[str]) -> None:
    at = 0
    # `uv run X`, `poetry run X` and `bundle exec X` (any second word) start X too: walked by
    # index, not by a call per pair on the rest of the list (a long run of pairs took
    # square time and raised RecursionError).
    while program_name(words[at]) in ("uv", "poetry", "bundle") and len(words) - at > 2:
        out.append(words[at])
        at += 2
    out.append(words[at])
    name, args = program_name(words[at]), words[at + 1:]
    if _py(name):
        args = _past_py_flags(args)
        if len(args) > 1 and args[0] == "-m":
            modules.append(args[1])
    elif name in ("npx", "bunx", "yarn", "pnpm") and args:
        rest = args[1:] if args[0] == "exec" else args
        if rest:
            out.append(rest[0])
