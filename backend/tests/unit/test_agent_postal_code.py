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


SCHEMES = [
    {
        "scheme_id": "many",
        "scheme": "Active Ageing Centres",
        "agency": "Sunny Homes",
        "link": "https://sunny.example.org",
        "planning_area": ["YISHUN", "SENGKANG"],
        "address": ["1 Yishun Ring Road", "2 Compassvale Link"],
        "phone": ["6111 1111", "6222 2222"],
    },
    {"scheme_id": "web", "scheme": "Kopi Club", "link": "https://kopi.example.org", "planning_area": "BEDOK"},
    {
        "scheme_id": "serves",
        "scheme": "Youth @ Yishun",
        "planning_area": "YISHUN",
        "service_area": "Yishun, Sengkang, Tengah",
    },
    {"scheme_id": "no-town", "scheme": "Gym Club", "address": "3 Sengkang Square, Singapore 545079"},
    {
        "scheme_id": "one-area-for-two",
        "planning_area": ["HOUGANG"],
        "address": ["1 Lorong Ah Soo, Singapore 536731", "2 Kitchener Road, Singapore 200002"],
    },
    {"scheme_id": "far", "planning_area": "No Location", "address": "1 Kitchener Road, Singapore 200001"},
    {"scheme_id": "far-too", "planning_area": "None", "address": "2 Kitchener Road, Singapore 200002"},
    {
        "scheme_id": "money",
        "scheme": "Bill Fund",
        "planning_area": "GEYLANG",
        "what_it_gives": ["Financial assistance (general)"],
        "address": "3 Paya Lebar Link",
    },
]


@pytest.fixture
def searched(onemap):
    """Run the search tool. Returns the town it searched with, and what the model reads."""
    with mock.patch.object(search, "FirebaseManager"), mock.patch.object(search, "QueryHandler") as handler:
        predict = handler.return_value.predict_for_agent
        predict.side_effect = lambda _params: {"data": [*SCHEMES]}

        def run(**args):
            result = search_schemes_tool.invoke({"queries": ["senior activities"], **args})
            return predict.call_args.args[0].town, result

        yield run


def _read(result):
    """What chat reads of each scheme apart from its name and summary."""
    return {
        s["scheme_id"]: {k: v for k, v in s.items() if k == "where" or k.startswith(("in ", "serves "))}
        for s in result["data"]
    }


def test_the_search_uses_onemaps_town_and_shows_the_centre_that_is_there(searched):
    town, result = searched(postal_code="545078")

    assert town == "SENGKANG"
    assert result["town_of_postal_code"].startswith("SENGKANG, from OneMap. Say that you used it")
    assert result["about_where"] == "When `where` says that an address is not in SENGKANG, say so in your answer."
    assert _read(result) == {
        "many": {"where": ["2 Compassvale Link 6222 2222"], "in SENGKANG": True},
        "web": {"where": ["(in BEDOK, not in SENGKANG)"]},
        "serves": {"where": ["(in YISHUN, not in SENGKANG)"], "serves SENGKANG": True},
        "no-town": {"where": ["3 Sengkang Square, Singapore 545079"], "in SENGKANG": True},
        "one-area-for-two": {
            "where": [
                "1 Lorong Ah Soo, Singapore 536731 (not known if it is in SENGKANG)",
                "2 Kitchener Road, Singapore 200002 (not known if it is in SENGKANG)",
            ]
        },
        "far": {"where": ["1 Kitchener Road, Singapore 200001 (not known if it is in SENGKANG)"]},
        "far-too": {"where": ["2 Kitchener Road, Singapore 200002 (not known if it is in SENGKANG)"]},
        "money": {"where": ["3 Paya Lebar Link (they can call or apply before going there)"]},
    }


@pytest.mark.parametrize(
    ("asked", "read"),
    [
        ({"town": "TAMPINES"}, ["day care", "activities"]),
        ({"town": "TAMPINES", "whole_town": True}, ["activities", "day care"]),
        ({}, ["activities", "day care"]),
    ],
)
def test_chat_reads_the_best_match_first_and_the_cards_stay_in_the_order_of_places(onemap, asked, read):
    found = [
        {"scheme_id": "activities", "planning_area": "TAMPINES", "vec_similarity_score": 0.7},
        {"scheme_id": "day care", "planning_area": "GEYLANG", "vec_similarity_score": 1.0},
    ]
    cards = []

    def write(event):
        if event["type"] == "schemes_update":
            cards.extend(scheme["scheme_id"] for scheme in event["data"]["schemes"])

    with (
        mock.patch.object(search, "FirebaseManager"),
        mock.patch.object(search, "QueryHandler") as handler,
        mock.patch.object(search, "get_stream_writer", return_value=write),
    ):
        handler.return_value.predict_for_agent.return_value = {"data": found}
        result = search_schemes_tool.invoke({"queries": ["day care"], **asked})

    assert [scheme["scheme_id"] for scheme in result["data"]] == read
    assert cards == ["activities", "day care"]


def test_a_town_they_name_comes_before_the_postal_codes(searched, onemap):
    town, result = searched(postal_code="545078", town="BEDOK")

    assert town == "BEDOK"
    assert result["town_of_postal_code"] == "Not looked up, because they named a town."
    onemap.assert_not_called()


@pytest.mark.parametrize(
    ("code", "told"),
    [
        ("999999", "OneMap gave none. Do not guess it: ask for it."),
        ("629834", "OneMap gave PIONEER, where almost nobody lives. Ask which town they live in."),
    ],
)
def test_without_a_town_from_onemap_chat_asks_instead_of_guessing(searched, code, told):
    town, result = searched(postal_code=code)

    assert town is None
    assert result["town_of_postal_code"] == told


def test_without_a_location_chat_reads_where_places_are_and_does_not_wait_for_the_town(searched):
    _, result = searched()

    assert _read(result)["many"] == {"where": ["1 Yishun Ring Road 6111 1111", "2 Compassvale Link 6222 2222"]}
    assert "name them before you ask for their town" in result["if_they_asked_where_to_go"]


def test_a_place_with_only_a_website_still_counts_in_its_town(searched):
    _, result = searched(town="BEDOK")

    assert _read(result)["web"] == {"where": ["https://kopi.example.org"], "in BEDOK": True}


@pytest.mark.parametrize(
    ("given", "asked", "found"),
    [
        ({"town": "BEDOK"}, ["help in Bedok"], "The schemes in BEDOK"),
        ({"postal_code": "545078"}, ["help in Sengkang"], "The schemes in SENGKANG"),
        ({"town": "HOUGANG"}, ["help in Hougang"], "The schemes in HOUGANG"),  # not known which of its two centres
        ({"town": "TENGAH"}, ["help in Tengah"], "We list nothing in TENGAH. Say so first"),
        ({"postal_code": "999999"}, ["help in Singapore"], ""),
    ],
)
def test_someone_who_names_only_a_place_gets_a_search_for_the_whole_town(searched, given, asked, found):
    with mock.patch.object(search, "PredictParams", wraps=search.PredictParams) as params:
        _, result = searched(queries=[""], whole_town=True, **given)

    assert params.call_args.kwargs["queries"] == asked
    assert params.call_args.kwargs["whole_town"] is True
    assert result.get("about_these_results", "")[: len(found) or None] == found


@pytest.mark.parametrize(
    ("given", "expected"),
    [
        (
            {"postal_code": "545078"},
            [
                ("postal.start", {"postal_code": "545078"}),
                "lookup",
                ("postal.end", {"postal_code": "545078", "town": "SENGKANG"}),
            ],
        ),
        (
            {"postal_code": "999999"},
            [("postal.start", {"postal_code": "999999"}), "lookup", ("postal.fail", {"postal_code": "999999"})],
        ),
        (
            {"postal_code": "629834"},
            [
                ("postal.start", {"postal_code": "629834"}),
                "lookup",
                ("postal.end", {"postal_code": "629834", "town": "PIONEER"}),
            ],
        ),
        ({"postal_code": "545078", "town": "BEDOK"}, []),
    ],
)
def test_the_person_sees_the_lookup_on_onemap_and_what_it_found(searched, given, expected):
    steps = []

    def write(event):
        if event["type"] == "action_message":
            assert event["data"]["label"] and event["data"]["message"]
            steps.append((event["data"]["code"], event["data"]["params"]))

    def look_up(code):
        steps.append("lookup")
        return TOWNS.get(code)

    with mock.patch.object(search, "get_stream_writer", return_value=write):
        with mock.patch.object(search, "town_of", side_effect=look_up):
            searched(**given)

    assert steps[:-2] == expected
    assert [code for code, _params in steps[-2:]] == ["search.start", "search.end"]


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
