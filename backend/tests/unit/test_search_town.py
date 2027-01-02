"""Unit tests for putting schemes in the town someone names first.

Behaviour under test: a town moves schemes there up and schemes only in other towns down, after the relevance
cut-off, so it never changes which schemes come back. The vector search and BM25 ranking are stubbed.
"""

import pandas as pd
import pytest
from agent.tools.search import TOWNS, SchemeSearchToolInput, search_schemes_tool
from langchain_core.utils.function_calling import convert_to_openai_tool
from search.handler import QueryHandler
from search.retriever import SAFETY_CEILING, SearchModel


SCHEMES = pd.DataFrame(
    [
        ("bedok", 0.90, "BEDOK", "No Service Boundaries"),
        ("anywhere", 0.85, "No Location", "No Service Boundaries"),
        ("islandwide", 0.82, "TOA PAYOH", "Singapore"),
        ("sengkang", 0.77, "SENGKANG", None),
        ("irrelevant", 0.55, "SENGKANG", "Sengkang"),
    ],
    columns=["scheme_id", "combined_scores", "planning_area", "service_area"],
)
TODAY = ["bedok", "anywhere", "islandwide", "sengkang"]
SENGKANG_FIRST = ["sengkang", "anywhere", "islandwide", "bedok"]


@pytest.fixture
def model(mocker):
    mocker.patch.object(SearchModel, "_instance", None)
    mocker.patch.object(SearchModel, "initialised", True)
    model = SearchModel(mocker.MagicMock())
    mocker.patch.object(model, "search", return_value=SCHEMES)
    mocker.patch.object(model, "rank", side_effect=lambda _query, results: results)
    return model


def test_without_a_town_the_schemes_order_and_scores_are_as_before(model):
    results = model.aggregate_and_rank_results("activities for seniors")

    pd.testing.assert_frame_equal(results, SCHEMES.head(4))


def test_a_town_reorders_the_same_schemes(model):
    results = model.aggregate_and_rank_results("activities for seniors", town="SENGKANG")

    assert results["scheme_id"].tolist() == SENGKANG_FIRST
    assert results["combined_scores"].tolist() == pytest.approx([0.87, 0.85, 0.82, 0.7])


def test_a_town_does_not_bring_in_a_scheme_from_beyond_the_ceiling(model):
    elsewhere = [(f"s{n}", 0.9, "BEDOK", None) for n in range(SAFETY_CEILING)]
    model.search.return_value = pd.DataFrame([*elsewhere, ("late", 0.89, "SENGKANG", None)], columns=SCHEMES.columns)

    results = model.aggregate_and_rank_results("activities for seniors", town="SENGKANG")

    assert len(results) == SAFETY_CEILING and "late" not in set(results["scheme_id"])


def test_a_requested_count_is_taken_after_the_town_is_considered(model):
    results = model.aggregate_and_rank_results("activities for seniors", requested_target=1, town="SENGKANG")

    assert results["scheme_id"].tolist() == ["sengkang"]


def test_a_town_with_nothing_relevant_is_still_an_empty_result(model):
    assert model.aggregate_and_rank_results("activities for seniors", threshold=0.95, town="SENGKANG").empty


@pytest.mark.parametrize(
    ("planning_area", "service_area", "expected"),
    [
        ("SENGKANG", None, 0.9),
        ("Sengkang", None, 0.9),
        (["BEDOK", "sengkang"], "No Service Boundaries", 0.9),
        ("HOUGANG", "Hougang, Sengkang and Punggol", 0.9),
        ("BEDOK", "Singapore; centres in Bedok and Sengkang.", 0.9),
        (None, None, 0.8),
        (float("nan"), float("nan"), 0.8),  # what pandas makes of a missing field
        ("None", "No Service Boundaries", 0.8),
        (["No Location", "No Location"], None, 0.8),
        ("BEDOK", "Singapore", 0.8),
        ("BEDOK", "Islandwide, Singapore", 0.8),
        ("BEDOK", "Worldwide (based in Singapore)", 0.8),
        ("No Location", "Bedok, Geylang Serai, No Service Boundaries", 0.8),
        ("BEDOK", "Various locations across Singapore (islandwide)", 0.8),
        ("BEDOK", "Across Singapore; centres are located in Tampines and Jurong East.", 0.8),
        ("BEDOK", "Primarily Pasir Ris and Tampines East; support available nationwide (Singapore)", 0.8),
        ("BEDOK", None, 0.6),
        (["BEDOK", "No Location"], "No Service Boundaries", 0.6),
        ("GEYLANG", "Bedok, Geylang Serai, No Service Boundaries", 0.6),
        ("No Location", "Toa Payoh", 0.6),
        ("HOUGANG", "Northeastern Singapore", 0.6),
    ],
)
def test_where_a_scheme_is_decides_how_it_moves(model, planning_area, service_area, expected):
    model.search.return_value = pd.DataFrame(
        [{"scheme_id": "s", "combined_scores": 0.8, "planning_area": planning_area, "service_area": service_area}]
    )

    results = model.aggregate_and_rank_results("activities for seniors", town="SENGKANG")

    assert results["combined_scores"].tolist() == pytest.approx([expected])


@pytest.mark.parametrize(
    ("what_it_gives", "service_area", "expected"),
    [
        (["Financial assistance for healthcare"], "No Service Boundaries", 0.8),
        (["Skills training and job matching", "Employment assistance"], None, 0.8),
        (["Legal aid and services"], None, 0.8),
        (["Medical transport assistance"], None, 0.6),
        (["Financial assistance (general)"], "South West District", 0.6),
        (["Counselling"], "No Service Boundaries", 0.6),
    ],
)
def test_help_people_apply_for_stays_put_unless_it_is_only_for_another_area(
    model, what_it_gives, service_area, expected
):
    scheme = {"scheme_id": "s", "combined_scores": 0.8, "planning_area": "GEYLANG", "service_area": service_area}
    model.search.return_value = pd.DataFrame([scheme | {"what_it_gives": what_it_gives}])

    results = model.aggregate_and_rank_results("activities for seniors", town="SENGKANG")

    assert results["combined_scores"].tolist() == pytest.approx([expected])


def test_the_model_is_given_the_towns_to_choose_from():
    town = convert_to_openai_tool(search_schemes_tool)["function"]["parameters"]["properties"]["town"]

    assert set(town["anyOf"][0]["enum"]) == TOWNS
    assert "JURONG WEST" in TOWNS and "BOON LAY" not in TOWNS  # Boon Lay estate is in Jurong West
    # Without this, "what about for my brother?" was searched in the user's own town (#558).
    assert "do NOT copy the town of the earlier search" in town["description"]


@pytest.mark.parametrize(
    ("town", "expected"),
    [
        ({"town": "SENGKANG"}, SENGKANG_FIRST),
        ({"town": "Sengkang"}, SENGKANG_FIRST),
        ({"town": "Compassvale"}, TODAY),  # not a planning area
        ({"town": "BOON LAY"}, TODAY),
        ({"town": None}, TODAY),
        ({}, TODAY),
    ],
)
def test_the_agents_town_reaches_the_search_and_an_unknown_one_is_ignored(model, mocker, town, expected):
    mocker.patch("agent.tools.search.FirebaseManager")
    mocker.patch.object(QueryHandler, "save_llm_query", return_value="doc-1")

    results = search_schemes_tool.invoke({"queries": ["activities for seniors"], **town})

    assert [scheme["scheme_id"] for scheme in results["data"]] == expected


def test_only_a_search_without_a_town_tells_chat_not_to_hold_places_back(model, mocker):
    mocker.patch("agent.tools.search.FirebaseManager")
    mocker.patch.object(QueryHandler, "save_llm_query", return_value="doc-1")

    anywhere = search_schemes_tool.invoke({"queries": ["senior activities"]})
    in_bedok = search_schemes_tool.invoke({"queries": ["senior activities"], "town": "BEDOK"})

    assert "name up to three of these by name now, wherever they are" in anywhere["no_town_set"]
    assert "no_town_set" not in in_bedok


@pytest.mark.parametrize("town", ["ANG MO KIO", "ANG MO KEO", "Ang Mo Kong"])
def test_a_misspelt_ang_mo_kio_is_still_ang_mo_kio(town):
    # In Chinese chats the search lost the town in more than half of the tries (#558).
    assert SchemeSearchToolInput(queries=["someone to go to hospital with"], town=town).town == "ANG MO KIO"
