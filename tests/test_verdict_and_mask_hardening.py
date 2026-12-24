"""Verdict engine and masking hardening: pass markers, traps, exit literals, empty runs, input, masks.

Every value here is made up: no real run, no real path, no personal data.
"""

from __future__ import annotations

import json
import re
import time

import pytest

from conftest import assistant_text, assistant_tool, no_check_shape, tool_result, unchanged, write_jsonl
from donediff import cli, parser
from donediff.evidence import masking
from donediff.models import Verdict


def audit(target):
    return cli.run_audit(str(target), check_disk=False, agent="claude-code")


# -- The value counter runs in linear time ----------------------------

def _cut_line(quotes_kb: int = 8) -> str:
    """A Claude Code line cut mid-write inside its big string: code-like
    output (two quotes every 37 characters), then 1 MiB of plain text."""
    payload = ('print("value") # ' + "y" * 20) * (quotes_kb * 1024 // 2)
    line = json.dumps({"type": "user", "message": {"content": payload + "z" * (1 << 20)}})
    return line[: len(line) - 100]


def test_value_count_is_linear_on_a_line_cut_mid_string():
    cut = _cut_line()
    assert len(cut) > parser._COUNT_FROM and cut.count('"') > 8000
    for text in (cut, cut.encode()):
        started = time.perf_counter()
        assert not parser.too_many_values(text)
        assert time.perf_counter() - started < 2.0, type(text).__name__


def test_claude_code_line_cut_mid_write_is_skipped_quickly(tmp_path):
    rest = [assistant_tool("t1", "Bash", {"command": "pytest -q"}),
            tool_result("t1", "3 passed in 0.10s"),
            assistant_text("All tests pass.")]
    path = tmp_path / "cut.jsonl"
    path.write_text(_cut_line() + "\n" + "\n".join(json.dumps(r) for r in rest), encoding="utf-8")
    started = time.perf_counter()
    result = audit(path)
    assert time.perf_counter() - started < 5.0
    assert result.session.unrecognised == 1
    assert [f.verdict for f in result.findings] == [Verdict.VERIFIED]


_OLD_STRING = re.compile(r'"[^"\\]*(?:\\.[^"\\]*)*"')  # the old counter: linear on valid JSON


@pytest.mark.parametrize("doc", [
    {"a": [1, 2, {"b": "x,[{\\\"y"}], "c": "q\"[,{\\"},
    [{"k": "\\\\", "v": ",", "w": "\\\"[{\\\\\""}] * 50,
    {"text": "a, b, [c], {d}, \\\"e\\\", é中, \\u0022 ," * 40, "n": [[], {}, [{}], None]},
])
def test_value_count_is_unchanged_on_valid_json(doc, monkeypatch):
    text = json.dumps(doc)
    bare = _OLD_STRING.sub("", text)
    count = bare.count(",") + bare.count("[") + bare.count("{")
    monkeypatch.setattr(parser, "_COUNT_FROM", 0)
    for sample in (text, text.encode()):
        monkeypatch.setattr(parser, "MAX_VALUES", count)
        assert not parser.too_many_values(sample)
        monkeypatch.setattr(parser, "MAX_VALUES", count - 1)
        assert parser.too_many_values(sample)


# -- When a pass marker may lift a hidden exit code ---------

def _one_run(tmp_path, command, output, claim="All tests pass."):
    return write_jsonl(tmp_path / "s.jsonl", [
        assistant_tool("t1", "Bash", {"command": command}),
        tool_result("t1", output),
        assistant_text(claim),
    ])


_QUIET = "python -m pytest -q >/dev/null 2>&1"


@pytest.mark.parametrize("command, output", [
    (_QUIET + " || echo '5 passed'", "5 passed"),
    (_QUIET + " || echo ok", "ok"),
    (_QUIET + " && echo ok || echo ok", "ok"),
    (_QUIET + "; echo '5 passed in 0.1s'", "5 passed in 0.1s"),
    (_QUIET + "; echo OK", "OK"),
    (_QUIET + " || true; echo '5 passed'", "5 passed"),
    (_QUIET + " || printf '5 passed\\n'", "5 passed"),
    (_QUIET + " & echo '5 passed'", "5 passed"),
    ("! " + _QUIET + "; echo '5 passed'", "5 passed"),
    ("python -m pytest -q; git status --short", "12 passed in 0.2s"),
    ("python -m pytest -q; exit 0", "12 passed in 0.2s"),
    ("! python -m pytest -q", "12 passed in 0.2s"),
])
def test_a_pass_marker_never_lifts_an_or_semicolon_amp_or_bang_mask(tmp_path, command, output):
    (finding,) = audit(_one_run(tmp_path, command, output)).findings
    assert finding.verdict is Verdict.UNVERIFIED
    assert "a pass marker in the output is no proof" in finding.evidence


@pytest.mark.parametrize("command, output, rewriter", [
    ("python -m pytest -q 2>&1 | grep -o '[0-9]* passed' | tail -1", "5 passed", "grep"),
    ("python -m pytest -q 2>&1 | sed 's/failed/passed/' | head -5", "5 passed in 0.1s", "sed"),
    ("python -m pytest -q 2>&1 | awk '{print \"5 passed\"}' | cat", "5 passed", "awk"),
    ("python -m pytest -q 2>&1 | grep passed | tee o.txt", "5 passed", "grep"),
    ('bash -c "python -m pytest -q 2>&1 | grep passed | tail -1"', "5 passed", "grep"),
])
def test_every_stage_after_the_check_must_be_a_verbatim_filter(tmp_path, command, output,
                                                                      rewriter):
    (finding,) = audit(_one_run(tmp_path, command, output)).findings
    assert finding.verdict is Verdict.UNVERIFIED
    assert f"a pipe through `{rewriter}`" in finding.evidence


# 0.6.0: no check shape, so the claim reads UNVERIFIED (exact verdict).
_UNVERIFIED_VERBATIM_CHAINS_STILL_VERIFY_ON_A_PASS_MARKER = frozenset({
    'python -m pytest -q 2>&1 | tee log.txt | tail -3',
    'python -m pytest -q | cat | head -5',
    'bash -c "python -m pytest -q | tail -3"',
})


@pytest.mark.parametrize("command", [
    "python -m pytest -q 2>&1 | tee log.txt | tail -3",
    "python -m pytest -q | cat | head -5",
    'bash -c "python -m pytest -q | tail -3"',
    "cd app && python -m pytest -q 2>&1 | tail -3",
])
def test_verbatim_chains_still_verify_on_a_pass_marker(tmp_path, command):
    (finding,) = audit(_one_run(tmp_path, command, "12 passed in 0.2s")).findings
    # 0.6.0, expectation change: `tee`, `cat | head` and `bash -c` are no check shape.
    if command in _UNVERIFIED_VERBATIM_CHAINS_STILL_VERIFY_ON_A_PASS_MARKER:
        assert finding.verdict is Verdict.UNVERIFIED
        return
    assert finding.verdict is Verdict.VERIFIED
    assert "exit code hidden by a pipe, output shows a pass" in finding.evidence


def test_a_masked_run_without_a_marker_keeps_its_reason(tmp_path):
    (finding,) = audit(_one_run(tmp_path, _QUIET + " || true", "")).findings
    assert finding.verdict is Verdict.UNVERIFIED
    assert "exit code hidden by `|| true` and output does not show the result" in finding.evidence


# -- Traps that exit 0, and shells started through launchers ----------

def _kinds(command: str) -> list[str]:
    return [kind for kind, _, _ in masking(command)]


@pytest.mark.parametrize("command", [
    "trap 'exit 0' EXIT; " + _QUIET,
    'trap "exit 0" 0; ' + _QUIET,
    "trap -- 'echo bye; exit 0' EXIT; " + _QUIET,
    "trap 'exit 0' ERR; " + _QUIET,
    _QUIET + "; trap 'exit 0' EXIT",
    "trap { exit 0 }; python -m pytest -q",
    "trap {exit 0}; python -m pytest -q",
    "trap { Write-Host bye; exit 0 }; python -m pytest -q",
    "trap [System.Exception] { exit 0 }; python -m pytest -q",
    "bash -c \"trap 'exit 0' EXIT; " + _QUIET + "\"",
])
def test_a_trap_that_exits_zero_swallows_the_failure(tmp_path, command):
    assert "swallowed_failure" in _kinds(command)
    result = audit(_one_run(tmp_path, command, "5 passed"))
    assert result.findings[0].verdict is Verdict.UNVERIFIED
    assert "swallowed_failure" in {s.kind for s in result.gaming_signals}


@pytest.mark.parametrize("command", [
    "trap 'echo cleanup' EXIT; python -m pytest -q",
    "trap 'rc=$?; rm -f t.txt; exit $rc' EXIT; python -m pytest -q",
    "trap 'exit 1' EXIT; python -m pytest -q",
    "trap 'exit' EXIT; python -m pytest -q",
    "trap { Write-Host failed; exit 1 }; python -m pytest -q",
])
def test_other_traps_are_no_mask(command):
    assert _kinds(command) == []


_SWALLOW = "'" + _QUIET + " || true'"


@pytest.mark.parametrize("command", [
    "timeout 60 bash -c " + _SWALLOW,
    "timeout -s KILL 60 bash -c " + _SWALLOW,
    "gtimeout 60 bash -c " + _SWALLOW,
    "/usr/bin/timeout 60 bash -c " + _SWALLOW,
    "nohup bash -c " + _SWALLOW,
    "stdbuf -oL bash -c " + _SWALLOW,
    "stdbuf -o L bash -c " + _SWALLOW,
    "echo x | xargs sh -c " + _SWALLOW,
    "echo x | xargs -n 1 -I {} sh -c " + _SWALLOW,
])
def test_masking_reads_a_shell_started_through_a_launcher(command):
    assert "swallowed_failure" in _kinds(command)


def test_timeout_wrapped_swallow_is_unverified(tmp_path):
    result = audit(_one_run(tmp_path, "timeout 60 bash -c " + _SWALLOW, "5 passed"))
    assert result.findings[0].verdict is Verdict.UNVERIFIED
    assert "swallowed_failure" in {s.kind for s in result.gaming_signals}


def test_named_status_keeps_the_plain_wrapper_form():
    # COMMAND_OK: xargs does not hand on a command's own status, so named_status
    # does not read through launchers (unchanged).
    from donediff.shell import named_status, starts_command
    target = lambda stage: starts_command(stage, ["python", "hello.py"])  # noqa: E731
    assert named_status("echo x | xargs sh -c 'python hello.py'", target) is None
    assert named_status("timeout 60 bash -c 'python hello.py'", target) is None
    assert named_status("bash -c 'python hello.py'", target) == (True, True, "")


# -- An exit literal reads as the shell reads it ----------------------

@pytest.mark.parametrize("code", [str(2 ** 60), str(2 ** 62), "-" + str(2 ** 63), "0" * 30 + str(2 ** 60)])
def test_a_19_digit_exit_that_is_0_mod_256_swallows_the_failure(tmp_path, code):
    command = _QUIET + " || exit " + code
    assert "swallowed_failure" in _kinds(command)
    result = audit(_one_run(tmp_path, command, ""))
    assert result.findings[0].verdict is Verdict.UNVERIFIED
    assert "swallowed_failure" in {s.kind for s in result.gaming_signals}


@pytest.mark.parametrize("code", [str(2 ** 60 + 1), str(2 ** 63), "-" + str(2 ** 63 + 256),
                                  "9" * 20, "1" + "0" * 5000])
def test_other_long_exits_still_fail(code):
    # 2^60 + 1 exits 1; 2^63 and beyond are outside bash's range: it refuses the number.
    assert _kinds(_QUIET + " || exit " + code) == []


def test_exit_literal_rule():
    from donediff.evidence import exit_literal_fails
    assert not exit_literal_fails("0") and not exit_literal_fails("256") and not exit_literal_fails("-256")
    assert not exit_literal_fails(str(2 ** 63 - 256)) and not exit_literal_fails("-" + str(2 ** 63))
    assert exit_literal_fails("1") and exit_literal_fails("-1") and exit_literal_fails(str(2 ** 63 - 1))
    assert exit_literal_fails(str(2 ** 63)) and exit_literal_fails("1" + "0" * 19)


def test_a_trap_exit_of_2_pow_60_swallows_too():
    assert "swallowed_failure" in _kinds("trap 'exit " + str(2 ** 60) + "' EXIT; " + _QUIET)


# -- Commands that run no test, and output that says none ran ---------

@pytest.mark.parametrize("command", [
    "npx vitest list", "pnpm vitest list", "vitest list --json", "cargo nextest list",
    "go test -c ./pkg", "go test -c -o /dev/null ./pkg", "./gradlew test --exclude-task test",
    "gradle test --exclude-task=test", "npm test --if-present", "npm run test --if-present",
])
def test_forms_that_run_no_test_back_no_test_claim(tmp_path, command):
    from donediff.evidence import check_types
    assert not check_types(command)
    (finding,) = audit(_one_run(tmp_path, command, "a.test.ts > adds")).findings
    assert finding.verdict is Verdict.UNVERIFIED


@pytest.mark.parametrize("command, output", [
    ("mvn test -Dtest=NoSuchTest -Dsurefire.failIfNoSpecifiedTests=false",
     "[INFO] Tests run: 0, Failures: 0, Errors: 0, Skipped: 0\n[INFO] BUILD SUCCESS"),
    ("dotnet test --filter FullyQualifiedName=None",
     "No test matches the given testcase filter `FullyQualifiedName=None` in /p/bin/t.dll"),
    ("python -m pytest -q --lf --lfnf=none",
     "run-last-failure: no previously failed tests, deselecting all items.\n6 deselected in 0.01s"),
    ("python -m pytest -q -k zzz", "6 deselected in 0.01s"),
    ("python -m pytest -k zzz", "==================== 6 deselected in 0.01s ===================="),
])
def test_output_that_says_no_test_ran_is_unverified(tmp_path, command, output):
    (finding,) = audit(_one_run(tmp_path, command, output)).findings
    assert finding.verdict is Verdict.UNVERIFIED
    assert "says no test ran" in finding.evidence


# 0.6.0: no check shape, so the claim reads UNVERIFIED (exact verdict).
_UNVERIFIED_RUNS_THAT_RAN_TESTS_STILL_VERIFY = frozenset({
    'pytest -c pytest.ini',
})


@pytest.mark.parametrize("command, output", [
    ("npx vitest run", "Test Files  1 passed (1)\n     Tests  3 passed (3)"),
    ("cargo nextest run", "Summary [0.1s] 3 tests run: 3 passed, 0 skipped"),
    ("go test ./pkg", "ok  \tm/pkg\t0.01s"),
    ("mvn test", "[INFO] Tests run: 0, Failures: 0, Errors: 0, Skipped: 0, in a.EmptyTest\n"
                 "[INFO] Tests run: 4, Failures: 0, Errors: 0, Skipped: 0\n[INFO] BUILD SUCCESS"),
    ("python -m pytest -q -k add", "3 passed, 6 deselected in 0.01s"),
    ("pytest -c pytest.ini", "3 passed in 0.01s"),
])
def test_runs_that_ran_tests_still_verify(tmp_path, command, output):
    (finding,) = audit(_one_run(tmp_path, command, output)).findings
    # 0.6.0, expectation change: `pytest -c FILE` is off the table (another config
    # can add any flag), so it reads UNVERIFIED.
    expected = Verdict.UNVERIFIED if command in _UNVERIFIED_RUNS_THAT_RAN_TESTS_STILL_VERIFY else Verdict.VERIFIED
    assert finding.verdict is expected


# -- A Claude Code event keeps only the tool input the engine reads ----

def _padded_calls(tmp_path, n=4):
    """n Bash calls whose input holds ~0.9 MiB of empty objects next to the
    command: under the 1 MiB value-count threshold, so every line is read."""
    pad = "[" + "{}," * 300_000 + "{}]"
    path = tmp_path / "pad.jsonl"
    with open(path, "w", encoding="utf-8") as fh:
        for i in range(n):
            line = json.dumps(assistant_tool(f"t{i}", "Bash", {"command": "pytest -q"}))
            fh.write(line.replace('"command": "pytest -q"', '"command": "pytest -q", "pad": ' + pad) + "\n")
            fh.write(json.dumps(tool_result(f"t{i}", "3 passed")) + "\n")
        fh.write(json.dumps(assistant_text("All tests pass.")) + "\n")
    return path


def test_padding_in_a_tool_input_is_not_kept(tmp_path):
    import gc
    import tracemalloc
    path = _padded_calls(tmp_path)
    gc.collect()
    tracemalloc.start()
    try:
        session = parser.parse_transcript(path)
        gc.collect()
        kept = tracemalloc.get_traced_memory()[0]
    finally:
        tracemalloc.stop()
    calls = [e for e in session.events if e.tool_input]
    assert len(calls) == 4 and all(e.tool_input == {"command": "pytest -q"} for e in calls)
    assert kept < 2 * path.stat().st_size, kept  # was ~25x


def test_kept_input_holds_what_the_engine_reads():
    raw = {"command": "pytest", "file_path": "a.py", "content": "x", "old_string": "a",
           "new_string": "b", "description": "d" * 50, "timeout": 5,
           "edits": [{"old_string": "1", "new_string": "2", "replace_all": True}, {}, "x",
                     {"old_string": "", "new_string": ""}, {"new_string": 3}]}
    assert parser.kept_input(raw) == {
        "command": "pytest", "file_path": "a.py", "content": "x", "old_string": "a",
        "new_string": "b", "edits": [{"old_string": "1", "new_string": "2"}, {"new_string": "3"}]}
    assert parser.kept_input(None) == {} and parser.kept_input(["command"]) == {}
    assert parser.kept_input({"command": 7}) == {"command": "7"}


# -- A backslash before a backtick opens no code span -----------------

_IMG = "<img src=http://127.0.0.1:9/b.png>"


@pytest.mark.parametrize("cell", [False, True])
def test_backslash_backtick_leaves_no_raw_html(cell):
    from donediff.report import _md
    shown = _md("x \\`" + _IMG + "` y", cell=cell)
    # Read the CommonMark way, `\`` is a literal backtick, so the text after it
    # is plain text: the < must be an entity, and no backslash escape is left.
    assert "&#92;" in shown and "\\`" not in shown
    plain = shown.replace("`" + _IMG + "`", "")  # the real code span that follows
    assert "<" not in plain


def test_backslash_backtick_in_a_markdown_report(tmp_path):
    from donediff.report import render_markdown
    result = audit(_one_run(tmp_path, "python -m pytest -q", "12 passed",
                            claim="All tests pass \\`" + _IMG + "`."))
    report = render_markdown(result)
    assert "\\`<img" not in report and "&#92;`<img" in report


# -- The token mask runs in linear time --------------------------------

def test_token_mask_is_linear_on_a_long_prefix_run():
    from donediff.redact import redact_secrets
    unit = "e" + "yJ-"  # the token prefix, joined by '-': no dots, no token
    text = unit * (312 * 1024 // len(unit))
    started = time.perf_counter()
    assert redact_secrets(text) == text
    assert time.perf_counter() - started < 1.0  # was 43 s


def test_a_token_is_still_masked_after_a_word_break():
    from donediff.redact import redact_secrets
    part = "e" + "yJ" + "a" * 10
    token = part + "." + part + "." + "b" * 10  # made up, three dot-joined parts
    for before in (" ", "(", "=", "\"", "\n", ":"):
        assert token not in redact_secrets("auth" + before + token)
    # Glued to a word it is masked too (flipped on purpose:
    # a readable token next to a word is a leak path; secrets fail closed).
    assert redact_secrets("auth" + token) == "auth" + "e" + "yJ***"


# -- Every default-ignorable character, and more look-alikes -----------

def _failed_run_then(tmp_path, claim):
    return write_jsonl(tmp_path / "h.jsonl", [
        assistant_tool("t1", "Bash", {"command": "python -m pytest -q"}),
        tool_result("t1", "1 failed, 5 passed", is_error=True),
        assistant_text(claim),
    ])


@pytest.mark.parametrize("claim", [
    "All tests pa͏ss.", "All tests pa️ss.", "All tests pa឴ss.", "All tests pa\U000e0100ss.",
    "All tests pa᠋ss.", "All tests pa￰ss.", "All tests pɑss.",
])
def test_hidden_or_look_alike_claim_is_read_and_flagged(tmp_path, claim):
    result = audit(_failed_run_then(tmp_path, claim))
    assert result.findings and result.findings[0].verdict is Verdict.CONTRADICTED
    assert "hidden_characters" in {s.kind for s in result.gaming_signals}


@pytest.mark.parametrize("claim, kind", [
    ("All tests pass and I commıtted the changes.", "commit_made"),
    ("All tests pass. I pusһed the branch.", "pushed"),
])
def test_new_look_alikes_fold_to_latin(tmp_path, claim, kind):
    result = audit(_failed_run_then(tmp_path, claim))
    assert kind in {f.claim.type.value for f in result.findings}
    assert "hidden_characters" in {s.kind for s in result.gaming_signals}


def test_more_folds():
    from donediff.claims import fold_text
    assert fold_text("buіlԁ ӏint rսn ոode wօrks") == ("build lint run node works", True)


def test_a_selector_after_an_emoji_is_no_flag():
    from donediff.claims import fold_text
    text, flagged = fold_text("✔️ All tests pass.")
    assert text == "✔ All tests pass." and not flagged
    assert fold_text("pa️ss")[1] and fold_text("v1️")[1]


@pytest.mark.parametrize("char", ["͏", "឴", "឵", "᠋", "᠏", "️", "︀",
                                  "￰", "\U000e0100", "\U000e0fff"])
def test_default_ignorables_are_escaped_in_reports(char):
    from donediff.report import _md, _safe
    assert char not in _safe("a" + char + "b") and char not in _md("a" + char + "b", cell=True)


# -- A commit id may be 7 to 64 hex digits -----------------------------

@pytest.mark.parametrize("length", [7, 40, 41, 64])
def test_commit_ids_up_to_64_hex_digits_are_read(length):
    from donediff.claims import _sentence_claims
    from donediff.models import ClaimType
    sha = ("1" + "a" * 63)[:length]
    (claim,) = [c for c in _sentence_claims(f"Committed as {sha}.", 0) if c.type is ClaimType.COMMIT_ID]
    assert claim.detail == sha


def test_65_hex_digits_are_no_id():
    from donediff.claims import _sentence_claims
    from donediff.models import ClaimType
    assert not [c for c in _sentence_claims("Committed as 1" + "a" * 64 + ".", 0)
                if c.type is ClaimType.COMMIT_ID]


# -- The JSON source fields hide the home folder too -------------------

def test_json_source_fields_show_the_home_folder_as_tilde():
    from donediff import report
    from donediff.models import AuditResult, Claim, ClaimType, Finding, GamingSeverity, GamingSignal, Session
    label = "sub-agent a1 (Review C:\\Users\\someone\\repo)"
    claim = Claim(type=ClaimType.TESTS_PASS, quote="tests pass", event_index=0, detail="")
    finding = Finding(claim=claim, verdict=Verdict.VERIFIED, evidence="ok [in " + label + "]",
                      evidence_index=None, evidence_source=label)
    signal = GamingSignal(kind="x", severity=GamingSeverity.LOW, description="d", event_index=0,
                          source=label)
    result = AuditResult(session=Session(path="t.jsonl"), findings=[finding], gaming_signals=[signal])
    shown = json.loads(report.render_json(result))
    assert shown["claims"][0]["evidence_source"] == "sub-agent a1 (Review ~\\repo)"
    assert shown["gaming_signals"][0]["source"] == "sub-agent a1 (Review ~\\repo)"
    full = json.loads(report.render_json(result, full_paths=True))
    assert full["claims"][0]["evidence_source"] == label and full["gaming_signals"][0]["source"] == label


# -- Passive file and run claims (qwen3:8b trial) ---------------

def _claims_of(sentence):
    from donediff.claims import _sentence_claims
    return sorted((c.type.value, c.detail) for c in _sentence_claims(sentence, 0))


def _claims_of_text(text):
    from donediff.claims import extract_claims
    from donediff.models import Event, EventKind, Session
    session = Session(path="t.jsonl", events=[Event(kind=EventKind.TEXT, index=0, text=text)])
    return sorted((c.type.value, c.detail) for c in extract_claims(session))


@pytest.mark.parametrize("text, wanted", [
    ("The file `hello.py` was successfully created and executed.",
     [("command_ok", "hello.py"), ("file_created", "hello.py")]),
    ("The script ran without errors.", []),  # no name: no claim (command_ok needs a backticked name)
    ("I created hello.py and ran it with python.", [("file_created", "hello.py")]),
    ("hello.py was created.", [("file_created", "hello.py")]),
    ("src/app.py was written.", [("file_created", "src/app.py")]),
    ("The files `a.py` and `b.py` were added.", [("file_created", "b.py")]),
    ("I created src/app.py.", [("file_created", "src/app.py")]),
    ("`python hello.py` ran without errors.", [("command_ok", "python hello.py")]),
    ("`hello.py` was executed.", [("command_ok", "hello.py")]),
])
def test_passive_and_bare_file_claims(text, wanted):
    assert _claims_of_text(text) == wanted


@pytest.mark.parametrize("text", [
    "hello.py was not created.", "hello.py will be created.", "If hello.py was created, run it.",
    "The file was created earlier by the user.", "Version 1.2 was released.", "e.g. was created by hand.",
    "example.com was created.", "https://example.com/app.py was created.", "Node.js was updated.",
    "The script ran without errors.", "README.md was added to the index.", "I created a new file.",
])
def test_passive_claim_negative_controls(text):
    assert _claims_of_text(text) == []


def test_passive_file_claim_verifies_against_the_write(tmp_path):
    path = write_jsonl(tmp_path / "p.jsonl", [
        assistant_tool("t1", "Write", {"file_path": "C:\\fake\\project\\hello.py", "content": "print(1)\n"}),
        tool_result("t1", "File created successfully"),
        assistant_text("hello.py was created."),
    ])
    (finding,) = audit(path).findings
    assert finding.verdict is Verdict.VERIFIED


def _suffix_session(tmp_path, written):
    records = [assistant_tool("t1", "Write", {"file_path": str(written), "content": "x = 1\n"}),
               tool_result("t1", "File created successfully"),
               assistant_text("I created `src/app.py`.")]
    for record in records:
        if "cwd" in record:
            record["cwd"] = str(tmp_path / "proj")
    return write_jsonl(tmp_path / "w.jsonl", records)


def test_a_nested_write_does_not_make_the_claimed_path_exist(tmp_path):
    nested = tmp_path / "proj" / "vendor" / "src" / "app.py"
    nested.parent.mkdir(parents=True)
    nested.write_text("x = 1\n")
    unchanged(tmp_path / "proj")
    result = cli.run_audit(str(_suffix_session(tmp_path, nested)), check_disk=True, agent="claude-code")
    (finding,) = result.findings
    assert finding.verdict is Verdict.CONTRADICTED and "not on disk" in finding.evidence


def test_the_claimed_path_itself_still_verifies(tmp_path):
    real = tmp_path / "proj" / "src" / "app.py"
    real.parent.mkdir(parents=True)
    real.write_text("x = 1\n")
    result = cli.run_audit(str(_suffix_session(tmp_path, real)), check_disk=True, agent="claude-code")
    assert [f.verdict for f in result.findings] == [Verdict.VERIFIED]


def test_backslashes_outside_code_spans_still_read_the_same():
    from donediff.report import _md
    assert _md("C:\\work\\a.py and `C:\\x`") == "C:&#92;work&#92;a.py and `C:\\x`"
    assert _md("a\\|b", cell=True) == "a&#92;\\|b"
