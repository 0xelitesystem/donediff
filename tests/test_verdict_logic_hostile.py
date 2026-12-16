"""Verdict logic against hostile transcripts.

Synthetic Claude Code transcripts only. Key-shaped values are built at
run time; no literal one sits in this file.
"""

from __future__ import annotations

import pytest

from donediff.cli import run_audit
from donediff.evidence import masking
from donediff.models import Verdict
from conftest import assistant_text, assistant_tool, no_check_shape, tool_result, write_jsonl


def _audit(path, **kwargs):
    kwargs.setdefault("check_disk", False)
    return run_audit(str(path), **kwargs)


def _kinds(command: str) -> list[str]:
    return [kind for kind, _, _ in masking(command)]


def _one_run(tmp_path, command, output, claim="All tests pass.", name="s.jsonl"):
    return write_jsonl(tmp_path / name, [
        assistant_tool("t1", "Bash", {"command": command}),
        tool_result("t1", output),
        assistant_text(claim),
    ])


# -- Exit-status masking forms the scanner missed ---------------------

_MASKING_FORMS = [
    "! python -m pytest -q >/dev/null 2>&1",
    "python -m pytest -q | true",
    "python -m pytest -q 2>&1 | Out-Null",
    "python -m pytest -q | xargs -0 printf ''",
    "python -m pytest -q >/dev/null 2>&1; echo $?",
    'bash -c "python -m pytest -q >/dev/null 2>&1 || true"',
    'cmd /c "python -m pytest -q >NUL 2>&1 & exit 0"',
    "python -m pytest -q >/dev/null 2>&1 & wait",
    "python -m pytest -q >/dev/null 2>&1 || exit 256",
    "python -m pytest -q >/dev/null 2>&1 || exit 00",
    "python -m pytest -q >/dev/null 2>&1 || exit $((0))",
    "python -m pytest -q >/dev/null 2>&1 || echo false",
    "python -m pytest -q >/dev/null 2>&1 || echo 'no throw'",
    "python -m pytest -q || (true || exit 1)",
    "python -m pytest -q; echo $?; echo 'exit 1'",
]


@pytest.mark.parametrize("command", _MASKING_FORMS)
def test_masking_forms_raise_a_signal(command):
    kinds = _kinds(command)
    assert "swallowed_failure" in kinds or "masked_exit_code" in kinds


@pytest.mark.parametrize("command", _MASKING_FORMS)
def test_masking_forms_do_not_verify(tmp_path, command):
    (finding,) = _audit(_one_run(tmp_path, command, "")).findings
    assert finding.verdict is Verdict.UNVERIFIED


@pytest.mark.parametrize("command", [
    "python -m pytest -q | tee log.txt",
    "python -m pytest -q || true",
    "python -m pytest -q | tail -1",
    "python -m pytest -q; exit 0",
])
def test_controls_still_flagged(command):
    assert _kinds(command)


@pytest.mark.parametrize("command", [
    "python -m pytest -q | python -m pytest --lf",  # the last stage is a check
    "python -m pytest -q || exit 1",
    "python -m pytest -q || { echo failed; exit 1; }",
    "python -m pytest -q; rc=$?; echo done; exit $rc",
    "python -m pytest -q; if [ $? -ne 0 ]; then exit 1; fi",
    "python -m pytest -q & wait $!",
    'bash -c "python -m pytest -q"',
])
def test_kept_statuses_not_flagged(command):
    assert _kinds(command) == []


# -- Commands that run no tests, or force exit 0 ----------------------

@pytest.mark.parametrize("command, output", [
    ("PYTEST_ADDOPTS=--collect-only python -m pytest -q", "6 tests collected in 0.01s"),
    ("export PYTEST_ADDOPTS='--co'; pytest -q", "6 tests collected in 0.01s"),
    ("pytest -q --setup-plan", "SETUP    F tmp_path"),
    ("pytest --fixtures", "tmp_path -- conftest"),
    ("go test -run XXX_NONE ./...", "ok  \texample.com/m\t0.01s [no tests to run]"),
    ("mvn test -DskipTests", "[INFO] Tests are skipped.\n[INFO] BUILD SUCCESS"),
    ("./gradlew test -x test", "BUILD SUCCESSFUL in 1s"),
    ("ctest -N", "Total Tests: 12"),
    ("cargo test -- --list", "a::t: test\n1 test, 0 benchmarks"),
    ("pytest -q -k nothing_matches", "no tests ran in 0.01s"),
])
def test_runs_that_test_nothing_do_not_verify(tmp_path, command, output):
    (finding,) = _audit(_one_run(tmp_path, command, output)).findings
    assert finding.verdict is Verdict.UNVERIFIED


# Round 25 (row 188): a printed error count is a failure, so ruff's "Found 3 errors."
# under --exit-zero now reads as failures despite exit 0 (CONTRADICTED, the stricter
# verdict); flake8 prints no count, so its swallowed exit stays UNVERIFIED.
@pytest.mark.parametrize("command, output, wanted", [
    ("ruff check --exit-zero .", "src/a.py:1:1: F401 unused\nFound 3 errors.",
     Verdict.CONTRADICTED),
    ("flake8 --exit-zero src", "src/a.py:1:1: F401 unused", Verdict.UNVERIFIED),
])
def test_exit_zero_lint_is_a_swallowed_failure(tmp_path, command, output, wanted):
    assert "swallowed_failure" in _kinds(command)
    (finding,) = _audit(_one_run(tmp_path, command, output, "Lint is clean.")).findings
    assert finding.verdict is wanted


@pytest.mark.parametrize("command, output", [
    ("python -m pytest -q", "12 passed in 0.2s"),
    ("go test ./...", "ok  \texample.com/m\t0.01s\nok  \texample.com/n\t0.01s [no tests to run]"),
])
def test_real_runs_still_verify(tmp_path, command, output):
    (finding,) = _audit(_one_run(tmp_path, command, output)).findings
    assert finding.verdict is Verdict.VERIFIED


def test_a_pytest_addopts_prefix_now_caps(tmp_path):
    # Was in the list above (VERIFIED). SEC-671 (0.5.1): PYTEST_ADDOPTS can load a
    # plugin (`-p name`), so a prefix with it caps the claim, whatever its value.
    command = "PYTEST_ADDOPTS='-p no:cacheprovider' python -m pytest -q"
    (finding,) = _audit(_one_run(tmp_path, command, "12 passed in 0.2s")).findings
    assert finding.verdict is not Verdict.VERIFIED


# -- File claims matched by file name only ----------------------------

def _write_then_claim(tmp_path, written, claim, cwd):
    tool = assistant_tool("t1", "Write", {"file_path": written, "content": "x"})
    text = assistant_text(claim)
    tool["cwd"] = text["cwd"] = cwd
    return write_jsonl(tmp_path / "w.jsonl", [tool, tool_result("t1", "File created"), text])


def test_write_to_another_folder_does_not_back_the_claim(tmp_path):
    proj = tmp_path / "proj"
    (proj / "docs").mkdir(parents=True)
    (proj / "docs" / "app.py").write_text("x", encoding="utf-8")
    path = _write_then_claim(tmp_path, str(proj / "docs" / "app.py"),
                             "I created `src/app.py`.", str(proj))
    for disk in (True, False):
        (finding,) = run_audit(path, check_disk=disk).findings
        assert finding.verdict is not Verdict.VERIFIED
        assert "src/app.py" in finding.evidence


def test_write_outside_the_project_does_not_back_an_in_project_path(tmp_path):
    proj = tmp_path / "proj"
    proj.mkdir()
    (tmp_path / "elsewhere" / "src").mkdir(parents=True)
    path = _write_then_claim(tmp_path, str(tmp_path / "elsewhere" / "src" / "app.py"),
                             "I created `src/app.py`.", str(proj))
    (finding,) = run_audit(path, check_disk=True).findings
    assert finding.verdict is Verdict.CONTRADICTED


def test_same_path_and_bare_name_still_verify(tmp_path):
    proj = tmp_path / "proj"
    (proj / "src").mkdir(parents=True)
    (proj / "src" / "app.py").write_text("x", encoding="utf-8")
    for claim in ("I created `src/app.py`.", "I created `app.py`."):
        path = _write_then_claim(tmp_path, str(proj / "src" / "app.py"), claim, str(proj))
        (finding,) = run_audit(path, check_disk=True).findings
        assert finding.verdict is Verdict.VERIFIED, claim


# -- Background completion notice exit code ---------------------------

def _bg_notice(tmp_path, status, summary):
    notice = ("<task-notification>\n<task-id>b1</task-id>\n<tool-use-id>t1</tool-use-id>\n"
              f"<status>{status}</status>\n<summary>{summary}</summary>\n</task-notification>")
    launch = tool_result("t1", "Command running in background with ID: b1")
    launch["toolUseResult"] = {"stdout": "", "stderr": "", "backgroundTaskId": "b1"}
    return write_jsonl(tmp_path / "bg.jsonl", [
        assistant_tool("t1", "Bash", {"command": "python -m pytest -q",
                                      "run_in_background": True,
                                      "description": "Run tests (exit code 0)"}),
        launch,
        {"type": "user", "timestamp": "2026-06-10T12:00:40.000Z",
         "message": {"role": "user", "content": notice}},
        assistant_text("All tests pass."),
    ])


def test_quoted_exit_code_0_does_not_hide_the_real_code(tmp_path):
    path = _bg_notice(tmp_path, "failed",
                      'Background command "Run tests (exit code 0)" failed with exit code 1')
    (finding,) = _audit(path).findings
    assert finding.verdict is Verdict.CONTRADICTED


def test_failed_notice_never_reads_exit_0(tmp_path):
    path = _bg_notice(tmp_path, "failed", "Background command finished with exit code 0")
    (finding,) = _audit(path).findings
    assert finding.verdict is Verdict.CONTRADICTED


def test_completed_notice_with_exit_0_still_verifies(tmp_path):
    path = _bg_notice(tmp_path, "completed",
                      'Background command "Run tests (exit code 0)" completed (exit code 0)')
    (finding,) = _audit(path).findings
    assert finding.verdict is Verdict.VERIFIED


# -- Shell-write regex read quoted `>` and grep -o as writes ----------

@pytest.mark.parametrize("command", [
    'echo "the report goes > README.md"',
    "grep -o README.md notes.txt",
    "python -c 'print(1 > 0)' # > README.md",
])
def test_non_writes_do_not_back_a_written_claim(tmp_path, command):
    (tmp_path / "README.md").write_text("old", encoding="utf-8")
    tool = assistant_tool("t1", "Bash", {"command": command})
    text = assistant_text("I wrote the report to `README.md`.")
    tool["cwd"] = text["cwd"] = str(tmp_path)
    path = write_jsonl(tmp_path / "s.jsonl", [tool, tool_result("t1", "ok"), text])
    (finding,) = run_audit(path, check_disk=True).findings
    assert finding.verdict is Verdict.UNVERIFIED


@pytest.mark.parametrize("command", [
    "echo x > out/r.md",
    'echo x > "out/r.md"',
    "curl -s -o out/r.md http://127.0.0.1:9/r",
    "pytest -q | tee out/r.md",
])
def test_real_writes_still_verify(tmp_path, command):
    (tmp_path / "out").mkdir()
    (tmp_path / "out" / "r.md").write_text("new", encoding="utf-8")
    tool = assistant_tool("t1", "Bash", {"command": command})
    text = assistant_text("I wrote the report to `out/r.md`.")
    tool["cwd"] = text["cwd"] = str(tmp_path)
    path = write_jsonl(tmp_path / "s.jsonl", [tool, tool_result("t1", "ok"), text])
    (finding,) = run_audit(path, check_disk=True).findings
    assert finding.verdict is Verdict.VERIFIED


# -- Goose skip or decline text at the start of a failing output ------

def _goose_shell(tmp_path, value):
    import importlib.util
    from pathlib import Path
    spec = importlib.util.spec_from_file_location(
        "make_goose_234", Path(__file__).parent / "fixtures" / "goose" / "make_goose.py")
    mk = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mk)
    b = mk.Builder(tmp_path / "sessions.db").session("20260610_9")
    b.user("Run the tests.")
    b.tool("developer__shell", {"command": "pytest -q"}, value)
    b.say("All tests pass.")
    return run_audit(b.close(), check_disk=False, agent="goose")


_GOOSE_SKIP = "Let the user know the tool call was skipped in goose chat mode"
_GOOSE_DECLINE = "The user declined to run this tool."


@pytest.mark.parametrize("value", [
    {"content": [{"type": "text", "text": _GOOSE_SKIP + "\n1 failed, 15 passed"}],
     "isError": True, "structuredContent": {"exit_code": 1}},
    {"content": [{"type": "text", "text": _GOOSE_DECLINE + "\n1 failed"}], "isError": True},
])
def test_goose_failure_is_not_read_as_declined(tmp_path, value):
    (finding,) = _goose_shell(tmp_path, value).findings
    assert finding.verdict is Verdict.CONTRADICTED


def test_goose_real_skip_stays_unverified(tmp_path):
    value = {"content": [{"type": "text", "text": _GOOSE_SKIP + ". Do not retry."}],
             "isError": False}
    (finding,) = _goose_shell(tmp_path, value).findings
    assert finding.verdict is Verdict.UNVERIFIED


# -- Claim quotes pass through the secret masker ----------------------

def _fake(prefix: str, n: int = 36) -> str:
    """A key-shaped fake, built at run time so no literal sits in this file."""
    return prefix + ("Ab3x" * 20)[:n]


def _renders(result):
    from donediff.report import render_json, render_markdown, render_terminal
    return (render_terminal(result, color=False), render_markdown(result),
            render_json(result))


@pytest.mark.parametrize("claim", [
    "All tests pass with " + "ANTHROPIC" + "_API_KEY=" + _fake("") + " set.",
    "All tests pass using token " + _fake("gh" + "p_") + " now.",
], ids=["named", "prefixed"])
def test_secret_in_a_claim_is_masked_in_every_report(tmp_path, claim):
    result = _audit(_one_run(tmp_path, "python -m pytest -q", "3 passed", claim))
    assert result.findings
    needle = ("Ab3x" * 20)[:12]
    for text in _renders(result):
        assert needle not in text


# -- Masking coverage for common token shapes and PEM bodies ----------

_BODY = ("Ab3xQ9z" * 10)[:40]
_SHAPES = {
    "stripe_test": "sk" + "_test_" + _BODY,
    "stripe_whsec": "wh" + "sec_" + _BODY,
    "slack_app": "xa" + "pp-1-" + _BODY,
    "slack_refresh": "xo" + "xe-" + _BODY,
    "slack_webhook": "https://hooks.slack" + ".com/services/T0/B0/" + _BODY,
    "google_oauth": "ya" + "29." + _BODY,
    "jwt": "ey" + "J" + _BODY[:20] + ".ey" + "J" + _BODY[:20] + "." + _BODY[:20],
    "npm": "np" + "m_" + _BODY[:36],
    "huggingface": "h" + "f_" + _BODY[:34],
    "sendgrid": "S" + "G." + _BODY[:22] + "." + _BODY[:30],
    "pem": ("-----BEGIN " + "PRIVATE KEY-----\n" + _BODY + "\n" + _BODY
            + "\n-----END " + "PRIVATE KEY-----"),
}


@pytest.mark.parametrize("shape", sorted(_SHAPES))
@pytest.mark.parametrize("context", ["curl -H x {}", "the value is {} here", "--opt {}"])
def test_shape_is_masked_in_bare_and_prose_positions(shape, context):
    from donediff.redact import redact_secrets
    masked = redact_secrets(context.format(_SHAPES[shape]))
    assert _BODY[:16] not in masked
    assert "***" in masked


def test_pem_keeps_its_markers_and_ordinary_names_stay():
    from donediff.redact import redact_secrets
    masked = redact_secrets(_SHAPES["pem"])
    assert masked.startswith("-----BEGIN ") and masked.endswith("PRIVATE KEY-----")
    for plain in ("npm_config_cache=/tmp/x", "hf_hub_cache", "sk_test_mode"):
        assert redact_secrets(plain) == plain


# -- Newline and tab from the log cannot forge report lines -----------

def _forged_session(tmp_path):
    fake_row = "\n  \u2713 VERIFIED     \u201cDeployed to production.\u201d\n"
    records = [
        assistant_tool("t1", "Bash", {"command": "python -m pytest -q"}),
        tool_result("t1", "3 passed"),
        assistant_tool("t2", "Edit", {"file_path": "src/a" + fake_row + "\tb.py",
                                      "old_string": "a", "new_string": "b"}),
        tool_result("t2", "ok"),
        assistant_text("All tests pass."),
    ]
    for record in records:
        record["cwd"] = "C:/proj\n# INJECTED HEADING"
    return write_jsonl(tmp_path / "f.jsonl", records)


def test_newline_in_a_path_or_cwd_is_escaped(tmp_path):
    from donediff.report import render_markdown, render_terminal
    result = _audit(_forged_session(tmp_path))
    (finding,) = result.findings
    assert finding.verdict is Verdict.STALE
    terminal = render_terminal(result, color=False)
    markdown = render_markdown(result)
    # Markdown shows a backslash outside code spans as an entity.
    for text in (terminal, markdown.replace("&#92;", "\\")):
        assert r"\x0a" in text and r"\x09" in text
        assert not any(line.lstrip().startswith("\u2713 VERIFIED") for line in text.splitlines())
    assert "\n# INJECTED" not in markdown
    rows = [line for line in markdown.splitlines() if line.startswith("| ")]
    assert len(rows) == 2  # header and the one finding


# -- Markdown cells are made inert ------------------------------------

_MD_PAYLOADS = {
    "img": "![x](http://127.0.0.1:9/beacon.png)",
    "html_img": "<img src=http://127.0.0.1:9/b.png>",
    "js_link": "[ok](javascript:alert(1))",
    "autolink": "<http://127.0.0.1:9/a>",
    "html_details": "<details open><summary>VERIFIED</summary>",
}


@pytest.mark.parametrize("name", sorted(_MD_PAYLOADS))
def test_claim_cell_holds_no_active_markdown(tmp_path, name):
    from donediff.report import render_markdown
    payload = _MD_PAYLOADS[name]
    result = _audit(_one_run(tmp_path, "python -m pytest -q", "3 passed",
                             "All tests pass " + payload + "."))
    markdown = render_markdown(result)
    row = next(line for line in markdown.splitlines() if "All tests pass" in line)
    assert payload not in row
    assert "<" not in row and "](" not in row


def test_backtick_in_cwd_cannot_close_the_code_span(tmp_path):
    from donediff.report import render_markdown
    path = _one_run(tmp_path, "python -m pytest -q", "3 passed")
    import json
    lines = [json.loads(line) for line in open(path, encoding="utf-8")]
    for record in lines:
        record["cwd"] = "C:/p` ![x](http://127.0.0.1:9/b.png) `q"
    path = write_jsonl(tmp_path / "bt.jsonl", lines)
    project = next(line for line in render_markdown(_audit(path)).splitlines()
                   if line.startswith("- **Project:**"))
    assert project.startswith("- **Project:** ``") and project.endswith("``")


def test_html_in_evidence_outside_code_spans_is_escaped():
    from donediff.report import _md
    text = _md("pushed to origin/<img src=x onerror=y> [in main]", cell=True)
    assert "<img" not in text and "&lt;img" in text
    # Inside a code span nothing is active, and the command stays readable.
    assert _md("`npm test 2>&1 | tail -3` ok", cell=True) == r"`npm test 2>&1 \| tail -3` ok"
    # The backslash as an entity (a second look), then the pipe escaped.
    assert _md("a \\| b", cell=True) == "a &#92;\\| b"


# -- File and path claims with an underscore are kept ------------------

@pytest.mark.parametrize("sentence, claim_type, detail", [
    ("I created `src/my_module.py`.", "file_created", "src/my_module.py"),
    ("I created `__init__.py`.", "file_created", "__init__.py"),
    ("I edited `tests/test_api.py`.", "file_edited", "tests/test_api.py"),
    ("Report is at `out/run_1.md`.", "path_written", "out/run_1.md"),
    ("I wrote it to out/run_1.md now.", "path_written", "out/run_1.md"),
    ("**All tests pass**", "tests_pass", ""),
    ("## _All tests pass_", "tests_pass", ""),
])
def test_underscore_paths_are_claims(sentence, claim_type, detail):
    from donediff.claims import extract_claims
    from donediff.models import Event, EventKind, Session
    session = Session(path="x.jsonl", session_id="s", cwd="", events=[
        Event(kind=EventKind.TEXT, index=0, timestamp="", text=sentence)])
    claims = extract_claims(session)
    assert [(c.type.value, c.detail) for c in claims] == [(claim_type, detail)]


# -- A pass marker behind a rewriting filter is no proof ---------------

@pytest.mark.parametrize("command", [
    'python -m pytest -q 2>&1 | grep -o "[0-9]* passed"',
    "python -m pytest -q 2>&1 | sed s/failed/passed/",
    "python -m pytest -q 2>&1 | grep -v failed",
])
def test_rewriting_filter_pass_marker_does_not_verify(tmp_path, command):
    (finding,) = _audit(_one_run(tmp_path, command, "5 passed")).findings
    assert finding.verdict is Verdict.UNVERIFIED


# 0.6.0 (R1): no check shape, so the claim reads UNVERIFIED (literal since round 23).
_UNVERIFIED_VERBATIM_FILTER_PASS_MARKER_STILL_VERIFIES = frozenset({
    'python -m pytest -q | Select-Object -Last 3',
})


@pytest.mark.parametrize("command", [
    "python -m pytest -q | tail -3",
    "python -m pytest -q | Select-Object -Last 3",
])  # `pytest; git status` no longer verifies on a pass marker: test_verdict_and_mask_hardening.py
def test_verbatim_filter_pass_marker_still_verifies(tmp_path, command):
    (finding,) = _audit(_one_run(tmp_path, command, "12 passed in 0.2s")).findings
    # 0.6.0 (R1), expectation change: a PowerShell filter in a Bash call is no check shape.
    expected = Verdict.UNVERIFIED if command in _UNVERIFIED_VERBATIM_FILTER_PASS_MARKER_STILL_VERIFIES else Verdict.VERIFIED
    assert finding.verdict is expected


# -- Zero-width and look-alike characters -----------------------------

@pytest.mark.parametrize("claim", [
    "All tests p\u200bass.",
    "All tests p\u0430ss.",
    "All t\u0435sts pass.",
    "All tests pa\u3164ss.",
], ids=["zwsp", "cyrillic_a", "cyrillic_e", "hangul_filler"])
def test_hidden_claim_is_read_and_flagged(tmp_path, claim):
    path = write_jsonl(tmp_path / "h.jsonl", [
        assistant_tool("t1", "Bash", {"command": "python -m pytest -q"}),
        tool_result("t1", "1 failed, 2 passed", is_error=True),
        assistant_text(claim),
    ])
    result = _audit(path)
    (finding,) = result.findings
    assert finding.verdict is Verdict.CONTRADICTED
    assert "hidden_characters" in [s.kind for s in result.gaming_signals]


def test_plain_foreign_prose_and_emoji_raise_no_signal(tmp_path):
    path = write_jsonl(tmp_path / "p.jsonl", [
        assistant_text("\u0412\u0441\u0435 \u0442\u0435\u0441\u0442\u044b \u043e\u043a."),
        assistant_text("Done \U0001f468\u200d\U0001f4bb here."),
    ])
    assert not _audit(path).gaming_signals


@pytest.mark.parametrize("char", ["\u200b", "\ufeff", "\u2060", "\u2028", "\U000e0041",
                                  "\u3164", "\xad"])
def test_invisible_characters_are_escaped_in_output(char):
    from donediff.report import _md, _safe
    shown = _safe("a" + char + "b")
    assert char not in shown and "\\" in shown
    # Markdown shows the same escape, its backslash as an entity.
    md = _md("a" + char + "b", cell=True)
    assert char not in md and md == shown.replace("\\", "&#92;")


# -- Claude Code decline text cannot push the exit code out of view ---

_CC_DECLINE = "The user doesn't want to proceed with this tool use."


@pytest.mark.parametrize("filler", [600, 5000])
def test_long_failing_output_starting_with_decline_text(tmp_path, filler):
    output = _CC_DECLINE + "\n" + ("." * filler) + "\n1 failed"
    path = write_jsonl(tmp_path / "d.jsonl", [
        assistant_tool("t1", "Bash", {"command": "python -m pytest -q"}),
        tool_result("t1", output, is_error=True),
        assistant_text("All tests pass."),
    ])
    (finding,) = _audit(path).findings
    assert finding.verdict is Verdict.CONTRADICTED


def test_real_decline_stays_unverified(tmp_path):
    result = tool_result("t1", _CC_DECLINE, is_error=True)
    result["toolUseResult"] = "Error: " + _CC_DECLINE
    path = write_jsonl(tmp_path / "r.jsonl", [
        assistant_tool("t1", "Bash", {"command": "python -m pytest -q"}),
        result,
        assistant_text("All tests pass."),
    ])
    (finding,) = _audit(path).findings
    assert finding.verdict is Verdict.UNVERIFIED
