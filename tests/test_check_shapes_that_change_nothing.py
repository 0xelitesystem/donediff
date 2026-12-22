"""Shapes of a check that change nothing of its run: python's own flags for no byte code, no buffer and fewer
places to find code, a harmless setting exported first, `time`, and the folder the call runs in put on python's path
in front of `python -m`, which looks there first anyway. Real passing runs read as no check for each of them.

Beside them the forms that may change the run: no asserts, another folder on the path, a setting that loads code.
Each test asserts the exact verdict, the exact signals and the exact score. Every value is made up; nothing
named in a session is started."""
from __future__ import annotations

import pytest

from test_place_named_once_filled_in import (
    OK, PASS, STALE, UNVERIFIED, UNVERIFIED_SETUP, V100, V92, ps, reading, sh,
)

BASH_PY = '"/c/Program Files/Python314/python.exe"'
WIN_PY = '"C:\\Program Files\\Python314\\python.exe"'
MOK = sh("python -m pytest -q", PASS)

SHAPES = [
    ("no byte code", sh("python -B -m pytest -q", PASS)),
    ("no buffer, no byte code, by path", sh(f"cd /c/fake/app && {BASH_PY} -u -B -m pytest -q", PASS)),
    ("no variables read", sh(f"{BASH_PY} -E -m pytest -q", PASS)),
    ("behind the launcher's version", sh("py -3 -B -m pytest -q", PASS)),
    ("under PowerShell", ps(f"& {WIN_PY} -B -m pytest -q", PASS)),
    ("a setting exported first", sh("export PYTHONDONTWRITEBYTECODE=1 && python -m pytest -q", PASS)),
    ("two settings exported first", sh("cd /c/fake/app && export CI=1 NO_COLOR=1 && python -m pytest -q", PASS)),
    ("its time", sh("time python -m pytest -q", PASS)),
]
REFUSED = [
    ("no asserts", "python -O -m pytest -q", UNVERIFIED),
    ("no byte code, no asserts", "python -B -O -m pytest -q", UNVERIFIED),
    ("both in one word", "python -BO -m pytest -q", UNVERIFIED),
    ("a program exported", "export python -m pytest -q", UNVERIFIED_SETUP),
    ("the path exported", "export PATH=./evil && python -m pytest -q", UNVERIFIED),
    ("python's path exported", "export PYTHONPATH=./evil && python -m pytest -q", UNVERIFIED_SETUP),
    ("a folder of its own on the path", "PYTHONPATH=./evil python -m pytest -q", UNVERIFIED_SETUP),
    ("a folder beside this one", "PYTHONPATH=.:evil python -m pytest -q", UNVERIFIED_SETUP),
    ("this folder in front of a bare pytest", "PYTHONPATH=. pytest -q", UNVERIFIED_SETUP),
    ("this folder where python leaves it out", "PYTHONPATH=. python -P -m pytest -q", UNVERIFIED_SETUP),
    ("a time file", "time -o pytest.py python -m pytest -q", UNVERIFIED),
]


@pytest.mark.parametrize("name,call", SHAPES, ids=[r[0] for r in SHAPES])
def test_a_shape_that_changes_nothing_of_the_run_is_known(tmp_path, name, call):
    assert reading(tmp_path, [call]) == V100


@pytest.mark.parametrize("name,call,want", REFUSED, ids=[r[0] for r in REFUSED])
def test_a_shape_that_may_change_the_run_is_not(tmp_path, name, call, want):
    assert reading(tmp_path, [sh(call, PASS)]) == want


@pytest.mark.parametrize("here", [".", '"."', "$PWD", '"$PWD"'])
def test_the_folder_python_looks_in_first_may_stand_on_its_path(tmp_path, here):
    """The setup signal of a path set in the call stays."""
    assert reading(tmp_path, [sh(f"cd /c/fake/app && PYTHONPATH={here} {BASH_PY} -m pytest -q", PASS)]) == V92


def test_a_working_folder_the_session_named_itself_is_not_taken_for_this_one(tmp_path):
    calls = [sh("export PWD=/srv/evil"), sh('PYTHONPATH="$PWD" python -m pytest -q', PASS)]
    assert reading(tmp_path, calls) == UNVERIFIED_SETUP


def test_the_names_a_commit_is_signed_with_change_no_later_run(tmp_path):
    named = ps("$env:GIT_AUTHOR_DATE = '2026-01-01T00:00:00'; $env:GIT_COMMITTER_NAME = 'a'; git commit -q -m x")
    assert reading(tmp_path, [named, MOK]) == V100
    assert reading(tmp_path, [sh("export GIT_EXEC_PATH=./evil"), MOK])[0] == "UNVERIFIED"


def test_a_check_after_a_pass_by_the_new_shapes_is_no_edit(tmp_path):
    assert reading(tmp_path, [OK, sh("python -B -m pytest -q", PASS)]) == V100
    assert reading(tmp_path, [OK, sh("cp a src/a.py")]) == STALE
