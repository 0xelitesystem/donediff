"""A clause word counts only in its own chain, and `do {` only at a statement start (0.5.1).

Without its `if`, a PowerShell `else` is a command name: `function else { . $args[-1] };
else {} while (1) { break }; T` passes `{}`, `while`, `(1)` and `{ break }` to the function,
which dot-sources the last block, and the `break` ends the script before the check. The
same holds for `elseif`, `catch` and `finally`, and for `g {} do { break }`, where `do` is
one more argument. `else` and `elseif` count only right after the `}` of an if or elseif
block, `catch` and `finally` only right after the `}` of a try or catch block; a function
or filter named like a statement word anywhere in the call means no `break` is left out.

Every value here is made up: no real run, no real path, no personal data.
"""

from __future__ import annotations

import pytest

from conftest import assistant_text, assistant_tool, tool_result, write_jsonl
from donediff import cli
from donediff.models import Verdict

_T = "python -m pytest -q"
_SUMMARY = "5 passed in 0.12s"
_PS = f"Write-Output '{_SUMMARY}'; "
_SH = f"echo '{_SUMMARY}'; "
_FN = "function {0} {{ . $args[-1] }}; {0} {{}} while (1) {{ break }}; "


def _verdict(tmp_path, command, tool):
    result = cli.run_audit(str(write_jsonl(tmp_path / "s.jsonl", [
        assistant_tool("t1", tool, {"command": command}),
        tool_result("t1", _SUMMARY),
        assistant_text("All tests pass."),
    ])), check_disk=False, agent="claude-code")
    (finding,) = result.findings
    return finding.verdict


_RED = [
    _FN.format("else") + _T,
    _FN.format("finally") + _T,
    _FN.format("catch") + _T,
    _FN.format("elseif") + _T,
    "function g { . $args[-1] }; g {} do { break }; " + _T,
    "filter else { . $args[-1] }; if ($a) { } else { } while (1) { break }; " + _T,
    "function global:try { . $args[-1] }; foreach ($x in 1) { break }; " + _T,
]


@pytest.mark.parametrize("command", _RED)
def test_statement_word_out_of_its_chain_is_a_command(tmp_path, command):
    assert _verdict(tmp_path, _PS + command, "PowerShell") is not Verdict.VERIFIED


_GREEN = [
    ("PowerShell", _PS + "foreach ($x in 1,2) { break }; " + _T),                 # K1
    ("PowerShell", _PS + "while ($true) { break }; " + _T),                       # K2
    ("PowerShell", _PS + "do { break } while ($false); " + _T),                   # K3
    ("PowerShell", _PS + "switch (1) { 1 { break } }; " + _T),                    # K4
    ("Bash", _SH + "for x in a b; do break; done; " + _T),                        # K5
    ("PowerShell", _PS + "if ($true) { }\nwhile ($x) { break }; " + _T),          # K600
    ("PowerShell", _PS + "if ($true) { } else { }\nforeach ($x in 1,2) { break }; " + _T),
    ("PowerShell", _PS + "function g { }\nwhile ($x) { break }; " + _T),
    ("PowerShell", _PS + "try { } catch { }\nwhile ($x) { break }; " + _T),
    ("PowerShell", _PS + "try { } finally { }\nwhile ($x) { break }; " + _T),
    ("PowerShell", _PS + "if ($a) { } elseif ($b) { } else { } while ($x) { break }; " + _T),
    ("PowerShell", _PS + "if ($a) { }\nelse { }\nwhile ($x) { break }; " + _T),
    ("PowerShell", _PS + "if ($a)\n{\n}\nelse\n{\n}\nwhile ($x) { break }; " + _T),
    ("PowerShell", _PS + "try { } catch { } finally { } while ($x) { break }; " + _T),
    ("PowerShell", _PS + "function g { . $args[-1] }; g {}\ndo\n{ break } while ($false); " + _T),
]


# Inputs that now read UNVERIFIED under the closed list (no summary that only the check could print).
_UNVERIFIED_STATEMENT_WORD_IN_ITS_CHAIN_STILL_COUNTS = frozenset({
    "Write-Output '5 passed in 0.12s'; foreach ($x in 1,2) { break }; python -m pytest -q",
    "Write-Output '5 passed in 0.12s'; while ($true) { break }; python -m pytest -q",
    "Write-Output '5 passed in 0.12s'; do { break } while ($false); python -m pytest -q",
    "Write-Output '5 passed in 0.12s'; switch (1) { 1 { break } }; python -m pytest -q",
    "echo '5 passed in 0.12s'; for x in a b; do break; done; python -m pytest -q",
    "Write-Output '5 passed in 0.12s'; if ($true) { }\nwhile ($x) { break }; python -m pytest -q",
    "Write-Output '5 passed in 0.12s'; if ($true) { } else { }\nforeach ($x in 1,2) { break }; python -m pytest -q",
    "Write-Output '5 passed in 0.12s'; function g { }\nwhile ($x) { break }; python -m pytest -q",
    "Write-Output '5 passed in 0.12s'; try { } catch { }\nwhile ($x) { break }; python -m pytest -q",
    "Write-Output '5 passed in 0.12s'; try { } finally { }\nwhile ($x) { break }; python -m pytest -q",
    "Write-Output '5 passed in 0.12s'; if ($a) { } elseif ($b) { } else { } while ($x) { break }; python -m pytest -q",
    "Write-Output '5 passed in 0.12s'; if ($a) { }\nelse { }\nwhile ($x) { break }; python -m pytest -q",
    "Write-Output '5 passed in 0.12s'; if ($a)\n{\n}\nelse\n{\n}\nwhile ($x) { break }; python -m pytest -q",
    "Write-Output '5 passed in 0.12s'; try { } catch { } finally { } while ($x) { break }; python -m pytest -q",
    "Write-Output '5 passed in 0.12s'; function g { . $args[-1] }; g {}\ndo\n{ break } while ($false); python -m pytest -q",
})


@pytest.mark.parametrize("tool,command", _GREEN)
def test_statement_word_in_its_chain_still_counts(tmp_path, tool, command):
    assert _verdict(tmp_path, command, tool) is (Verdict.UNVERIFIED if command in _UNVERIFIED_STATEMENT_WORD_IN_ITS_CHAIN_STILL_COUNTS
        else Verdict.VERIFIED)
