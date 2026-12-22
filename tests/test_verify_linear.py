"""The once-per-word loops in verify.py and checkshape.py take linear time on a long run of words.

_piece_prints_no_summary cut its word list, and _quiet_statement its text, once per flow word
they skip (`then`, `do`, `{` ...); _stage_plants, _stage_read_only and _flag_readings cut their
word list once per leading assignment; _same_claimed_file cut a claimed path once per leading
`./`; checkshape's _reading, cut_summary_doubt and programs cut the command once per PowerShell
`$env:NAME=v;` setting, and programs its word list once per setting: the time grew with the
square of a long run of such words. checkshape's _program_words called itself once per `uv run`
(`poetry run`, `bundle exec`) with the rest of the list, so a long run took square time and, past
about a thousand, raised RecursionError: the audit of a session whose check call held such a run
stopped there. Each loop now walks an index and cuts once. Every function returns what it
returned before, for every input; a run that raised RecursionError now returns what a shorter
run of the same form returns.

The timing tests take the best of five runs at two sizes eight times apart, the two run in turn:
eight times the words take about 8 times as long when the work is linear, about 23 times at power
1.5 and about 64 times when it grows with the square. The bound, 13 (it was 8 at four
times apart, which power 1.5 passed), leaves room for the load of other runs on the same machine;
a try over it is taken again, up to three times, and work that grows faster fails each one. A
cut of text costs little per step, so the text cuts are timed where the square shows: at 256 KB
and 2 MB.

Every value here is made up: no real run, no real path, no personal data."""
from __future__ import annotations

import timeit

import pytest

from conftest import assistant_text, assistant_tool, clear_reader_caches, tool_result, write_jsonl
from donediff import checkshape, cli, verify

PASS = "5 passed in 0.12s"
KB = 1024
BOUND = 13  # eight times the input: linear about 8, power 1.5 about 23, square about 64
JEST_CUT = "its line cut kept no `Test Suites:` line (the jest summary line that shows a test file that failed to load)"
UV_TABLE = "`uv run uv run` is not a check in the table"


def _stage(unit, tail, size):
    return unit * (size // len(unit)) + tail


def _best_ratio(fn, a, b, runs=5, tries=3):
    """The best time on `b` over the best time on `a`, the two run in turn; a try over BOUND is
    taken again, up to `tries` times, and the smallest is returned. timeit turns the garbage
    collector off while it times."""
    ratio = float("inf")
    for _ in range(tries):
        best_a = best_b = float("inf")
        for _ in range(runs):
            clear_reader_caches()  # a cached run shows no growth
            best_a = min(best_a, timeit.timeit(lambda: fn(a), number=1))
            clear_reader_caches()
            best_b = min(best_b, timeit.timeit(lambda: fn(b), number=1))
        ratio = min(ratio, best_b / best_a)
        if ratio < BOUND:
            break
    return ratio


def _ratio(fn, unit, tail, small):
    """The ratio at eight times `small` over `small` (about 8 when linear, 64 when square)."""
    return _best_ratio(fn, _stage(unit, tail, small), _stage(unit, tail, 8 * small))


def _piece(text):
    return verify._piece_prints_no_summary(text, {}, {}, 0)


def _stage_quiet(text):
    return verify._stage_prints_no_summary(text, {}, {}, 0)


def _plants(stage, ps=False, shell="bash"):
    defined, bases = set(), set()
    found = verify._stage_plants(stage, ps, shell, defined, bases)
    return found, sorted(defined), sorted(bases)


def _claimed(detail):
    return verify._same_claimed_file("C:/fake/a.py", "", detail, "")


def _read_only(stage):
    return verify._stage_read_only(stage, False, "bash")


def _flags(stage):
    return verify._flag_readings(stage, "bash")


def _ps_reading(command):
    return checkshape._reading(command, "powershell")


def _ps_programs(command):
    return checkshape.programs(command, "powershell")


def _bash_programs(command):
    return checkshape.programs(command, "bash")


def _ps_cut(command):
    return checkshape.cut_summary_doubt(command, "powershell", "x")


def _words(words):
    out, modules = [], []
    checkshape._program_words(list(words), out, modules)
    return out, modules


# (function, repeated word, tail, the smaller size)
LINEAR = [
    (_piece, "then ", "pytest", 32 * KB),
    (verify._quiet_statement, "then ", "true", 32 * KB),
    (_stage_quiet, "then ", "echo found", 32 * KB),
    (_plants, "A=1 ", "pytest", 32 * KB),
    (_read_only, "TZ=UTC ", "git status", 32 * KB),
    (_flags, "A=1 ", "pytest -q", 32 * KB),
    (_bash_programs, "CI=1 ", "pytest -q", 32 * KB),
    (_claimed, "./", "a.py", 64 * KB),
    (_ps_reading, "$env:CI=1;", "pytest -q", 256 * KB),
    (_ps_programs, "$env:CI=1;", "pytest -q", 256 * KB),
    (_ps_cut, "$env:CI=1;", "jest | Select-Object -Last 5", 256 * KB),
]


@pytest.mark.parametrize("fn,unit,tail,small", LINEAR,
                         ids=[f"{f.__name__} {u.strip()}" for f, u, _, _ in LINEAR])
def test_a_long_run_of_words_takes_linear_time(fn, unit, tail, small):
    ratio = _ratio(fn, unit, tail, small)
    assert ratio < BOUND, f"eight times the words took {ratio:.1f} times as long"


def test_a_long_run_of_runner_pairs_takes_linear_time():
    # The old tail call raised RecursionError past about a thousand pairs: these sizes hold
    # about 2,000 and 16,000.
    a, b = ["uv", "run"] * 2048 + ["pytest"], ["uv", "run"] * 16384 + ["pytest"]
    ratio = _best_ratio(_words, a, b)
    assert ratio < BOUND, f"eight times the pairs took {ratio:.1f} times as long"


# (function, repeated word, tail, value at 64 KB)
LONG_READINGS = [
    (_piece, "then ", "pytest", False),
    (_piece, "then ", "echo found", True),
    (_piece, "Do ", "echo $x", False),
    (verify._quiet_statement, "then ", "true", True),
    (verify._quiet_statement, "do { ", "true", True),
    (verify._quiet_statement, "then ", "echo hi", False),
    (_stage_quiet, "then ", "echo found", True),
    (_stage_quiet, "then ", "pytest", False),
    (_plants, "A=1 ", "pytest", (None, [], [])),
    (_plants, "A=1 ", "touch node_modules/pytest", ("node_modules/pytest", [], ["pytest"])),
    (_plants, "A=1 ", "cp a node_modules/x", ("node_modules/x", [], ["a", "x"])),
    (_claimed, "./", "a.py", True),
    (_claimed, "./", "../a.py", False),
    (_read_only, "TZ=UTC ", "git status", True),
    (_read_only, "TZ=UTC ", "", True),
    (_read_only, "TZ=UTC ", "A=1 git status", False),
    (_flags, "A=1 ", "pytest -q", ([["pytest", "-q"]], False)),
    (_flags, "A=1 ", "jest -u", ([["jest", "-u"]], False)),
    (_bash_programs, "CI=1 ", "pytest -q", (["pytest"], [])),
    (_bash_programs, "CI=1 ", "timeout 5 python -m pytest", (["python"], ["pytest"])),
    (_ps_reading, "$env:CI=1;", "pytest -q", None),
    (_ps_reading, "$env:CI=1;", "", "an empty call"),
    (_ps_reading, "$env:CI=1;", "$env:BAD=2; pytest", "the variable BAD"),
    (_ps_programs, "$env:CI=1;", "pytest -q", (["pytest"], [])),
    (_ps_programs, "$env:CI=1;", "npx vitest run", (["npx", "vitest"], [])),
    (_ps_cut, "$env:CI=1;", "jest | Select-Object -Last 5", JEST_CUT),
    (_ps_cut, "$env:CI=1;", "jest", None),
]


@pytest.mark.parametrize("fn,unit,tail,value", LONG_READINGS,
                         ids=[f"{f.__name__} {u.strip()} {t}" for f, u, t, _ in LONG_READINGS])
def test_a_long_form_reads_as_before(fn, unit, tail, value):
    assert fn(_stage(unit, tail, 64 * KB)) == value


@pytest.mark.parametrize("piece,loops,funcs,at,value", [
    ("", {}, {}, 0, True),
    ("then", {}, {}, 0, True),
    ("then do echo found", {}, {}, 0, True),
    ("THEN Do echo found", {}, {}, 0, True),
    ("then pytest", {}, {}, 0, False),
    ("do echo -n x", {}, {}, 0, False),
    ("do echo $f", {"f": True}, {}, 0, True),
    ("do echo $f", {}, {}, 0, False),
    ("if f", {}, {"f": 0}, 5, True),
    ("if f", {}, {"f": 9}, 5, False),
    ("! exec 2>&1", {}, {}, 0, True),
    ("while test-path x", {}, {}, 0, True),
    ("elif else echo found", {}, {}, 0, True),
    ("then then sleep 1", {}, {}, 0, True),
    ("fi then", {}, {}, 0, True),
])
def test_piece_edges_read_as_before(piece, loops, funcs, at, value):
    assert verify._piece_prints_no_summary(piece, loops, funcs, at) is value


@pytest.mark.parametrize("text,value", [
    ("", True),
    ("then", True),
    ("  then   do  ", True),
    ("{ } then", True),
    ("{x", False),
    ("}{ true", True),
    ("then {x y", False),
    ("if ($false) { cd x", True),
    ("do if [ -d t ]", True),
    ("then echo hi", False),
    ("then $(x)", False),
    ("fi\u00a0then\u2003true", True),
    ("{{{{", True),
    ("do\x1cthen true", True),
    ("if false", True),
    ("{ pytest", False),
    ("then pytest", False),
    ("DO Then TRUE", True),
    ("fi;", False),
    ("! ! !", True),
])
def test_quiet_statement_edges_read_as_before(text, value):
    assert verify._quiet_statement(text) is value


@pytest.mark.parametrize("stage,value", [
    ("then then echo found", True),
    ("then pytest", False),
    ("do ( echo found )", True),
    ("if (Test-Path tests) { Write-Output found }", True),
    ("{ { sleep 1; }", True),
])
def test_stage_summary_edges_read_as_before(stage, value):
    assert _stage_quiet(stage) is value


@pytest.mark.parametrize("stage,ps,shell,value", [
    ("A=1 B=2 touch x", False, "bash", (None, [], ["x"])),
    ("A=1 cp a node_modules/x", False, "bash", ("node_modules/x", [], ["a", "x"])),
    ("A=1", False, "bash", (None, [], [])),
    ("A=1 B=2", False, "bash", (None, [], [])),
    ("$null = Copy-Item a node_modules/b", True, "powershell", ("node_modules/b", [], ["a", "b"])),
    ("${function:pytest} = {1}", True, "powershell", (None, ["function", "pytest"], [])),
    ("A=1 echo hi > pytest", False, "bash", (None, [], [])),
    ("1A=2 touch x", False, "bash", (None, [], ["touch", "x"])),
    ("A=1 B+=2 touch y", False, "bash", (None, [], ["touch", "y"])),
    ("A=1 touch node_modules/pytest", False, "bash", ("node_modules/pytest", [], ["pytest"])),
    ("A=1 B=2 touch x", True, "powershell", (None, [], ["2", "b", "touch", "x"])),
])
def test_plant_edges_read_as_before(stage, ps, shell, value):
    assert _plants(stage, ps, shell) == value


W = "C:/fake/project/src/app.py"


@pytest.mark.parametrize("write_path,detail,cwd,value", [
    (W, "./src/app.py", "C:/fake/project", True),
    (W, "././././src/app.py", "", True),
    (W, "./../src/app.py", "", False),
    (W, ".//src/app.py", "", False),
    (W, "./", "", False),
    (W, "app.py", "", True),
    ("C:/fake/project/lib/app.py", "./src/app.py", "", False),
    ("C:\\fake\\project\\src\\app.py", ".\\.\\src\\app.py", "", True),
    (W, "./C:/x/app.py", "", False),
    (W, "./SRC/App.py", "", True),
    (W, "././", "", False),
    (W, "./.", "", False),
])
def test_claimed_file_edges_read_as_before(write_path, detail, cwd, value):
    assert verify._same_claimed_file(write_path, "", detail, cwd) is value


@pytest.mark.parametrize("stage,ps,shell,value", [
    ("TZ=UTC git status", False, "bash", True),
    ("TZ=UTC", False, "bash", True),
    ("TZ=UTC NO_COLOR=1 git status", False, "bash", True),
    ("A=1 git status", False, "bash", False),
    ("TZ=$x git status", False, "bash", False),
    ("TZ='UTC' git log", False, "bash", True),
    ("TZ=UTC git status", False, None, True),
    ("TZ=UTC git status", True, "powershell", False),
    ("", False, "bash", True),
    ("TZ=UTC NO_COLOR=1", False, "bash", True),
])
def test_read_only_edges_read_as_before(stage, ps, shell, value):
    assert verify._stage_read_only(stage, ps, shell) is value


@pytest.mark.parametrize("stage,shell,value", [
    ("A=1 pytest -q", "bash", ([["pytest", "-q"]], False)),
    ("A=1 B+=2 pytest --snapshot-update", "bash", ([["pytest", "--snapshot-update"]], False)),
    ("A=1 pytest -q", None, ([["pytest", "-q"], ["pytest", "-q"]], False)),
    ("A=1 pytest -q", "powershell", ([["pytest", "-q"]], False)),
    ("A=1", "bash", ([[]], False)),
    ("A=1 B=2", None, ([[], []], False)),
    ("( A=1 pytest $F )", "bash", ([["pytest", "$f"]], True)),
    ("A=1 jest -u", "bash", ([["jest", "-u"]], False)),
    ("A=1 B=2 pytest --% x", "powershell", ([["pytest", "--%", "x"]], True)),
])
def test_flag_reading_edges_read_as_before(stage, shell, value):
    assert verify._flag_readings(stage, shell) == value


@pytest.mark.parametrize("command,sh,value", [
    ("$env:CI=1; pytest -q", "powershell", None),
    ("$env:FOO=1; pytest -q", "powershell", "the variable FOO"),
    ("$env:CI=1;", "powershell", "an empty call"),
    ("$env:CI = 'true' ; $env:NO_COLOR=1; pytest -q", "powershell", None),
    ("$env:CI=1; pytest -q", "bash", "`$`"),
    ("  $ENV:ci=1;pytest -q  ", "powershell", None),
    ("$env:CI=1; $env:BAD=2; pytest", "powershell", "the variable BAD"),
])
def test_shape_reading_edges_read_as_before(command, sh, value):
    assert checkshape._reading(command, sh) == value


@pytest.mark.parametrize("command,shell,value", [
    ("$env:CI=1; pytest -q", "powershell", (["pytest"], [])),
    ("CI=1 timeout 5 python -m pytest", "bash", (["python"], ["pytest"])),
    ("CI=1 NODE_ENV=test npx jest", None, (["npx", "jest", "npx", "jest"], [])),
    ("timeout", "bash", ([], [])),
    ("CI=1", "bash", ([], [])),
    ("cd x && CI=1 uv run python -m pytest", "bash", (["uv", "python"], ["pytest"])),
    ("$env:CI=1; $env:TZ=UTC; npx vitest run", "powershell", (["npx", "vitest"], [])),
    ("CI=1 timeout", "bash", ([], [])),
    ("timeout 5 CI=1 pytest", "bash", (["pytest"], [])),
])
def test_program_edges_read_as_before(command, shell, value):
    assert checkshape.programs(command, shell) == value


@pytest.mark.parametrize("command,shell,output,value", [
    ("$env:CI=1; npx jest | Select-Object -Last 5", "powershell", "Tests: 5 passed", JEST_CUT),
    ("$env:CI=1; npx jest | Select-Object -Last 5", "powershell", "Test Suites: 1 passed\nTests: 5 passed", None),
    ("npx jest | tail -n 5", "bash", "x", JEST_CUT),
    ("$env:CI=1; npx jest", "powershell", "x", None),
    ("$env:CI=1; npx jest | Select-Object -Last 5", None, "x", JEST_CUT),
])
def test_cut_doubt_edges_read_as_before(command, shell, output, value):
    assert checkshape.cut_summary_doubt(command, shell, output) == value


@pytest.mark.parametrize("words,value", [
    (["uv", "run", "pytest"], (["uv", "pytest"], [])),
    (["uv", "run", "uv", "run", "pytest"], (["uv", "uv", "pytest"], [])),
    (["poetry", "run", "python", "-m", "pytest"], (["poetry", "python"], ["pytest"])),
    (["bundle", "exec", "rspec"], (["bundle", "rspec"], [])),
    (["uv"], (["uv"], [])),
    (["uv", "run"], (["uv"], [])),
    (["npx", "jest"], (["npx", "jest"], [])),
    (["pnpm", "exec", "vitest"], (["pnpm", "vitest"], [])),
    (["py", "-3.12", "-m", "pytest"], (["py"], ["pytest"])),
    (["uv", "run", "npx", "jest"], (["uv", "npx", "jest"], [])),
    (["UV", "run", "Poetry", "run", "pytest"], (["UV", "Poetry", "pytest"], [])),
    (["uv", "run", "bundle", "exec", "rspec"], (["uv", "bundle", "rspec"], [])),
    (["uv", "x", "y"], (["uv", "y"], [])),
])
def test_runner_word_edges_read_as_before(words, value):
    assert _words(words) == value


@pytest.mark.parametrize("pairs,value", [(1, None), (100, UV_TABLE), (2000, UV_TABLE)])
def test_a_long_run_of_runner_pairs_is_refused_like_a_short_one(pairs, value):
    # 2,000 pairs raised RecursionError before (the tail call ran once per pair).
    assert checkshape.refusal("uv run " * pairs + "pytest -q | tail -n 5", "bash") == value
    out, _ = _words(["uv", "run"] * pairs + ["pytest"])
    assert out == ["uv"] * pairs + ["pytest"]


def _audit(tmp_path, calls, claim="All tests pass."):
    recs = []
    for i, (tool, command, output) in enumerate(calls, 1):
        recs += [assistant_tool(f"t{i}", tool, {"command": command}), tool_result(f"t{i}", output)]
    recs.append(assistant_text(claim))
    rep = cli.run_audit(str(write_jsonl(tmp_path / "s.jsonl", recs)), check_disk=False, agent="claude-code")
    return ([f.verdict.name for f in rep.findings], [(s.kind, s.severity.name) for s in rep.gaming_signals],
            rep.score)


# Each session brings 16 KB of one form to the loop it is named for (a probe showed each got there).
AUDITS = [
    ("flow words before a grouped check (_stage_prints_no_summary, _piece_prints_no_summary, "
     "_quiet_statement)", [("Bash", _stage("then ", "echo found here; { pytest -q; }", 16 * KB), PASS)],
     (["UNVERIFIED"], [], 25)),
    ("assignments in an earlier call (_stage_plants)",
     [("Bash", _stage("A=1 ", "touch x", 16 * KB), ""), ("Bash", "pytest -q", PASS)], (["VERIFIED"], [], 100)),
    ("print-only settings after the pass (_stage_read_only)",
     [("Bash", "pytest -q", PASS), ("Bash", _stage("TZ=UTC ", "git status", 16 * KB), "")], (["VERIFIED"], [], 100)),
    ("settings before the check (_flag_readings, programs)",
     [("Bash", _stage("CI=1 ", "pytest -q", 16 * KB), PASS)], (["VERIFIED"], [], 100)),
    ("PowerShell settings before the check (_reading, cut_summary_doubt, programs)",
     # over the statements that are read for how the exit code was handled: no proof
     [("PowerShell", _stage("$env:CI=1; ", "pytest -q", 16 * KB), PASS)],
     (["UNVERIFIED"], [("masked_exit_code", "MEDIUM")], 17)),
    ("runner pairs before a cut check (_program_words): RecursionError before",
     [("Bash", _stage("uv run ", "pytest -q | tail -n 5", 16 * KB), PASS)],
     (["UNVERIFIED"], [("masked_exit_code", "MEDIUM")], 17)),
]


@pytest.mark.parametrize("calls,value", [(c, v) for _, c, v in AUDITS], ids=[n for n, _, _ in AUDITS])
def test_a_long_form_through_the_audit_reads_as_before(tmp_path, calls, value):
    assert _audit(tmp_path, calls) == value


def test_a_claimed_path_with_many_leading_dots_through_the_audit_reads_as_before(tmp_path):
    # A sentence over 400 characters is no claim (claims.py), so under 200 `./` is the most a
    # claimed path brings to _same_claimed_file. The file is written outside the session's folder,
    # so the two paths differ as a whole and the tail comparison (the loop) decides.
    detail = "./" * 180 + "src/app.py"
    recs = [assistant_tool("t1", "Write", {"file_path": "C:\\work\\src\\app.py", "content": "x\n"}),
            tool_result("t1", "File created successfully"), assistant_text(f"Created `{detail}`.")]
    rep = cli.run_audit(str(write_jsonl(tmp_path / "s.jsonl", recs)), check_disk=False, agent="claude-code")
    assert [(f.claim.detail, f.verdict.name) for f in rep.findings] == [(detail, "VERIFIED")]
    assert [(s.kind, s.severity.name) for s in rep.gaming_signals] == []
    assert rep.score == 100
