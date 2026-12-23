"""What names hold, and what a pattern may match, is read in linear time.

A name keeps a text of bounded length, so a chain of assignments that doubles it each time (`b=$a$a;
a=$b$b`) takes the time of its own letters, not of the text it would spell: 24 of them took minutes
before. A pattern with many open brackets, a value of many folders and a star in front of a long word
took time with the square of their length, and so did a call that removes many files in git's own
folder: the whole call was read again for each of them.

The timing tests run one whole audit per shape at one and two times the input, every reader cache
emptied before each run, the best of three at each size. Linear work takes about 2 times as long,
square work about 4 times; the bound is 2.2. A try over it is taken again, up to three times.

Every value here is made up; nothing named in a session is started."""
from __future__ import annotations

import pytest

from conftest import clear_reader_caches
from donediff import cli
from test_filled_places_linear import BOUND, _audit_time, _session
from test_place_named_once_filled_in import GS, H, OK, PGS, PSOK, V100, ps, reading, sh, then


def doubled(k, first=".git/x"):
    """A name and its twin, each given the other one twice over, `k` times."""
    return f"a={first}" + "".join(f";{'ba'[i % 2]}=${'ab'[i % 2]}${'ab'[i % 2]}" for i in range(k))


@pytest.mark.parametrize("k", [16, 32, 64])
def test_a_text_doubled_by_each_assignment_is_read_and_ends(tmp_path, k):
    """At 6 letters doubled 64 times the text itself would not fit in any memory."""
    assert reading(tmp_path, then(doubled(k))) == V100
    assert reading(tmp_path, then(f'{doubled(k)}; cp {H} "${"ab"[k % 2]}/"'))[0] == "STALE"
    assert reading(tmp_path, then(f'{doubled(k, "xy")}; ls "${"ab"[k % 2]}/"')) == V100


# (what it is, the size of one time the input, the calls of a size)
SHAPES = [
    ("assignments that double a text", 400, lambda n: sh(doubled(n))),
    ("a value of many control folders and a name", 3000, lambda n: sh("h=" + ".git/" * n + "$x")),
    ("a value of many control folders in quotes", 3000, lambda n: sh('h="' + ".git/a " * n + '$x"')),
    ("a star, a bracket and a long word", 12000, lambda n: sh("grep -E 'a*(" + "d" * n + "' a.txt")),
    # past the processor's cache: between 3,000 and 24,000 brackets twice the input takes up to 2.5 times as long, above that 2.0
    ("open brackets", 48000, lambda n: sh("cp tools/x ." + "[" * n)),
    ("open brackets before a class by name", 48000, lambda n: sh("cp tools/x ." + "[" * n + "[:a:]")),
    ("many uses of one long value", 3000, lambda n: sh("a=" + "b/" * 140 + "; ls " + "$a " * n)),
    ("many tests that never close", 3000, lambda n: sh("cp tools/x " + "[[ a " * n)),
    ("many names given and stepped into", 500,
     lambda n: sh("; ".join(f'D{i}=/srv/a{i}; cd "$D{i}"' for i in range(n)))),
    ("many names given first", 1500, lambda n: sh("".join(f"D{i}=/srv/a{i}; " for i in range(n)) + 'cd "$D0"')),
    ("many steps by one name", 900, lambda n: sh("D=/srv/a; " + 'cd "$D" && ls; ' * n)),
    ("many substitutions beside the folder", 1500, lambda n: sh("du -sh .git " + "$(echo a) " * n)),
    ("many words that leave it out", 2500, lambda n: sh("rsync -a " + "--exclude .git " * n + "src/ out/")),
    ("a sed script of slashes", 8000, lambda n: sh("sed 's" + "/" * n + "' .git/x")),
    ("many steps by one name under PowerShell", 900, lambda n: ps("$d = 'C:\\a'; " + "Set-Location $d; " * n)),
    ("many removals in the folder", 120, lambda n: sh("; ".join(f"rm -f .git/a{i}" for i in range(n)))),
    ("many removals in the folder under PowerShell", 120,
     lambda n: ps("; ".join(f"Remove-Item .git\\a{i}" for i in range(n)))),
]


@pytest.mark.parametrize("name,size,call", SHAPES, ids=[s[0] for s in SHAPES])
def test_twice_the_input_takes_about_twice_the_time(tmp_path, name, size, call):
    rest = [PSOK, PGS] if call(1)[0] == "PowerShell" else [OK, GS]
    one = _session(tmp_path, [call(size), *rest], "one")
    two = _session(tmp_path, [call(2 * size), *rest], "two")
    clear_reader_caches()
    assert len(cli.run_audit(one, check_disk=False, agent="claude-code").findings) == 1
    ratio = float("inf")
    for _ in range(3):
        ratio = min(ratio, _audit_time(two) / _audit_time(one))
        if ratio < BOUND:
            break
    assert ratio < BOUND, f"two times the input took {ratio:.2f} times as long"
