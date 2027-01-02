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


TOWN = (
    "If {} is the postal code of an address they gave, it is in {} (from OneMap). If it is a case number, a reference or "
    "an amount, it says nothing about where they are: do not use or mention its town."
)
NO_TOWN = (
    "OneMap gave no town for {}. If it is the postal code of an address they gave, do not guess its town: ask for it."
)
TOWNS = {"545078": "SENGKANG", "469662": "BEDOK"}


@pytest.fixture
def onemap():
    with mock.patch.object(postal_code, "PlanningAreaService") as service:
        service.return_value.get_planning_area.side_effect = TOWNS.get
        yield service


@pytest.mark.parametrize(
    ("message", "note"),
    [
        (
            "Where is my nearest AAC? I live at S(545078).",
            TOWN.format("545078", "SENGKANG"),
        ),
        ("我72岁,邮编469662,乐龄中心在哪里?", TOWN.format("469662", "BEDOK")),
        (
            "I live at 545078 and my mother at 469662",
            TOWN.format("545078", "SENGKANG") + " " + TOWN.format("469662", "BEDOK"),
        ),
    ],
)
def test_the_note_gives_the_town_of_each_postal_code(onemap, message, note):
    assert [m.content for m in postal_code.postal_code_note(message)] == [note]


def test_a_number_without_a_town_tells_chat_not_to_guess(onemap):
    [note] = postal_code.postal_code_note("We earn 120000 a year")

    assert note.content == NO_TOWN.format("120000")


@pytest.mark.parametrize(
    "message",
    ["I live in Sengkang", "Call me at 61234567", "We earn $120000 a year", "I'm at 1.352083, 103.819836", ""],
)
def test_a_message_without_a_postal_code_is_not_looked_up(onemap, message):
    assert postal_code.postal_code_note(message) == []
    onemap.assert_not_called()


def test_a_long_list_of_numbers_is_not_looked_up_in_full(onemap):
    postal_code.postal_code_note("545078 469662 730900 310170 520123")

    assert onemap.return_value.get_planning_area.call_count == 3


def test_a_slow_onemap_does_not_hold_up_the_turn(onemap):
    onemap.side_effect = lambda: time.sleep(0.5)  # the login, which comes before the lookup
    started = time.perf_counter()
    with mock.patch.object(postal_code, "LOOKUP_TIMEOUT_S", 0.05):
        [note] = postal_code.postal_code_note("545078")

    assert time.perf_counter() - started < 0.4
    assert note.content == NO_TOWN.format("545078")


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
