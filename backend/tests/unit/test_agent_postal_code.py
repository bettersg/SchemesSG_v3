"""Unit tests for the town of a postal code in a chat message (#405).

Behaviour under test: chat gets OneMap's town instead of guessing one, a slow OneMap doesn't hold up the turn, and a
postal code never reaches the web search, which also finds places in China. OneMap and the web are replaced.
"""

import time
from unittest import mock

import pytest
from agent import postal_code
from agent.handler import agent_chat_message
from agent.tools import websearch


TOWNS = {"545078": "SENGKANG", "469662": "BEDOK"}


@pytest.fixture
def onemap():
    with mock.patch.object(postal_code, "PlanningAreaService") as service:
        service.return_value.get_planning_area.side_effect = TOWNS.get
        yield service


@pytest.mark.parametrize(
    ("message", "note"),
    [
        ("Where is my nearest AAC? I live at S(545078).", "OneMap lists postal code 545078 in SENGKANG."),
        ("我72岁,邮编469662,乐龄中心在哪里?", "OneMap lists postal code 469662 in BEDOK."),
        ("999999", "OneMap gave no town for 999999."),
        (
            "I live at 545078 and my mother at 469662",
            "OneMap lists postal code 545078 in SENGKANG. OneMap lists postal code 469662 in BEDOK.",
        ),
    ],
)
def test_the_note_gives_the_town_of_each_postal_code(onemap, message, note):
    assert [m.content for m in postal_code.postal_code_note(message)] == [note]


@pytest.mark.parametrize("message", ["I live in Sengkang", "Call me at 61234567", "We earn $120000 a year", ""])
def test_a_message_without_a_postal_code_is_not_looked_up(onemap, message):
    assert postal_code.postal_code_note(message) == []
    onemap.assert_not_called()


def test_a_slow_onemap_does_not_hold_up_the_turn(onemap):
    onemap.return_value.get_planning_area.side_effect = lambda _code: time.sleep(0.5)
    started = time.perf_counter()
    with mock.patch.object(postal_code, "LOOKUP_TIMEOUT_S", 0.05):
        [note] = postal_code.postal_code_note("545078")

    assert note.content == "OneMap gave no town for 545078."
    assert time.perf_counter() - started < 0.4


def test_chat_can_log_in_to_onemap():
    secrets = agent_chat_message.__firebase_endpoint__.secretEnvironmentVariables
    assert "ONEMAP_EMAIL_PASSWORD" in {secret["key"] for secret in secrets}


def test_a_web_search_and_its_log_get_no_postal_code():
    with (
        mock.patch.object(websearch, "DuckDuckGoSearchResults") as search,
        mock.patch.object(websearch, "logger") as logger,
    ):
        search.return_value.invoke.return_value = []
        result = websearch._duckduckgo_web_search_sync("active ageing centre 545078 Sengkang phone 61234567")

    search.return_value.invoke.assert_called_once_with("active ageing centre Sengkang phone 61234567")
    assert "545078" not in str(logger.mock_calls) + str(result)
