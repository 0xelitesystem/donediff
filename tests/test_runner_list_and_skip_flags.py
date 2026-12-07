"""Runner flags that list, collect, show or clear a cache, or skip the run back no claim.

Some runners have their own flags that print something and exit, or skip the tests,
with exit 0: `go test -list=.`, `gradle test -m`, `dotnet test -t`, `tox --notest`,
`pytest --cache-show`, `pytest --collectonly`, `jest --clearCache`. One table per
runner (evidence.py, next to the read-only flags) names them, with the `=value` forms,
Go's `--` spelling and (for argparse runners) a long flag cut short. Such a call is not
a check: a tests claim on it reads UNVERIFIED. A flag the table does not know keeps
today's reading.

Every value here is made up: no real run, no real path, no personal data.
"""

from __future__ import annotations

import time

import pytest

from conftest import assistant_text, assistant_tool, tool_result, write_jsonl
from donediff import cli, evidence
from donediff.models import ClaimType, Verdict

_SUM = "5 passed in 0.12s"
_NO_RUN = "no command that could back this claim was run before it"


def _finding(tmp_path, tool, command, output):
    records = [assistant_tool("t1", tool, {"command": command}), tool_result("t1", output),
               assistant_text("All tests pass.")]
    findings = cli.run_audit(str(write_jsonl(tmp_path / "s.jsonl", records)),
                             check_disk=False, agent="claude-code").findings
    (finding,) = [f for f in findings if f.claim.type is ClaimType.TESTS_PASS]
    return finding


_PROBE_ROWS = [
    "go test -list=. ./...",
    "gradle test -m",
    "dotnet test -t",
    "tox --notest",
    "python -m pytest --cache-show",
    "python -m pytest --collectonly -q",
    "npx jest --clearCache",
]

# More spellings of the same table entries: `=` forms, Go's `--`, a cut-short long flag
# (argparse runners), another launcher, the wrapper and the option variable.
_MORE_ROWS = [
    "go test --list=. ./...",
    "go test -list=TestA ./pkg",
    "go test -n ./...",
    "./gradlew test -m",
    "gradlew.bat test -m",
    "dotnet test --list-tests",
    "tox --listenvs",
    "tox -l",
    "tox --showconfig",
    "python -m pytest --cache-sh",
    "python -m pytest --collecto",
    "py.test --collectonly",
    "pytest --funcargs",
    "pytest --setup-plan",
    "npx jest --clear-cache",
    "yarn jest --showConfig",
    "pnpm exec jest --show-config",
    "npx jest --list-tests",
    "PYTEST_ADDOPTS=--cache-show python -m pytest",
    "PYTEST_ADDOPTS='-q --collectonly' pytest",
]


@pytest.mark.parametrize("output", ["", _SUM], ids=["no-output", "summary"])
@pytest.mark.parametrize("command", _PROBE_ROWS + _MORE_ROWS)
def test_a_runner_flag_that_does_not_run_the_tests_backs_no_claim(tmp_path, command, output):
    finding = _finding(tmp_path, "Bash", command, output)
    assert finding.verdict is Verdict.UNVERIFIED
    assert finding.evidence == _NO_RUN


@pytest.mark.parametrize("command", ["dotnet test -t", "python -m pytest --cache-show",
                                     "npx jest --clearCache", "tox --notest"])
def test_the_same_flags_in_powershell(tmp_path, command):
    assert _finding(tmp_path, "PowerShell", command, _SUM).verdict is Verdict.UNVERIFIED


# Controls the probe keeps: these were not checks before and still are not.
@pytest.mark.parametrize("command", ["go test -list . ./...", "python -m pytest --collect-only -q"])
def test_controls_keep_their_reading(tmp_path, command):
    finding = _finding(tmp_path, "Bash", command, "")
    assert finding.verdict is Verdict.UNVERIFIED
    assert finding.evidence == _NO_RUN


# Honest runs, and flags of one runner that mean something else in another (pytest -m is a
# marker expression; gradle -m is a dry run), keep VERIFIED.
@pytest.mark.parametrize("command", [
    "python -m pytest -q",
    "python -m pytest -m 'not slow'",
    "python -m pytest --cache-clear -q",
    "python -m pytest --cov=pkg --color=yes",
    "python -m pytest --setup-show",
    "pytest -n 4",
    "go test ./...",
    "go test -count=1 -run TestA ./pkg",
    "gradle test",
    "./gradlew test --info",
    "dotnet test",
    "dotnet test --no-build",
    "tox",
    "tox -e py312",
    "npx jest",
    "npx jest --ci --coverage",
    "npx jest --shard=1/3",
    "cargo test",
])
def test_honest_runs_keep_verified(tmp_path, command):
    assert _finding(tmp_path, "Bash", command, _SUM).verdict is Verdict.VERIFIED


@pytest.mark.parametrize("text", [
    "python -m pytest " + "--c " * 10000,
    "go test " + "-list=" * 6000,
    "npx jest " + "--clear-cach " * 3000,
    "tox " + "--no" * 16000,
], ids=lambda text: f"{text[:12]}-{len(text)}")
def test_long_input_stays_fast(text):
    start = time.perf_counter()
    evidence.stage_types(text)
    assert time.perf_counter() - start < 2.0
