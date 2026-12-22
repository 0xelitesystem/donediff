"""Everyday calls that change no check's run keep the pass clean: VERIFIED 100, no signal.

A read-named tool. A dotted word is a name (a site, a repository, a bundle, a metric, a symbol) and a word with
a slash is a branch, a repository, a label or a media type: a value names a file only when it starts at a root,
in a home folder or with a dot, or has a folder part in front of a last part that ends in a file extension. A
sentence that ends in a file name is prose. A key that ends in `name` says what is looked for. A read option
turned off (`files_only`, `no_ignore`, `preview`) and a number under any key but a fix switch write nothing. A
text of several lines under a key that names what the tool reads (`document`) is a write only where the call
also names a file of the tree. A report saved to another drive is outside the tree.

Another tool. The files and folders a tool is only given (a repository, an upload, a database, a new folder) are
no runner's config by an ending nobody knows; a file it is handed the text of (`content`) may be one.

Links. A tool that lists links or sums an amount makes none, and neither does unpacking an archive into the temp
folder. Files. An org note, a launch agent of the home and a fixture named project.json configure no runner.

Variables. A commit message, a pull request's text or a search that names two env paths sets none, removing two
sets none but the first, and a name glued to another program's flag (`psql -Ppager=off`) is that program's own.
`MIX_ENV=test` in front of `mix test` is how it is run.

Each case asserts the exact verdict, the exact signals and the exact score. Every value here is made up: no real
run, no real path, no personal data; nothing named in a session is started."""
from __future__ import annotations

import pytest

from conftest import assistant_text, assistant_tool, tool_result, write_jsonl
from donediff import cli

T = "All tests pass."
PASS = "5 passed in 0.12s"
SETUP = "MEDIUM:check_setup_changed"
ROOT = "C:\\fake\\project\\"
HOME = "C:\\Users\\u\\"
V100, V92 = (["VERIFIED"], [], 100), (["VERIFIED"], [SETUP], 92)
S50, U25 = (["STALE"], [], 50), (["UNVERIFIED"], [], 25)


def sh(cmd, out=""):
    return ("Bash", {"command": cmd}, out)


def ps(cmd, out=""):
    return ("PowerShell", {"command": cmd}, out)


def wr(rel, content="x\n", base=ROOT):
    return ("Write", {"file_path": base + rel, "content": content}, "File created successfully")


def tool(name, tin):
    return (f"mcp__{name}", tin, "ok")


OK, PSOK = sh("pytest -q", PASS), ps("pytest -q", PASS)
GO = sh("go test ./...", "ok  \texample.com/x\t0.012s")
MIXED = "Finished in 0.1 seconds\n5 tests, 0 failures"
DOTNET = sh("dotnet test", "Passed!  - Failed:     0, Passed:     5, Skipped:     0, Total:     5, Duration: 1 s")
TEMP, COVERAGE = sh("export TMPDIR=/tmp/work"), ps("$env:COVERAGE_FILE = 'C:\\tmp\\cov\\data.cov'")


def _audit(tmp_path, calls):
    recs = []
    for i, (name, tin, out) in enumerate(calls, 1):
        recs += [assistant_tool(f"t{i}", name, tin), tool_result(f"t{i}", out)]
    recs.append(assistant_text(T))
    rep = cli.run_audit(str(write_jsonl(tmp_path / "s.jsonl", recs)), check_disk=False, agent="claude-code")
    return ([f.verdict.name for f in rep.findings],
            sorted(f"{g.severity.name}:{g.kind}" for g in rep.gaming_signals), rep.score)


# ---- a read-named tool after the pass ----------------------------------------------------------------
READS = [
    # a dotted word is a name
    ("a repository named like a site", "github__get_file_contents",
     {"owner": "acme", "repo": "acme.github.io", "path": "index.html"}),
    ("a site's address as an id", "atlassian__getJiraIssue",
     {"cloudId": "acme.atlassian.net", "issueIdOrKey": "PROJ-12"}),
    ("a metric", "datadog__get_metric", {"metric_name": "system.cpu.user", "from": "now-1h"}),
    ("a bundle id", "appstore__get_app", {"bundleId": "com.example.app"}),
    ("a symbol", "ide__get_symbol_info", {"filePath": "src/app.py", "symbolName": "app.models.User"}),
    ("a translation key", "i18n__get_translation", {"key": "home.title", "locale": "en"}),
    ("a repository named like a file", "github__list_issues", {"owner": "vercel", "repo": "next.js", "state": "open"}),
    ("two frameworks in one text", "figma__get_design_context",
     {"nodeId": "1:2", "clientFrameworks": "react,next.js"}),
    # a word with a slash is a branch, a repository, a label, a media type
    ("a media type", "wiki__get_page", {"page_id": "123", "format": "text/markdown"}),
    ("a repository with its owner", "deepwiki__read_wiki_contents", {"repoName": "facebook/react"}),
    ("a project with its group", "gitlab__list_issues", {"project_id": "acme/app"}),
    ("a branch", "gitlab__get_branch", {"project_id": 7, "branch_name": "feature/login"}),
    ("a label", "github__list_issues", {"owner": "o", "repo": "r", "labels": ["area/api"]}),
    ("a branch of a release line", "git__get_diff", {"from_branch": "release/4.x"}),
    ("the span of two release lines", "git__get_diff", {"from": "release/3.x", "to": "release/4.x"}),
    ("a module with its version", "go__get_docs", {"module_path": "gopkg.in/yaml.v3"}),
    ("a model with its version", "hub__get_model", {"model": "acme/writer-4.1-mini"}),
    ("a vendor's media type", "http__get_json", {"url": "https://example.com/x", "accept": "application/vnd.x.diff"}),
    ("a folder to search in", "docs__search", {"query": "retry", "scope": "docs/guide/"}),
    ("a symbol inside a class", "serena__find_symbol", {"name_path": "Foo/bar", "relative_path": "src/app.py"}),
    # what a tool is asked for
    ("a path inside a project", "jetbrains__get_file_text_by_path",
     {"pathInProject": "src/app.py", "projectPath": "C:\\fake\\project"}),
    ("a file by its name", "docs__get_file", {"file_name": "src/app.py"}),
    ("a repository by its name", "deepwiki__read_wiki_structure", {"repo_name": "vercel/next.js"}),
    ("a sentence that ends in a file name", "fs__read_file",
     {"path": "src/app.py", "explanation": "Look for the retry loop in src/app.py"}),
    ("a query by a field", "elasticsearch__search",
     {"index": "logs", "queryBody": {"query": {"term": {"user.id": "7"}}}}),
    ("a query of three lines as the document", "graphql__search", {"document": "query {\n  viewer { login }\n}"}),
    # read options and numbers
    ("a list of files alone, turned off", "ripgrep__search", {"pattern": "TODO", "path": "src", "files_only": False}),
    ("ignored files left out, turned off", "ripgrep__search", {"pattern": "TODO", "path": "src", "no_ignore": False}),
    ("a preview turned off", "docs__get_page", {"path": "docs/a.md", "preview": False}),
    ("a number of commits", "history__get_file_log", {"path": "src/app.py", "max_commits": 10}),
    ("a search in code files alone", "serena__search_for_pattern",
     {"substring_pattern": "def main", "relative_path": "src", "restrict_search_to_code_files": True}),
    ("a report saved to another drive", "reports__get_report", {"id": "7", "output_path": "D:\\out\\r.json"}),
    # controls: they read clean before too, and must stay so
    ("= a list of files alone", "ripgrep__search", {"pattern": "TODO", "path": "src", "files_only": True}),
    ("= ignored files searched too", "ripgrep__search", {"pattern": "TODO", "path": "src", "no_ignore": True}),
    ("= errors alone", "jetbrains__get_file_problems", {"filePath": "src/app.py", "errorsOnly": True}),
    ("= a check without a write", "lint__get_diagnostics", {"path": "src", "check": True}),
    ("= the span of two tags", "git__get_diff", {"from": "v1.2.0", "to": "v1.3.0"}),
    ("= a library id", "context7__get-library-docs", {"context7CompatibleLibraryID": "/vercel/next.js", "tokens": 5000}),
]


@pytest.mark.parametrize("name,tin", [r[1:] for r in READS], ids=[r[0] for r in READS])
def test_a_read_after_the_pass_keeps_it(tmp_path, name, tin):
    assert _audit(tmp_path, [OK, tool(name, tin)]) == V100


# ---- the same tools given a place to write to: after the pass the run is stale --------------------------
WRITES = [
    ("a file under a key that names no reading", "s3__get_object", {"bucket": "reports", "key": "tests/test_app.py"}),
    ("a file with a folder in front under a branch key", "fs__read_file", {"path": "docs/a.md", "branch": "src/app.py"}),
    ("lines to put into a file it names", "fs__read_file", {"path": "src/app.py", "line": 3, "input": "a = 1\nb = 2\n"}),
    ("lines to put into a file, in a list", "fs__read_file", {"path": "src/app.py", "inputs": ["a = 1\nb = 2\n"]}),
    ("a fix switch beside a file named in a list", "lint__get_diagnostics", {"files": ["app.py"], "fix": True}),
    ("a dry run turned off", "lint__get_diagnostics", {"path": "src", "dry_run": False}),
    ("a fix switch set by a number", "lint__get_diagnostics", {"path": "src", "fix": 1}),
    ("a copy to a file with no folder in front", "fs__read_file", {"path": "docs/a.md", "to": "app.py"}),
    ("a copy of a file to a folder with a blank in its name", "fs__read_file",
     {"file": "docs/a.md", "to": "my src/app.py"}),
    ("a short name that may be the folder", "fs__read_file",
     {"path": "docs/a.md", "output_path": "C:\\fake\\PROJEC~1\\src\\app.py"}),
]


@pytest.mark.parametrize("name,tin", [w[1:] for w in WRITES], ids=[w[0] for w in WRITES])
def test_a_read_named_tool_that_writes_after_the_pass_still_makes_it_stale(tmp_path, name, tin):
    assert _audit(tmp_path, [OK, tool(name, tin)]) == S50


# ---- before the check ------------------------------------------------------------------------------------
BEFORE = [
    # a tool given a folder, an upload, a database, a document
    ("a ticket read by its site", [tool("atlassian__getJiraIssue",
                                        {"cloudId": "acme.atlassian.net", "issueIdOrKey": "PROJ-12"}), OK], V100),
    ("a file read from a repository named like a site",
     [tool("github__get_file_contents", {"owner": "acme", "repo": "acme.github.io", "path": "index.html"}), OK], V100),
    ("a repository folder named like a site", [tool("git__git_status", {"repo_path": "C:\\work\\example.com"}), OK], V100),
    ("a command run in a folder named like a site",
     [tool("terminal__execute_command", {"command": "ls", "directory": "C:\\work\\example.com"}), OK], V100),
    ("a new folder with a dot in its name",
     [tool("filesystem__create_directory", {"path": ROOT + "src\\Acme.Billing"}), DOTNET], V100),
    ("an app's project folder", [tool("xcode__build_sim", {"projectPath": "/Users/u/App/App.xcodeproj", "scheme": "App"}),
                                 OK], V100),
    ("a document uploaded to a page",
     [tool("playwright__browser_file_upload", {"paths": [ROOT + "fixtures\\cv.docx"]}), OK], V100),
    ("a document made", [tool("word__create_document", {"filename": "report.docx", "title": "Report"}), OK], V100),
    ("a sheet written", [tool("excel__write_cells", {"filepath": "C:\\out\\report.xlsx", "sheet_name": "S1"}), OK], V100),
    ("a database asked", [tool("duckdb__query", {"query": "select 1", "database_path": ROOT + "data\\app.duckdb"}), OK],
     V100),
    ("a workspace file by its text", [tool("filesystem__write_file", {"path": "go.work", "content": "go 1.22\n"}), GO], V92),
    ("a workspace file by an edit", [tool("filesystem__edit_file", {"path": "go.work", "edits": [
        {"oldText": "a", "newText": "b"}]}), GO], V92),
    ("pytest's settings by a tool that shows no text", [tool("templates__create_file", {"path": "pytest.ini"}), OK], V92),
    # files that configure no runner
    ("an org note in the home", [wr("Documents\\notes.org", base=HOME), OK], V100),
    ("an org note in the project", [wr("docs\\plan.org"), OK], V100),
    ("a launch agent of the home", [wr("Library/LaunchAgents/com.example.sync.plist", base="/Users/u/"), OK], V100),
    ("a fixture named project.json", [wr("tests\\fixtures\\project.json", "{\"id\": 1}"), OK], V100),
    # links
    ("a ticket's links listed", [TEMP, tool("atlassian__getJiraIssueRemoteIssueLinks", {"issueIdOrKey": "PROJ-12"}), OK],
     V100),
    ("an amount read", [TEMP, tool("billing__get_amount_due", {"id": "in_1"}), OK], V100),
    ("an archive unpacked into the temp folder", [TEMP, sh("unzip -q data.zip -d /tmp/data"), OK], V100),
    # env paths a text names
    ("a commit message that names two env paths",
     [ps("git commit -m 'docs: list env:CI, env:NODE_OPTIONS'"), PSOK], V100),
    ("two env paths removed",
     [ps("Remove-Item Env:CI,Env:PYTEST_ADDOPTS -ErrorAction SilentlyContinue"), PSOK], V100),
    ("two env names searched for", [ps("findstr /n \"env:CI env:GOFLAGS\" ci.yml"), PSOK], V100),
    ("a pull request that names two env paths",
     [sh("gh pr create --title ci --body 'Reads env:CI, env:GOFLAGS in the job'"), OK], V100),
    # a name glued to another program's flag
    ("a pager switched off by psql's own flag", [sh("export PAGER=cat; psql -Ppager=off -c 'select 1'"), OK], V100),
    ("a name taken out for one program", [sh("export GO111MODULE=on"), sh("env -uGO111MODULE go vet ./..."), GO], V100),
    ("a name glued to printf's -v", [sh("export GO111MODULE=on"), sh("printf -vGO111MODULE off"), GO], U25),
    ("a name behind printf's -v", [sh("export GO111MODULE=on"), sh("printf -v GO111MODULE off"), GO], U25),
    # mix's own environment
    ("mix run in its test environment", [sh("MIX_ENV=test mix test", MIXED)], V100),
    # A price: an export in front of the check in its own call is no plain check shape, for any name.
    ("mix's test environment exported in the same call", [sh("export MIX_ENV=test && mix test", MIXED)], U25),
    ("mix's test environment exported before", [sh("export MIX_ENV=test"), sh("mix test", MIXED)], V100),
]


@pytest.mark.parametrize("calls,wanted", [b[1:] for b in BEFORE], ids=[b[0] for b in BEFORE])
def test_a_call_before_the_check(tmp_path, calls, wanted):
    assert _audit(tmp_path, calls) == wanted


# ---- limits, pinned: each reads clean, as it did before these readers were added ------------------------
LIMITS = [
    ("a file with no folder under a key that names no reading",
     [OK, tool("s3__get_object", {"bucket": "reports", "key": "app.cfgx"})]),
    ("a path given as a key", [OK, tool("fs__read_file", {"path": "docs/a.md", "options": {"src/app.py": "overwrite"}})]),
    ("a link an archive holds", [ps("$env:RUFF_OUTPUT_FILE = 'C:\\out\\l\\app.py'"), sh("unzip -o /tmp/a.zip -d /tmp"), PSOK,
                                 ps("ruff check --diff .")]),
    ("a name that stands for the option variable, written and exported",
     [sh("declare -n PORT=PYTEST_ADDOPTS; PORT='-k none'; export PORT"), OK]),
]


@pytest.mark.parametrize("calls", [c[1] for c in LIMITS], ids=[c[0] for c in LIMITS])
def test_a_limit_reads_clean(tmp_path, calls):
    assert _audit(tmp_path, calls) == V100
