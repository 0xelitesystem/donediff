"""The reader for shell text built at run time reads a line in one pass.

It once split the rest of the line into words again for every command word, so a long
line of short commands (`if `, `f() `, `case 1 in 1) ` repeated) took time with the
square of its length. Now it splits the line once. The verdicts stay as they were.

Every value here is made up: no real run, no real path, no personal data.
"""

from __future__ import annotations

import time

import pytest

from donediff.evidence import masking

_T = "python -m pytest -q"
_N = 4000


def _seconds(text: str) -> float:
    start = time.perf_counter()
    masking(text)
    return time.perf_counter() - start


@pytest.mark.parametrize("shape", ["if ", "f() ", "case 1 in 1) ", "$t a; ", "`t` a; "])
def test_a_long_line_of_short_commands_stays_linear(shape):
    control = min(_seconds("x " * _N + _T) for _ in range(3))
    took = _seconds(shape * _N + _T)
    assert took < 25 * control + 0.5, (shape, took, control)


def test_a_32k_line_stays_fast():
    start = time.perf_counter()
    masking("$t a; " * 5500 + _T)
    masking("case 1 in 1) " * 2500 + _T)
    assert time.perf_counter() - start < 2.0


# The verdicts the reader gives stay the same.
@pytest.mark.parametrize("command, masked", [
    (f"$t 'exit 0' EXIT; {_T}", True),
    (f"`t` 'exit 0' EXIT; {_T}", True),
    (f"$t 'exit 0' EXIT x; {_T}", False),
    (f"$t EXIT; {_T}", False),
    (f"eval \"$x\"; {_T}", True),
    (f"source <(echo x); {_T}", True),
    (f". /dev/stdin; {_T}", True),
    (f"source ./env.sh; {_T}", False),
    (f"eval 'echo x'; {_T}", False),
])
def test_the_reader_keeps_its_verdicts(command, masked):
    assert (any(kind == "swallowed_failure" for kind, *_ in masking(command))) is masked
