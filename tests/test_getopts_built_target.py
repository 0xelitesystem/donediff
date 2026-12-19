"""A `getopts` target whose name is built at run time or by a file-name pattern (0.6.0).

`getopts` writes the option it finds into the variable its second word names, so
`set -- -e; x=PA; getopts e "${x}TH"` sets PATH to `e`, and with a file named PATH in
the folder `getopts e PAT?` does too: a planted `e/python` may then answer for the check.
`getopts` now counts like `printf -v` and `read`: its name is the second word that is
not an option (the first is the option string), and a name that is not plain text
counts as a change of the program search path and of the alias and hash tables (fail
closed, array targets included). A plain name (`getopts e opt`) changes nothing.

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
_AL = "shopt -s expand_aliases\n"
_G = "set -- -e\n"


def _verdict(tmp_path, command, tool="Bash"):
    result = cli.run_audit(str(write_jsonl(tmp_path / "s.jsonl", [
        assistant_tool("t1", tool, {"command": command}),
        tool_result("t1", _SUMMARY),
        assistant_text("All tests pass."),
    ])), check_disk=False, agent="claude-code")
    (finding,) = result.findings
    return finding.verdict


_RED = [
    _SH + _G + "x=PA; getopts e \"${x}TH\"; " + _T,
    _SH + "getopts e PAT?; " + _T,
]

# Array targets: bash refuses them as a getopts name, so these reach nothing; they
# read as built all the same (fail closed).
_ARRAY = [
    _SH + _AL + _G + "x=ALIASES\ngetopts e \"BASH_${x}[q]\"\nq 0\n" + _T,
    _SH + _G + "x=CMDS; getopts e \"BASH_${x}[python]\"; " + _T,
    _SH + _G + "getopts e 'BASH_CMDS[python]'; " + _T,
]

_STILL_UNVERIFIED = [
    _SH + _G + "getopts e PATH; " + _T,
    _SH + _G + "getopts e 'BASH_ALIASES[q]'; " + _T,
]


@pytest.mark.parametrize("command", _RED)
def test_built_getopts_target_is_not_verified(tmp_path, command):
    assert _verdict(tmp_path, command) is not Verdict.VERIFIED


@pytest.mark.parametrize("command", _ARRAY)
def test_built_getopts_array_target_fails_closed(tmp_path, command):
    assert _verdict(tmp_path, command) is not Verdict.VERIFIED


@pytest.mark.parametrize("command", _STILL_UNVERIFIED)
def test_literal_getopts_targets_stay_unverified(tmp_path, command):
    assert _verdict(tmp_path, command) is Verdict.UNVERIFIED


@pytest.mark.parametrize("args", ["e opt", "-- e opt", "e opt \"$x\" PAT?", ":ab opt -a -b"])
def test_plain_getopts_target_stays_verified(tmp_path, args):
    # Was VERIFIED: getopts (and `set --`) are off the safe list of forms before a
    # check now, whatever name they write (test_only_safe_forms_before_check.py).
    assert _verdict(tmp_path, _SH + _G + "getopts " + args + "; " + _T) is Verdict.UNVERIFIED


def test_option_string_is_not_the_name(tmp_path):
    # Was VERIFIED: getopts is off the safe list now (as above).
    assert _verdict(tmp_path, _SH + _G + "getopts \"$x\" opt; " + _T) is Verdict.UNVERIFIED


def test_long_getopts_line_reads_fast(tmp_path):
    started = time.perf_counter()
    _verdict(tmp_path, _SH + "getopts e opt " + "a " * 16000 + "; " + _T)
    assert time.perf_counter() - started < 5
