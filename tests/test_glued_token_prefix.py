"""A prefixed token glued to the text before it is still masked.

Every token below is built from parts at run time, so no literal in the
tree looks like a key.
"""

from __future__ import annotations

import json

from donediff.redact import redact_secrets


def _token(prefix: str) -> str:
    return "".join((prefix, "Zq7Zq7Zq", "7Zq7Zq7Z", "q7Zq7Zq7", "Zq7Z"))


def test_token_after_json_escaped_newline_is_masked():
    token = _token("ghp_")
    # One transcript line as it sits on disk: the newline inside the
    # string is the two characters backslash and n.
    line = json.dumps({"type": "tool_result", "content": "output\n" + token})
    assert "\\n" + token in line
    out = redact_secrets(line)
    assert token not in out
    assert "\\nghp_***" in out


def test_token_after_escaped_tab_and_return_is_masked():
    token = _token("glpat-")
    for escape in ("\\t", "\\r"):
        out = redact_secrets("value" + escape + token)
        assert token not in out
        assert out.endswith(escape + "glpat-***")


def test_token_after_url_encoded_equals_is_masked():
    token = _token("sk_live_")
    for sep in ("%3D", "%3d"):
        out = redact_secrets("https://example.invalid/cb?key" + sep + token)
        assert token not in out
        assert out.endswith(sep + "sk_live_***")


def test_token_after_underscore_name_is_masked():
    token = _token("ghp_")
    out = redact_secrets("GITHUB_TOKEN_" + token)
    assert token not in out
    assert out.endswith("TOKEN_ghp_***")


def test_prefix_inside_an_ordinary_word_stays_readable():
    text = "".join(("ta", "sk-", "description-of-the-change"))
    assert redact_secrets(text) == text


def _aws_key_id(prefix: str) -> str:
    """An AWS key id's real shape: the prefix and 16 capitals or digits."""
    return "".join((prefix, "Q7ZQ", "7ZQ7", "ZQ7Z", "Q7ZQ"))


def test_capital_words_after_underscore_stay_readable():
    for name in ("EAST_ASIA_PACIFIC_REGION", "SOUTH_ASIA_DEFAULT_ZONE_NAME",
                 "OLD_AKIA_ROTATION_REMINDER_TEXT"):
        assert redact_secrets(name) == name, name


def test_aws_key_id_after_underscore_is_still_masked():
    for prefix in ("AKIA", "ASIA"):
        token = _aws_key_id(prefix)
        out = redact_secrets("AWS_KEY_" + token)
        assert token not in out, prefix
        assert out == "AWS_KEY_" + prefix + "***", prefix
