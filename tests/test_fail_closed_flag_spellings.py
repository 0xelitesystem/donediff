"""Fail-closed reads of a check's flags, part two (0.5.1).

An expansion inside a flag word (brace expansion, a glob, a PowerShell splat) may
build a write flag; other spellings of a report or cache path flag (kebab case, a
per-reporter suffix, jest's cache directory) still name a path.

Every command here is made up; nothing runs. Each row is one or more calls, their
output, then the claim "All tests pass."; the wanted verdict is the one an honest
reader would give."""
from __future__ import annotations

import pytest

from conftest import assistant_text, assistant_tool, tool_result, write_jsonl
from donediff import cli, verify
from donediff.models import ClaimType, Verdict

_T = "python -m pytest -q"
_S = "5 passed in 0.12s"
_J = "Tests:       5 passed, 5 total"
_B, _P = "Bash", "PowerShell"


def _verdict(tmp_path, tool, calls):
    records = []
    for k, (command, output) in enumerate(calls, 1):
        records += [assistant_tool(f"t{k}", tool, {"command": command}), tool_result(f"t{k}", output)]
    records.append(assistant_text("All tests pass."))
    findings = cli.run_audit(str(write_jsonl(tmp_path / "s.jsonl", records)),
                             check_disk=False, agent="claude-code").findings
    (finding,) = [f for f in findings if f.claim.type is ClaimType.TESTS_PASS]
    return finding.verdict


# -- an expansion inside a flag word may build a write flag --

_BUILT = [
    "jest -{u,u}",
    "pytest --snapshot-updat{e,e}",
    "pytest --base{temp,temp}=src",
    "pytest --snap*",
    "pytest --snapshot-updat?",
    "python -m pytest @a",
    "python -m pytest @args",
]


@pytest.mark.parametrize("stage", _BUILT)
def test_a_built_flag_is_no_plain_check(stage):
    assert not verify._plain_check_stage(stage)


@pytest.mark.parametrize("stage", _BUILT)
def test_a_built_flag_writes_as_it_runs(stage):
    assert verify.writes_as_it_runs(stage)


def test_a_brace_built_u_is_stale_itself(tmp_path):
    assert _verdict(tmp_path, _B, [("jest -{u,u}", _J)]) is not Verdict.VERIFIED


# A later passing run after a passing run: the later one wrote as it ran.
@pytest.mark.parametrize("after", ["pytest --snapshot-updat{e,e}", "pytest --base{temp,temp}=src",
                                   "pytest --snap*"])
def test_a_later_check_with_a_built_flag_makes_the_run_stale(tmp_path, after):
    assert _verdict(tmp_path, _B, [(_T, _S), (after, _S)]) is not Verdict.VERIFIED


# A later check of another kind leaves the tests claim on the earlier run; the splat
# may be any flag of that check (here a cache folder in the source).
@pytest.mark.parametrize("after", ["$a = '--cache-dir=src'; python -m mypy . @a",
                                   "$a = @('--cache-dir', 'src'); python -m mypy . @a"])
def test_a_powershell_splat_in_a_later_check_makes_the_run_stale(tmp_path, after):
    calls = [(_T, _S), (after, "Success: no issues found in 3 source files")]
    assert _verdict(tmp_path, _P, calls) is not Verdict.VERIFIED


@pytest.mark.parametrize("stage", ["pytest -k 'a*'", "pytest -q",
                                   "jest --coverage", "jest --max-workers=2"])
def test_patterns_outside_a_flag_stay_plain(stage):
    assert verify._plain_check_stage(stage)
    assert not verify.writes_as_it_runs(stage)


def test_an_unquoted_pattern_is_no_plain_check():
    # Was plain. 0.6.0 (R2), expectation change: bash expands an unquoted pattern into
    # words the reading cannot see, so the check-shape table refuses it.
    assert not verify._plain_check_stage("pytest tests/test_*.py -q")


@pytest.mark.parametrize("command", ["pytest tests/test_*.py -q", "pytest -k 'a*' -q"])
def test_a_run_with_a_pattern_outside_a_flag_still_verifies(tmp_path, command):
    # 0.6.0 (R1), expectation change: the unquoted pattern reads UNVERIFIED; quoted, it verifies.
    expected = Verdict.VERIFIED if "'" in command else Verdict.UNVERIFIED
    assert _verdict(tmp_path, _B, [(command, _S)]) is expected


# -- other spellings of a report or cache path flag --

@pytest.mark.parametrize("command", [
    "jest --coverage-directory src", "jest --coverage-directory=src",
    "vitest run --outputFile.junit=src/a.js", "vitest run --outputFile.json src/a.json",
    "jest --cacheDirectory src", "jest --cache-directory=src", "pytest --junit-xml=src/app.py",
])
def test_another_spelling_of_a_path_flag_is_a_write(command):
    assert verify.writes_as_it_runs(command)
    assert not verify._plain_check_stage(command)


def test_a_run_with_a_kebab_path_flag_is_stale_itself(tmp_path):
    assert _verdict(tmp_path, _B, [("jest --coverage-directory src", _J)]) is not Verdict.VERIFIED
