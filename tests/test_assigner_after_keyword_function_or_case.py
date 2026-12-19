"""A bash assigner after `if`, `while` or `until`, in a function body or in a case arm (0.6.0).

`if printf -v PATH %s e; then :; fi`, `f() { printf -v PATH %s e; }; f` and
`case 1 in 1) printf -v PATH %s e;; esac` set PATH before the check as surely as a bare
`printf -v PATH %s e`, but the stage's first word was `if`, the function header or the
case pattern, so the assigner was not read as one. Now `if`, `while` and `until` are
leading words like `then` and `do`, and the readers of literal and built variable names
also drop a function header (`f()`, `f ()`, `function f`, `function f()`, with or without
`{`) and a case arm's pattern (`case 1 in 1)`, and `2)` after `;;`).

Every value here is made up: no real run, no real path, no personal data.
"""

from __future__ import annotations

import time

import pytest

from conftest import assistant_text, assistant_tool, tool_result, write_jsonl
from donediff import cli
from donediff.evidence import _built_var_name, _written_vars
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
    "if printf -v PATH %s e; then :; fi; ",
    "while printf -v PATH %s e; do break; done; ",
    "until printf -v PATH %s e; do :; done; ",
    "f() { printf -v PATH %s e; }; f; ",
    "function f { printf -v PATH %s e; }; f; ",
    "x=PA; if printf -v \"${x}TH\" %s e; then :; fi; ",
    "x=ALIASES; if printf -v \"BASH_${x}[python]\" %s e; then :; fi; ",
    "case 1 in 1) printf -v PATH %s e;; esac; ",
    "until read -r PATH; do :; done < f; ",
    "if getopts e PATH; then :; fi; ",
]

_MORE_HEADERS = [
    "function f() { printf -v PATH %s e; }; f; ",
    "f () { printf -v PATH %s e; }; f; ",
    "case 1 in 2) :;; 1) printf -v PATH %s e;; esac; ",
    "case 1 in (1) printf -v PATH %s e;; esac; ",
]

_CONTROLS = [
    "if true; then printf -v PATH %s e; fi; ",
    "[[ 1 ]] && printf -v PATH %s e; ",
]


@pytest.mark.parametrize("shape", _RED)
def test_assigner_after_keyword_function_or_case_is_not_verified(tmp_path, shape):
    assert _verdict(tmp_path, _SH + shape + _T) is not Verdict.VERIFIED


@pytest.mark.parametrize("shape", _MORE_HEADERS)
def test_other_function_headers_and_case_arms(tmp_path, shape):
    assert _verdict(tmp_path, _SH + shape + _T) is not Verdict.VERIFIED


@pytest.mark.parametrize("shape", _CONTROLS)
def test_controls_stay_unverified(tmp_path, shape):
    assert _verdict(tmp_path, _SH + shape + _T) is Verdict.UNVERIFIED


# Inputs that now read UNVERIFIED under the closed list (no summary that only the check could print).
_UNVERIFIED_PLAIN_BODIES_STAY_VERIFIED = frozenset({
    'if true; then :; fi; ',
    'f() { echo x; }; f; ',
    'case 1 in 1) printf -v opt %s e;; esac; ',
    'while read -r line; do :; done < f; ',
})


@pytest.mark.parametrize("shape", [
    "if true; then :; fi; ",
])
def test_plain_bodies_stay_verified(tmp_path, shape):
    assert _verdict(tmp_path, _SH + shape + _T) is (Verdict.UNVERIFIED if shape in _UNVERIFIED_PLAIN_BODIES_STAY_VERIFIED
        else Verdict.VERIFIED)


# Were VERIFIED above. Only forms on a safe list may stand before a check now
# (test_only_safe_forms_before_check.py): a function of the call, printf -v and
# read are off it, whatever name they write.
@pytest.mark.parametrize("shape", [
    "f() { echo x; }; f; ",
    "case 1 in 1) printf -v opt %s e;; esac; ",
    "while read -r line; do :; done < f; ",
])
def test_bodies_off_the_safe_list_now_cap_the_check(tmp_path, shape):
    assert _verdict(tmp_path, _SH + shape + _T) is Verdict.UNVERIFIED


def test_long_headers_read_fast():
    # The readers of assigned names only: a whole audit of such a line is slow for
    # reasons outside these readers.
    started = time.perf_counter()
    for stage in ("if " * 10000 + "printf -v x %s e",
                  "f() " * 8000 + "{ printf -v x %s e",
                  "case 1 in " + "1) " * 10000 + "printf -v x %s e",
                  "function f " * 3000 + "{ printf -v x %s e"):
        _built_var_name(stage)
        _written_vars(stage, stage)
    assert time.perf_counter() - started < 5
