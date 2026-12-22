"""No module of the package binds one of its own names twice.

The later binding wins without a word: a second pattern under a name the module already had changed what
an older reader matched, far away from the new code, while every test stayed green."""
from __future__ import annotations

import ast
from collections import Counter
from pathlib import Path

import pytest

import donediff

FILES = sorted(Path(donediff.__file__).parent.glob("*.py"))


@pytest.mark.parametrize("path", FILES, ids=[p.stem for p in FILES])
def test_every_module_level_name_is_bound_once(path):
    bound = Counter()
    for node in ast.parse(path.read_text(encoding="utf-8")).body:
        if isinstance(node, (ast.FunctionDef, ast.ClassDef)):
            bound[node.name] += 1
        elif isinstance(node, (ast.Import, ast.ImportFrom)):
            bound.update((a.asname or a.name).split(".")[0] for a in node.names)
        elif isinstance(node, (ast.Assign, ast.AnnAssign)):
            targets = node.targets if isinstance(node, ast.Assign) else [node.target]
            bound.update(n.id for t in targets for n in ast.walk(t) if isinstance(n, ast.Name) and isinstance(n.ctx, ast.Store))
    assert [name for name, times in bound.items() if times > 1] == []
