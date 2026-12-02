import io
import sys
from pathlib import Path

from dotenv import dotenv_values


sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "scripts"))

import pull_secrets as ps  # noqa: E402


def test_replaces_secret_lines_and_keeps_everything_else():
    text = (
        "# Azure\n"
        "AZURE_OPENAI_ENDPOINT_SEA = https://sea.example\n"
        "AZURE_OPENAI_API_KEY_SEA = stale\n"
        "export SLACK_BOT_TOKEN=old\n"
        "\n"
        "SLACK_CHANNEL_ID=C1\n"
        "SLACK_BOT_TOKEN=duplicate\n"
    )
    out = ps.merge(text, {"AZURE_OPENAI_API_KEY_SEA": "new-sea", "SLACK_BOT_TOKEN": "new-bot", "CURSOR_SECRET": "c"})

    assert out.splitlines()[:2] == ["# Azure", "AZURE_OPENAI_ENDPOINT_SEA = https://sea.example"]
    assert "SLACK_CHANNEL_ID=C1" in out.splitlines()
    assert out.count("SLACK_BOT_TOKEN=") == 1
    assert dotenv_values(stream=io.StringIO(out)) == {
        "AZURE_OPENAI_ENDPOINT_SEA": "https://sea.example",
        "AZURE_OPENAI_API_KEY_SEA": "new-sea",
        "SLACK_BOT_TOKEN": "new-bot",
        "SLACK_CHANNEL_ID": "C1",
        "CURSOR_SECRET": "c",
    }


def test_replaces_a_multi_line_quoted_value_whole():
    text = 'FB_PRIVATE_KEY="-----BEGIN KEY-----\nabc\n-----END KEY-----\n"\nFB_PROJECT_ID=p\n'
    out = ps.merge(text, {"FB_PRIVATE_KEY": "new"})
    assert dotenv_values(stream=io.StringIO(out)) == {"FB_PRIVATE_KEY": "new", "FB_PROJECT_ID": "p"}


def test_values_round_trip_exactly():
    values = {
        "REAL_NEWLINES": "-----BEGIN-----\nabc\n-----END-----\n",
        "ESCAPED_NEWLINES": "-----BEGIN-----\\nabc\\n-----END-----\\n",
        "AWKWARD": 'has "quotes" # and a hash and spaces',
    }
    assert dotenv_values(stream=io.StringIO(ps.merge("", values))) == values


def test_keeps_another_keys_multi_line_value_verbatim():
    text = "NOTES='first\nTOKEN=old\nlast'\nTOKEN=stale\n"
    out = ps.merge(text, {"TOKEN": "new"})
    assert out.startswith("NOTES='first\nTOKEN=old\nlast'\n")
    assert dotenv_values(stream=io.StringIO(out)) == {"NOTES": "first\nTOKEN=old\nlast", "TOKEN": "new"}


def test_carriage_returns_round_trip():
    values = {"CRLF": "line1\r\nline2", "CR": "a\rb"}
    assert dotenv_values(stream=io.StringIO(ps.merge("", values))) == values
