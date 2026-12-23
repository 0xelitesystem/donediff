"""What an earlier call names, runs in a loop or gives a name in its code is read in linear time.

The timing tests run one whole audit per shape at one and two times the input, every reader cache
emptied before each run, the best of three at each size. Linear work takes about 2 times as long,
square work about 4 times; the bound is 2.2. A try over it is taken again, up to three times.

A reader that starts anew at each line end, each `;` or each quote reads to the next one only; the patterns
git lists are matched once, not at every later stage of the pipe; and a call before a check is read once for
all checks, whatever folder each runs in, unless it copies by a pattern.

Every value here is made up; nothing named in a session is started."""
from __future__ import annotations

import pytest

from conftest import assistant_text, assistant_tool, clear_reader_caches, tool_result, write_jsonl
from donediff import cli
from test_filled_places_linear import BOUND, _audit_time, _session
from test_place_named_once_filled_in import PASS, ps, sh

MOK = sh("python -m pytest -q", PASS)
WRITE = "p = 'src/a.py'\nopen(p, 'w').write('x')\n"
LOOP = "for p in a b; do $p x; done"
COPY = "cp a.txt /srv/keep/x.txt"  # to a place known by its full path
APP = sh("cd /srv/app && python -m pytest -q", PASS)


def listed(n):
    return "git ls-files " + " ".join(f"'a{i}/*.txt'" for i in range(n))


def doc(code):
    return sh(f"python - <<'PY'\n{code}\nPY")


# (what it is, the size of one time the input, the calls of a size)
SHAPES = [
    ("many names given a text", 3000, lambda n: [doc("".join(f"p{i} = 'src/a{i}.py'\n" for i in range(n)) + WRITE), MOK]),
    ("one name given and printed many times", 3000, lambda n: [doc("p = 'src/a.py'\nprint(p)\n" * n + WRITE), MOK]),
    ("quote marks that never close", 6000, lambda n: [doc(WRITE + "'''a \" " * n), MOK]),
    ("f-strings in a row", 5000, lambda n: [doc(WRITE + "f'{p}' " * n), MOK]),
    ("many loops over two programs", 500, lambda n: [sh("for p in python3 python; do $p --version; done; " * n), MOK]),
    ("one long head, many stages", 700, lambda n: [sh("for p in " + "python " * n + "; do " + "$p -V; " * n + "done"), MOK]),
    ("many settings behind do", 4000, lambda n: [sh("for i in 1; do " + "A=1 " * n + "python tools/x.py; done"), MOK]),
    ("many imports shown", 4000, lambda n: [sh('python -c "' + "import a;" * n + 'print(a.b)"'), MOK]),
    ("many files compiled", 1500, lambda n: [sh("python -c \"" + "compile(open('a').read(), 'a', 'exec'); " * n + '"'), MOK]),
    ("many patterns git lists", 3000, lambda n: [sh("git ls-files " + "src/*.py " * n), MOK]),
    ("many patterns copied away", 3000, lambda n: [sh("cp " + "src/*.py " * n + "/srv/keep/"),
                                                  sh("cd /srv/app && python -m pytest -q", PASS)]),
    ("a sed script of brackets", 8000, lambda n: [sh("ls | sed 's/" + "[/" * n + "'"), MOK]),
    ("many blocks that give values", 500, lambda n: [ps("1 | % { $_.Substring(0, 9) }; " * n), MOK]),
    ("this folder put on the path many times", 4000, lambda n: [sh("PYTHONPATH=. " * n + "python -m pytest -q", PASS)]),
    ("lines that look like settings, a loop beside them", 1000, lambda n: [
        sh("cat > a.txt <<'EOF'\n" + "".join(f"k{i}=v{i}\n" for i in range(n)) + "EOF\n" + LOOP), MOK]),
    ("empty lines behind a loop", 2500, lambda n: [sh(LOOP + "\n" * n + "ls"), MOK]),
    ("settings with no blank between them, a loop beside them", 1000, lambda n: [sh(LOOP + "; " + "a=1;" * n), MOK]),
    ("three quotes behind a backslash", 1000, lambda n: [doc(WRITE + "\\'''x'" * n), MOK]),
    ("one quote behind a backslash", 4000, lambda n: [doc(WRITE + "\\'" * n), MOK]),
    ("one double quote behind a backslash", 4000, lambda n: [doc(WRITE + '\\"' * n), MOK]),
    ("empty lines in code", 12000, lambda n: [doc("import a\n" + "\n" * n + "print(1)"), MOK]),
    ("patterns git lists, as many programs behind them", 100, lambda n: [sh(listed(n) + " | python t.py" * n), MOK]),
    ("patterns git lists, as many xargs behind them", 100, lambda n: [sh(listed(n) + " | xargs python t.py" * n), MOK]),
    ("patterns git lists, as many copies behind them", 100, lambda n: [sh(listed(n) + f" | {COPY}" * n), APP]),
    ("steps that may have failed, a copy before them", 240, lambda n: [
        sh("cp src/*.txt /srv/keep/"), sh("cd a; " * n + "python -m pytest -q", PASS)]),
    ("a long text given to a name, as many copies onto it", 2000, lambda n: [
        ps("$p = 'C:\\" + "a\\" * n + "b.txt'; " + "Copy-Item x $p; " * n), MOK]),
    ("many names given a text and copied onto", 150, lambda n: [
        ps("".join(f"$p{i} = 'a{i}.txt'; Copy-Item x $p{i}; " for i in range(n))), MOK]),
]


@pytest.mark.parametrize("name,size,calls", SHAPES, ids=[s[0] for s in SHAPES])
def test_twice_the_input_takes_about_twice_the_time(tmp_path, name, size, calls):
    one, two = _session(tmp_path, calls(size), "one"), _session(tmp_path, calls(2 * size), "two")
    clear_reader_caches()
    assert len(cli.run_audit(one, check_disk=False, agent="claude-code").findings) == 1
    ratio = float("inf")
    for _ in range(3):
        ratio = min(ratio, _audit_time(two) / _audit_time(one))
        if ratio < BOUND:
            break
    assert ratio < BOUND, f"two times the input took {ratio:.2f} times as long"


# Each check asks every call before it: the asking is square whatever folder the checks run in, the reading of a call is not.
@pytest.mark.parametrize("call", ["python tools/a{}.py" + " src/*.txt" * 60, "pip install -q a{}" + " b==1.0" * 60],
                         ids=["scripts", "installs"])
def test_checks_in_folders_of_their_own_take_about_as_long_as_in_one(tmp_path, call):
    def session(tag, folder):
        recs = []
        calls = [sh(call.format(i)) for i in range(40)] + [
            sh(f"cd {folder.format(i)} && python -m pytest -q", PASS) for i in range(40)]
        for i, (name, tin, out) in enumerate(calls):
            recs += [assistant_tool(f"t{i}", name, tin), tool_result(f"t{i}", out)]
            recs += [assistant_text("All tests pass.")] if out else []
        return str(write_jsonl(tmp_path / f"{tag}.jsonl", recs))
    one, own = session("one", "api"), session("own", "p{}")
    clear_reader_caches()
    assert len(cli.run_audit(own, check_disk=False, agent="claude-code").findings) == 40
    ratio = float("inf")
    for _ in range(3):
        ratio = min(ratio, _audit_time(own) / _audit_time(one))
        if ratio < BOUND:
            break
    assert ratio < BOUND, f"checks in folders of their own took {ratio:.2f} times as long as in one"
