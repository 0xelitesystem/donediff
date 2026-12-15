"""links_spliced takes linear time on a long path.

links_spliced walks a path one part at a time, and each step made the next Path with
`current / part`. A Path built by joins keeps every part it came from and joins them all again
each time a disk call reads its text, so the time grew faster than the square of the part count:
a 4 KB path under a real folder took 1.3 s and a 16 KB path 27 s, and every disk or git check of
a transcript path goes through it. The walk now keeps its text and joins only the new part. It
returns the same Path (or None) and makes the same disk calls (islink, is_junction, readlink) on
the same paths in the same order as before, with `junctions` False and True.

The timing test runs links_spliced on a made-up disk: islink and is_junction read the path's text,
as a real disk call does, and find no link, so the disk's own time is left out. It takes the best
of seven runs at 1 KB and at 8 KB, the two sizes in turn: eight times the parts take about 8
times as long when each step joins one part, about 23 times at power 1.5, and 64 times or more
when each step joins every part before it. The bound, 13 (round 25: it was 8 at four times apart,
which power 1.5 passed), leaves room for the load of other runs on the same machine; a try over
it is taken again, up to three times, and a walk that grows faster fails each one.

Every value here is made up: no real run, no personal data."""
from __future__ import annotations

import os
import timeit
from pathlib import Path

import pytest

from donediff import shell

KB = 1024
BOUND = 13  # eight times the input: linear about 8, power 1.5 about 23, square about 64
JUNCTIONS = [False, True]
windows_only = pytest.mark.skipif(os.name != "nt", reason="junctions and \\\\?\\ paths are Windows features")


class MadeUpDisk:
    """islink, is_junction and readlink answered from tables, each call kept as (function, the
    path's text). A real disk call reads the path's text first: so does each of these. A link
    whose target is None cannot be read."""

    def __init__(self, monkeypatch, links=None, junction_links=None):
        self.links = {os.path.normcase(k): v for k, v in (links or {}).items()}
        self.junction_links = {os.path.normcase(k): v for k, v in (junction_links or {}).items()}
        self.calls = []
        monkeypatch.setattr(shell.os.path, "islink", self.islink)
        monkeypatch.setattr(shell.os, "readlink", self.readlink)
        monkeypatch.setattr(shell, "is_junction", self.is_junction)

    def _seen(self, name, path):
        text = os.fspath(path)
        self.calls.append((name, text))
        return os.path.normcase(text)

    def islink(self, path):
        return self._seen("islink", path) in self.links

    def is_junction(self, path):
        return self._seen("is_junction", path) in self.junction_links

    def readlink(self, path):
        key = self._seen("readlink", path)
        target = self.links.get(key, self.junction_links.get(key))
        if target is None:
            raise OSError("the link cannot be read")
        return target


def _no_link_calls(path, junctions):
    """The calls the walk makes on each part of `path` below its anchor when none is a link."""
    parts = Path(os.path.abspath(path)).parts
    calls = []
    for i in range(2, len(parts) + 1):
        text = str(Path(*parts[:i]))
        calls.append(("islink", text))
        if junctions:
            calls.append(("is_junction", text))
    return calls


@pytest.mark.parametrize("junctions", JUNCTIONS)
def test_one_link_is_spliced_with_the_same_calls(tmp_path, monkeypatch, junctions):
    link, target = tmp_path / "l", tmp_path / "t"
    disk = MadeUpDisk(monkeypatch, links={str(link): str(target)})
    assert str(shell.links_spliced(link / "x", junctions=junctions)) == str(target / "x")
    # Every part down to the link, the link and its target, then the target's path from the
    # anchor again.
    assert disk.calls == (_no_link_calls(tmp_path, junctions)
                          + [("islink", str(link)), ("readlink", str(link))]
                          + _no_link_calls(target / "x", junctions))


@pytest.mark.parametrize("junctions", JUNCTIONS)
def test_a_relative_target_with_dot_dot(tmp_path, monkeypatch, junctions):
    link = tmp_path / "m" / "l"
    MadeUpDisk(monkeypatch, links={str(link): os.path.join("..", "t")})
    assert str(shell.links_spliced(link / "x", junctions=junctions)) == str(tmp_path / "t" / "x")


@pytest.mark.parametrize("junctions", JUNCTIONS)
def test_a_chain_of_links(tmp_path, monkeypatch, junctions):
    first, second = tmp_path / "l1", tmp_path / "l2"
    disk = MadeUpDisk(monkeypatch, links={str(first): str(second), str(second): "t"})
    assert str(shell.links_spliced(first / "x", junctions=junctions)) == str(tmp_path / "t" / "x")
    assert [c for c in disk.calls if c[0] == "readlink"] == [("readlink", str(first)),
                                                             ("readlink", str(second))]


@pytest.mark.parametrize("junctions", JUNCTIONS)
def test_a_loop_stops_after_the_most_hops(tmp_path, monkeypatch, junctions):
    link = tmp_path / "l"
    disk = MadeUpDisk(monkeypatch, links={str(link): "l"})
    assert shell.links_spliced(link / "x", junctions=junctions) is None
    assert disk.calls.count(("readlink", str(link))) == shell.MAX_LINK_HOPS + 1


@pytest.mark.parametrize("junctions", JUNCTIONS)
@pytest.mark.parametrize("target", ["//host/share/x", None])
def test_a_remote_or_unreadable_target_gives_none_with_no_call_past_it(tmp_path, monkeypatch,
                                                                       junctions, target):
    link = tmp_path / "l"
    disk = MadeUpDisk(monkeypatch, links={str(link): target})
    assert shell.links_spliced(link / "x", junctions=junctions) is None
    assert disk.calls[-1] == ("readlink", str(link))


@pytest.mark.parametrize("junctions", JUNCTIONS)
def test_a_junction_counts_only_with_junctions(tmp_path, monkeypatch, junctions):
    link, target = tmp_path / "j", tmp_path / "t"
    MadeUpDisk(monkeypatch, junction_links={str(link): str(target)})
    got = shell.links_spliced(link / "x", junctions=junctions)
    assert str(got) == str((target if junctions else link) / "x")


@windows_only
@pytest.mark.parametrize("junctions", JUNCTIONS)
@pytest.mark.parametrize("form,local", [("\\\\?\\", True), ("\\??\\", True),
                                        ("\\\\?\\UNC\\host\\share\\x", False),
                                        ("\\\\host\\share", False), ("\\??\\UNC\\host\\share", False)])
def test_windows_target_forms(tmp_path, monkeypatch, junctions, form, local):
    link, target = tmp_path / "l", tmp_path / "t"
    MadeUpDisk(monkeypatch, links={str(link): form + str(target) if local else form})
    got = shell.links_spliced(link / "x", junctions=junctions)
    assert (None if got is None else str(got)) == (str(target / "x") if local else None)


@windows_only
@pytest.mark.parametrize("junctions", JUNCTIONS)
def test_a_verbatim_path_keeps_its_form(tmp_path, monkeypatch, junctions):
    # The walk starts at the \\?\C:\ anchor and keeps it; os.path.abspath takes the `..` off.
    MadeUpDisk(monkeypatch)
    got = shell.links_spliced("\\\\?\\" + str(tmp_path / "a" / ".." / "b"), junctions=junctions)
    assert str(got) == "\\\\?\\" + str(tmp_path / "b")


def _junction(link, target):
    import _winapi

    try:
        _winapi.CreateJunction(str(target), str(link))
    except OSError:
        pytest.skip("cannot create a junction here")


@windows_only
@pytest.mark.parametrize("junctions", JUNCTIONS)
def test_a_real_junction_reads_as_before(tmp_path, junctions):
    real = tmp_path / "real"
    (real / "sub").mkdir(parents=True)
    _junction(tmp_path / "j", real)
    _junction(real / "back", real)
    lead = real if junctions else tmp_path / "j"
    assert str(shell.links_spliced(tmp_path / "j" / "sub" / "missing", junctions=junctions)) \
        == str(lead / "sub" / "missing")
    # A junction back to its own folder, twice: each one is spliced in turn.
    loop = real / "back" / "back" / "x"
    assert str(shell.links_spliced(loop, junctions=junctions)) == str(real / "x" if junctions else loop)
    # A long path through the junction: 512 parts that do not exist.
    tail = os.sep.join(["a"] * 512)
    assert str(shell.links_spliced(tmp_path / "j" / "sub" / tail, junctions=junctions)) \
        == str(lead / "sub" / tail)


def _no_link(path):
    os.fspath(path)  # a real disk call reads the path's text first
    return False


@pytest.mark.parametrize("junctions", JUNCTIONS)
def test_a_long_path_takes_linear_time(tmp_path, monkeypatch, junctions):
    monkeypatch.setattr(shell.os.path, "islink", _no_link)
    monkeypatch.setattr(shell, "is_junction", _no_link)
    small, large = (str(tmp_path / os.sep.join(["a"] * (size // 2))) for size in (KB, 8 * KB))
    ratio = float("inf")
    for _ in range(3):  # a try over the bound is taken again, up to three times
        best_small = best_large = float("inf")
        for _ in range(7):
            best_small = min(best_small, timeit.timeit(
                lambda: shell.links_spliced(small, junctions=junctions), number=1))
            best_large = min(best_large, timeit.timeit(
                lambda: shell.links_spliced(large, junctions=junctions), number=1))
        ratio = min(ratio, best_large / best_small)
        if ratio < BOUND:
            break
    assert ratio < BOUND, f"eight times the parts took {ratio:.1f} times as long"
