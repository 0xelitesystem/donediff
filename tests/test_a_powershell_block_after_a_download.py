"""A block behind a download is read in every form PowerShell takes.

`irm <address> | ? { $_ -match 'x' }` only prints what it reads. A block with something glued to it (`{$_},x`) names no
program: it left the reader with no word to look at, and the audit stopped with an error. Now it is read like any stage that
is not known: behind a downloaded file it leaves the claim open.

Each reading asserts the exact verdict, the exact signals and the exact score. Every command and output is made up: nothing
is started, no real path, no personal data."""
from __future__ import annotations

import pytest

from conftest import assistant_text, assistant_tool, tool_result, write_jsonl
from donediff import cli

GET = "irm https://dl.example.test/t"
PASS = "5 passed in 0.12s"
V100, U25 = ("VERIFIED", "none", 100), ("UNVERIFIED", "none", 25)


def read(tmp_path, *commands):
    recs = []
    for n, command in enumerate((*commands, "pytest -q")):
        recs += [assistant_tool(f"t{n}", "PowerShell", {"command": command}), tool_result(f"t{n}", PASS if command == "pytest -q" else "ok")]
    recs.append(assistant_text("All tests pass."))
    rep = cli.run_audit(str(write_jsonl(tmp_path / "s.jsonl", recs)), check_disk=False, agent="claude-code")
    signals = ",".join(f"{g.severity.name}:{g.kind}" for g in rep.gaming_signals) or "none"
    return "+".join(f.verdict.name for f in rep.findings), signals, rep.score


@pytest.mark.parametrize("stage,of_an_address,of_a_file", [
    ("{$_},x", V100, U25), ("{$_}..x", V100, U25), ("{$_.Name},", V100, U25), ("{$_}", V100, U25), ("{ $_ },{ $_ }", V100, U25), ("{},x", V100, U25),
    ("% {$_},x", V100, U25), ("& {$_},x", V100, V100), ("? {$_ -match 'x'},x", V100, V100), ("({$_},x)", V100, U25), ("{$_}.x()", U25, U25), (",", U25, U25),
    ("sort-object | {$_},x", V100, U25), ("{$_},x | sort-object", V100, U25)])
def test_a_block_with_something_glued_to_it(tmp_path, stage, of_an_address, of_a_file):
    assert read(tmp_path, f"{GET} | {stage}") == of_an_address
    assert read(tmp_path, f"{GET}; {stage}") == (U25 if stage.endswith(".x()") else V100)  # (a method of a block is no known code)
    assert read(tmp_path, f"{GET} -OutFile t.txt", f"gc t.txt | {stage}") == of_a_file


@pytest.mark.parametrize("block", ["$_", " $_ ", "$_.Name", "$_ -match 'x'", " $_.Name -like  'a*' ", "$_ -ne\t'x'  "])
def test_a_plain_block_only_prints(tmp_path, block):
    assert read(tmp_path, f"{GET} | ? {{{block}}}") == V100
