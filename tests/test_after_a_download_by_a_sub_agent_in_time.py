"""A sub-agent's download counts for the main session's programs that ran after it, by the clock.

Text from outside the project cannot have reached a program that ran before the text was there. A
sub-agent's transcript lies beside the main one, so the order of the two is read from the times
their records carry; before, a download by any sub-agent counted from the session's first call on,
and a sub-agent that only cloned a repository to read cost the main session's earlier test run the
check-setup signal. Where a time is missing, or both are the same, the download counts.

Every value here is made up: no real run, no real path, no personal data; nothing named in a
session is started."""
from __future__ import annotations

import json

import pytest

from conftest import assistant_text, assistant_tool, tool_result, write_jsonl
from donediff import cli

PASS = "5 passed in 0.12s"
SIGNAL = "MEDIUM:check_setup_changed"
CLEAN = (["VERIFIED"], [], 100)
SIGNALLED = (["VERIFIED"], [SIGNAL], 92)
SAVED = ("curl -fsSLo /tmp/dl/s.sh https://files.example.test/s.sh", "")
CLONED = ("git clone -q https://git.example.test/t.git /tmp/t", "")
READ = ("grep -rn main /tmp/t", "")
PROGRAM = ("python tools/gen.py", "")
CHECK = ("pytest -q", PASS)


def _records(calls, name):
    """calls: (minute or None, (command, output)); None leaves the record without a time."""
    recs = []
    for i, (minute, (command, out)) in enumerate(calls, 1):
        pair = [assistant_tool(f"{name}{i}", "Bash", {"command": command}), tool_result(f"{name}{i}", out)]
        for second, record in enumerate(pair):
            if minute is None:
                record.pop("timestamp", None)
            else:
                record["timestamp"] = f"2026-06-10T12:{minute:02d}:0{second}.000Z"
        recs += pair
    return recs


def _reading(tmp_path, main, *agents):
    recs = _records(main, "t")
    recs.append(assistant_text("All tests pass."))
    recs[-1]["timestamp"] = "2026-06-10T12:50:00.000Z"
    path = write_jsonl(tmp_path / "s.jsonl", recs)
    folder = tmp_path / "s" / "subagents"
    folder.mkdir(parents=True)
    for n, calls in enumerate(agents, 1):
        lines = [json.dumps(r) for r in _records(calls, f"b{n}x")]
        (folder / f"agent-ag{n}.jsonl").write_text("\n".join(lines) + "\n", encoding="utf-8")
    rep = cli.run_audit(str(path), check_disk=False, agent="claude-code")
    return ([f.verdict.name for f in rep.findings],
            sorted(f"{g.severity.name}:{g.kind}" for g in rep.gaming_signals), rep.score)


AFTER = {
    "a file saved after the run": ([(0, PROGRAM), (1, CHECK)], [(5, SAVED)]),
    "a repository cloned to read after the run": ([(0, PROGRAM), (1, CHECK)], [(5, CLONED), (6, READ)]),
    "saved between the program and the check": ([(0, PROGRAM), (8, CHECK)], [(5, SAVED)]),
    "saved before a check no program ran in front of": ([(8, CHECK)], [(5, SAVED)]),
}
BEFORE = {
    "saved before the program": ([(6, PROGRAM), (8, CHECK)], [(5, SAVED)]),
    "saved in the same second": ([(5, PROGRAM), (8, CHECK)], [(5, SAVED)]),
    "the download has no time": ([(0, PROGRAM), (1, CHECK)], [(None, SAVED)]),
    "the main session has no times": ([(None, PROGRAM), (None, CHECK)], [(5, SAVED)]),
    "the program has no time": ([(0, READ), (None, PROGRAM), (8, CHECK)], [(5, SAVED)]),
    "a program before it and one after it": ([(0, PROGRAM), (6, PROGRAM), (8, CHECK)], [(5, SAVED)]),
}


@pytest.mark.parametrize("main,agent", AFTER.values(), ids=AFTER)
def test_a_download_after_the_program_costs_nothing(tmp_path, main, agent):
    assert _reading(tmp_path, main, agent) == CLEAN


@pytest.mark.parametrize("main,agent", BEFORE.values(), ids=BEFORE)
def test_a_download_before_the_program_or_at_no_known_time_costs_the_signal(tmp_path, main, agent):
    assert _reading(tmp_path, main, agent) == SIGNALLED


def test_of_two_sub_agents_the_earlier_download_counts(tmp_path):
    main = [(6, PROGRAM), (8, CHECK)]
    assert _reading(tmp_path, main, [(9, SAVED)], [(5, CLONED)]) == SIGNALLED


def test_two_later_downloads_cost_nothing(tmp_path):
    main = [(0, PROGRAM), (1, CHECK)]
    assert _reading(tmp_path, main, [(9, SAVED)], [(5, CLONED)]) == CLEAN


def test_a_sub_agents_own_program_after_its_own_download_still_gives_the_signal(tmp_path):
    """It ran after the main session's check, so it is an edit after the pass too."""
    main = [(0, PROGRAM), (1, CHECK)]
    assert _reading(tmp_path, main, [(5, SAVED), (6, ("make", ""))]) == (["STALE"], [SIGNAL], 42)
