"""Unit tests for what chat does with a postal code (#405).

Behaviour under test: the search looks the town up on OneMap instead of using one the model guessed, chat hears which
town was used, a slow OneMap doesn't hold up the turn, and a postal code never reaches the web search, which also finds
places in China. OneMap, the scheme search and the web are replaced.
"""

import time
from unittest import mock

import pytest
from agent import postal_code
from agent.handler import agent_chat_message
from agent.tools import search, websearch
from agent.tools.search import SchemeSearchToolInput, search_schemes_tool


TOWNS = {"545078": "SENGKANG", "469662": "BEDOK", "629834": "PIONEER"}


@pytest.fixture
def onemap():
    with mock.patch.object(postal_code, "PlanningAreaService") as service:
        service.return_value.get_planning_area.side_effect = TOWNS.get
        yield service


@pytest.fixture
def searched(onemap):
    """Run the search tool. Returns the town it searched with, and what the model reads."""
    with mock.patch.object(search, "FirebaseManager"), mock.patch.object(search, "QueryHandler") as handler:
        predict = handler.return_value.predict_for_agent
        predict.side_effect = lambda _params: {"data": []}

        def run(**args):
            result = search_schemes_tool.invoke({"queries": ["senior activities"], **args})
            return predict.call_args.args[0].town, result

        yield run


def test_the_search_uses_onemaps_town_even_when_the_model_guessed_another(searched):
    town, result = searched(postal_code="545078", town="SERANGOON")

    assert town == "SENGKANG"
    assert result["town_of_postal_code"].startswith("SENGKANG, from OneMap. Say that you used it")
    assert "best three of these in SENGKANG" in result["if_they_asked_where_to_go"]


@pytest.mark.parametrize("code", ["999999", "629834"])  # not on OneMap, and an area where almost nobody lives
def test_without_a_town_from_onemap_chat_asks_instead_of_guessing(searched, code):
    town, result = searched(postal_code=code, town="SERANGOON")

    assert town is None
    assert result["town_of_postal_code"] == "OneMap gave none. Do not guess it: ask for it."
    assert "wherever they are" in result["if_they_asked_where_to_go"]


def test_a_search_without_a_postal_code_keeps_its_town_and_asks_onemap_nothing(searched, onemap):
    town, result = searched(town="BEDOK")

    assert town == "BEDOK"
    assert "town_of_postal_code" not in result
    onemap.assert_not_called()


@pytest.mark.parametrize(
    ("given", "kept"),
    [
        ("545078", "545078"),
        ("S(545078)", "545078"),
        ("$120000", None),
        ("1.352083", None),
        ("61234567", None),
        ("", None),
    ],
)
def test_only_six_digits_on_their_own_count_as_a_postal_code(given, kept):
    assert SchemeSearchToolInput(queries=["food"], postal_code=given).postal_code == kept


def test_a_slow_onemap_does_not_hold_up_the_turn(onemap):
    onemap.side_effect = lambda: time.sleep(0.5)  # the login, which comes before the lookup
    started = time.perf_counter()
    with mock.patch.object(postal_code, "LOOKUP_TIMEOUT_S", 0.05):
        assert postal_code.town_of("545078") is None

    assert time.perf_counter() - started < 0.4


def test_chat_can_log_in_to_onemap():
    secrets = agent_chat_message.__firebase_endpoint__.secretEnvironmentVariables
    assert "ONEMAP_EMAIL_PASSWORD" in {secret["key"] for secret in secrets}


def test_a_web_search_and_its_log_get_no_postal_code():
    with (
        mock.patch.object(websearch, "DuckDuckGoSearchResults") as web,
        mock.patch.object(websearch, "logger") as logger,
    ):
        web.return_value.invoke.return_value = []
        result = websearch._duckduckgo_web_search_sync("active ageing centre 545078 Sengkang phone 61234567")

    web.return_value.invoke.assert_called_once_with("active ageing centre Sengkang phone 61234567")
    assert "545078" not in str(logger.mock_calls) + str(result)
