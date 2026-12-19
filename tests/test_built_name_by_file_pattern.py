"""A bash variable name built by a file-name pattern (0.6.0).

`printf -v PAT? %s e` names the variable through a pattern: with a file named PATH in
the folder bash expands `PAT?` to `PATH`, so the line sets PATH and a planted program
may answer for the check that follows. The same holds for `*` and `[...]`, for a read
target, a declare or export argument and for the hash table (`BASH_CMD?[[]python]`).
A name word that holds an unquoted `*`, `?` or `[` anywhere counts as built, like a
name that holds `$` (fail closed); `printf -v a[0]` then reads as built too, the safe
side. A plain name such as `printf -v PA %s e` stays plain.

Every value here is made up: no real run, no real path, no personal data.
"""

from __future__ import annotations

import time

import pytest

from conftest import assistant_text, assistant_tool, tool_result, write_jsonl
from donediff import cli
from donediff.models import Verdict

_T = "python -m pytest -q"
_SUMMARY = "5 passed in 0.12s"
_SH = f"echo '{_SUMMARY}'; "


def _verdict(tmp_path, command, tool="Bash"):
    result = cli.run_audit(str(write_jsonl(tmp_path / "s.jsonl", [
        assistant_tool("t1", tool, {"command": command}),
        tool_result("t1", _SUMMARY),
        assistant_text("All tests pass."),
    ])), check_disk=False, agent="claude-code")
    (finding,) = result.findings
    return finding.verdict


_RED = [
    "printf -v PAT? %s e; ",
    "printf -v PAT* %s e; ",
    "printf -v PAT[H] %s e; ",
    "read PAT? < f; ",
    "declare PAT?=e; ",
    "export PAT?=e; ",
    "printf -v BASH_CMD?[[]python] %s e; ",
]


@pytest.mark.parametrize("shape", _RED)
def test_name_built_by_a_pattern_is_not_verified(tmp_path, shape):
    assert _verdict(tmp_path, _SH + shape + _T) is not Verdict.VERIFIED


def test_array_element_name_reads_as_built(tmp_path):
    assert _verdict(tmp_path, _SH + "printf -v a[0] %s e; " + _T) is not Verdict.VERIFIED


def test_plain_name_stays_verified(tmp_path):
    # Was VERIFIED: printf -v is off the safe list of forms before a check now,
    # whatever name it writes (test_only_safe_forms_before_check.py).
    assert _verdict(tmp_path, _SH + "printf -v PA %s e; " + _T) is Verdict.UNVERIFIED


def test_long_name_word_reads_fast(tmp_path):
    started = time.perf_counter()
    _verdict(tmp_path, _SH + "printf -v " + "A" * 32000 + " %s e; " + _T)
    _verdict(tmp_path, _SH + "printf -v " + "[" * 32000 + " %s e; " + _T)
    assert time.perf_counter() - started < 5
