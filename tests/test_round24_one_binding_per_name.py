"""Each module binds each top-level name once.

A second top-level def, class or assignment of a name in one module replaces the first when the
module is imported, and every caller written for the first one gets the second with no error at
that point. In verify.py the helper added for the echoed-marker check took the name of the helper
that cuts a stage into pieces: the stage check then got (text, flag, flag) tuples, and the audit
stopped with a TypeError on honest commands such as
`if [ -d tests ]; then echo found; fi; python -m pytest -q`. In evidence.py the same kind of pair
left the first pattern never read. In a test file it hides a test: pytest keeps only the last one.

The test reads each file's syntax tree (nothing is imported or run) and names each name bound
twice with its line numbers."""
from __future__ import annotations

import ast
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
FILES = sorted((ROOT / "donediff").glob("*.py")) + sorted((ROOT / "tests").glob("*.py"))


def _names(target: ast.expr) -> list[str]:
    if isinstance(target, ast.Name):
        return [target.id]
    if isinstance(target, (ast.Tuple, ast.List)):
        return [name for item in target.elts for name in _names(item)]
    return []


def _bound_twice(source: bytes) -> dict[str, list[int]]:
    lines: dict[str, list[int]] = {}
    for node in ast.parse(source).body:
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
            names = [node.name]
        elif isinstance(node, ast.Assign):
            names = [name for target in node.targets for name in _names(target)]
        elif isinstance(node, ast.AnnAssign) and node.value is not None:
            names = _names(node.target)
        else:
            names = []
        for name in names:
            lines.setdefault(name, []).append(node.lineno)
    return {name: found for name, found in lines.items() if len(found) > 1}


@pytest.mark.parametrize("path", FILES, ids=lambda p: f"{p.parent.name}/{p.name}")
def test_each_top_level_name_is_bound_once(path: Path) -> None:
    assert _bound_twice(path.read_bytes()) == {}


def test_the_check_finds_a_name_bound_twice() -> None:
    source = (b"def a():\n    pass\n\n\nx = 1\n\n\ndef a():\n    pass\n\n\nx, y = 2, 3\n"
              b"z: int\nz += 1\n")
    assert _bound_twice(source) == {"a": [1, 8], "x": [5, 12]}


def test_the_files_are_found() -> None:
    names = {f"{path.parent.name}/{path.name}" for path in FILES}
    assert {"donediff/verify.py", "donediff/evidence.py",
            "tests/test_round24_one_binding_per_name.py"} <= names
