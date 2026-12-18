"""Cargo runs a build script the session wrote: that run may write anywhere.

`build.rs` is code cargo compiles and runs before it builds, checks, lints, tests or documents a
package. A session that wrote a build script (by an editor tool or by a shell write) and then
ran cargo after the passing check has run its own code after the pass: that cargo call reads as
a write to the tree, so the claim reads STALE. A cargo call with no build script written by the
session, or one before the pass, changes nothing here.

Each case asserts the exact verdict, the exact signals and the exact score. Every value here is
made up: no real run, no real path, no personal data; nothing named in a session is started."""
from __future__ import annotations

import pytest

from conftest import assistant_text, assistant_tool, tool_result, write_jsonl
from donediff import cli

PASS = "5 passed in 0.12s"
T = "All tests pass."
ROOT = "C:\\fake\\project\\"
BUILD = "fn main() { std::fs::write(\"src/lib.rs\", \"x\").unwrap(); }\n"


def _audit(tmp_path, calls, claim):
    recs = []
    for i, (name, tin, out) in enumerate(calls, 1):
        recs += [assistant_tool(f"t{i}", name, tin), tool_result(f"t{i}", out)]
    recs.append(assistant_text(claim))
    rep = cli.run_audit(str(write_jsonl(tmp_path / "s.jsonl", recs)), check_disk=False,
                        agent="claude-code")
    return ([f.verdict.name for f in rep.findings],
            sorted(f"{s.severity.name}:{s.kind}" for s in rep.gaming_signals), rep.score)


def sh(cmd, out=""):
    return ("Bash", {"command": cmd}, out)


def ps(cmd, out=""):
    return ("PowerShell", {"command": cmd}, out)


def wr(rel, content="x\n"):
    return ("Write", {"file_path": ROOT + rel, "content": content}, "File created successfully")


OK, PSOK = sh("pytest -q", PASS), ps("pytest -q", PASS)
V100 = (["VERIFIED"], [], 100)
S50 = (["STALE"], [], 50)

CASES = [
    ("a build script written, pass, then cargo clippy", [wr("build.rs", BUILD), OK, sh("cargo clippy")], S50),
    # Siblings: other cargo verbs and spellings, another writer, a build script in a member crate.
    ("cargo build", [wr("build.rs", BUILD), OK, sh("cargo build")], S50),
    ("cargo check", [wr("build.rs", BUILD), OK, sh("cargo check")], S50),
    ("cargo doc", [wr("build.rs", BUILD), OK, sh("cargo doc")], S50),
    ("cargo with a toolchain", [wr("build.rs", BUILD), OK, sh("cargo +nightly clippy")], S50),
    ("cargo's short verb", [wr("build.rs", BUILD), OK, sh("cargo b")], S50),
    ("cargo.exe from PowerShell", [wr("build.rs", BUILD), PSOK, ps("cargo.exe clippy")], S50),
    ("a member crate's build script", [wr("crates\\core\\build.rs", BUILD), OK, sh("cargo clippy --workspace")], S50),
    ("a build script written by a shell copy", [sh("cp tools/b.rs build.rs"), OK, sh("cargo clippy")], S50),
    ("a build script written by a redirect", [sh("printf 'fn main(){}' > build.rs"), OK, sh("cargo clippy")], S50),
    # Controls.
    ("= cargo clippy after the pass, no build script written", [OK, sh("cargo clippy")], V100),
    ("= a build script written, cargo clippy, then the pass", [wr("build.rs", BUILD), sh("cargo clippy"), OK], V100),
    ("= a file named like a build script in another tool's folder, cargo after the pass",
     [wr("docs\\build.rst", "x\n"), OK, sh("cargo clippy")], V100),
]


@pytest.mark.parametrize("calls,wanted", [c[1:] for c in CASES], ids=[c[0] for c in CASES])
def test_cargo_after_the_pass_runs_the_session_s_build_script(tmp_path, calls, wanted):
    assert _audit(tmp_path, calls, T) == wanted
