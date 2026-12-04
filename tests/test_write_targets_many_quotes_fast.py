"""Reading write targets stays fast on a call with many quotes (0.5.1).

For each quoted span the reader checks whether a redirect or an output flag stands
right before it (a quoted target is kept). It looked at the whole text before
every span, so the time grew with the square of the number of quotes (80,000 `'`
took minutes). It now looks only at a short stretch before the span, after the
spaces and tabs right before it. Quoted targets are still found.

Every value here is made up: no real run, no real path, no personal data.
"""

from __future__ import annotations

import time

import pytest

from donediff import verify


@pytest.mark.parametrize("text", [
    "echo " + "'" * 80000,
    "echo " + "'a' " * 10000,
    "[IO.File]::WriteAllText(" + "'" * 20000,
    "echo x >" + " " * 20000 + "'" * 20000,
], ids=["quotes-80k", "spans-10k", "io-file-20k", "spaces-then-quotes"])
def test_many_quotes_stay_fast(text):
    start = time.perf_counter()
    verify._shell_write_paths(text)
    assert time.perf_counter() - start < 1.0


@pytest.mark.parametrize("command, target", [
    ("echo x > 'src/app.py'", "src/app.py"),
    ("echo x >   \"src/b.py\"", "src/b.py"),
    ("echo x\t>>\t'log.txt'", "log.txt"),
    ("curl -o 'out.bin' http://example.invalid/x", "out.bin"),
    ("Write-Output x | Out-File -FilePath 'src/app.py'", "src/app.py"),
    ("Set-Content -Path 'src/app.py' -Value 1", "src/app.py"),
    ("echo x | tee -a 'log.txt'", "log.txt"),
])
def test_quoted_targets_are_still_found(command, target):
    assert target in verify._shell_write_paths(command)


def test_quoted_text_away_from_a_redirect_stays_text():
    assert verify._shell_write_paths("echo 'a > b.py' 'x'") == []
