"""What an earlier call names, runs in a loop or gives a name in its code is read in linear time.

The timing tests run one whole audit per shape at one and two times the input, every reader cache
emptied before each run, the best of three at each size. Linear work takes about 2 times as long,
square work about 4 times; the bound is 2.2. A try over it is taken again, up to three times.

Every value here is made up; nothing named in a session is started."""
from __future__ import annotations

import pytest

from conftest import clear_reader_caches
from donediff import cli
from test_filled_places_linear import BOUND, _audit_time, _session
from test_place_named_once_filled_in import PASS, ps, sh

MOK = sh("python -m pytest -q", PASS)
WRITE = "p = 'src/a.py'\nopen(p, 'w').write('x')\n"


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
