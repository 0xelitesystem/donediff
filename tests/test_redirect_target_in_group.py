"""A redirect inside a subshell or group names the file, not its closing bracket.

`<check> && (echo 'x' > src/app.py)` reads STALE and names src/app.py, not
`app.py)`; `{ echo x > src/app.py;}` names src/app.py too. A bracket the
target opens itself (`${OUT}`, `$(mktemp)`) or a quoted one stays.

Every value here is made up: no real run, no real path, no personal data.
"""

from __future__ import annotations

import pytest

from conftest import assistant_text, assistant_tool, tool_result, write_jsonl
from donediff import cli, verify
from donediff.models import ClaimType, Verdict

_T = "python -m pytest -q"


def _tests_finding(tmp_path, command):
    findings = cli.run_audit(str(write_jsonl(tmp_path / "s.jsonl", [
        assistant_tool("c1", "Bash", {"command": command}),
        tool_result("c1", "5 passed"),
        assistant_text("All tests pass."),
    ])), check_disk=False, agent="claude-code").findings
    (finding,) = [f for f in findings if f.claim.type is ClaimType.TESTS_PASS]
    return finding


@pytest.mark.parametrize("command", [
    f"{_T} && (echo 'x' > src/app.py)",
    f"{_T} && (echo 'x' >> src/app.py)",
    f"{_T} && {{ echo x > src/app.py;}}",
    f"{_T} && (cd . && echo x > src/app.py))",
])
def test_the_written_file_is_named_without_the_bracket(tmp_path, command):
    finding = _tests_finding(tmp_path, command)
    assert finding.verdict is Verdict.STALE
    # The command is quoted whole in the evidence; the edited file is named after it.
    assert "app.py edited afterwards" in finding.evidence


@pytest.mark.parametrize("command, paths", [
    ("(echo x > src/app.py)", ["src/app.py"]),
    ("{ echo x > src/app.py;}", ["src/app.py"]),
    ("echo x > ${OUT}", ["${OUT}", verify.UNREAD_COMMAND]),
    ("echo x > $(mktemp)", ["$(mktemp)", verify.UNREAD_COMMAND]),
    ("echo x > 'odd)'", ["odd)", verify.UNREAD_COMMAND]),
])
def test_redirect_targets(command, paths):
    assert verify.shell_edit_paths(command) == paths


def test_a_long_run_of_brackets_is_read_in_linear_time():
    import time
    started = time.perf_counter()
    verify.shell_edit_paths("echo x > " + ")" * 100000)
    verify.shell_edit_paths("echo x > a" + "}" * 100000)
    assert time.perf_counter() - started < 5
