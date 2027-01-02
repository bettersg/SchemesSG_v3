"""Unit tests for putting schemes in the town someone names first.

Behaviour under test: a town moves schemes there up and places in other towns down, after the relevance cut-off, so it
never changes which schemes come back, unless the town is all that someone asked about. The vector search and BM25
ranking are stubbed.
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
        ("islandwide", 0.82, "No Location", "Singapore"),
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


WHOLE_TOWN = [
    ("serves", 0.95, "BUKIT BATOK", "Bukit Batok, Sengkang, Tengah"),
    ("bedok", 0.90, "BEDOK", "Singapore"),
    ("anywhere", 0.85, "No Location", "Singapore"),
    ("there", 0.70, ["BEDOK", "SENGKANG"], None),
    ("there-too", 0.20, "Sengkang", "Singapore"),
]


@pytest.mark.parametrize(
    ("asked", "expected"),
    [
        ({"town": "SENGKANG"}, ["there", "there-too", "serves"]),
        ({"town": "SENGKANG", "requested_target": 1}, ["there"]),
        ({"town": "SENGKANG", "exclude_scheme_id": "there"}, ["there-too", "serves"]),
        ({"town": "TENGAH"}, ["serves", "anywhere", "bedok", "there"]),  # nothing is there, so as for any other search
        ({}, ["serves", "bedok", "anywhere", "there"]),  # OneMap gave no town
    ],
)
def test_someone_who_names_only_a_town_gets_what_is_there_and_then_what_serves_it(model, asked, expected):
    model.search.return_value = pd.DataFrame(WHOLE_TOWN, columns=SCHEMES.columns)

    results = model.aggregate_and_rank_results("help in Sengkang", whole_town=True, **asked)

    assert results["scheme_id"].tolist() == expected


def test_the_agents_question_about_a_whole_town_reaches_the_search(model, mocker):
    mocker.patch("agent.tools.search.FirebaseManager")
    mocker.patch.object(QueryHandler, "save_llm_query", return_value="doc-1")
    model.search.return_value = pd.DataFrame(WHOLE_TOWN, columns=SCHEMES.columns)

    results = search_schemes_tool.invoke({"queries": [""], "town": "SENGKANG", "whole_town": True})

    assert [scheme["scheme_id"] for scheme in results["data"]] == ["there", "there-too", "serves"]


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
        ("No Location", "Singapore", 0.8),
        (None, "Islandwide, Singapore", 0.8),
        (None, "Worldwide (based in Singapore)", 0.8),
        ("No Location", "Bedok, Geylang Serai, No Service Boundaries", 0.8),
        (None, "Various locations across Singapore (islandwide)", 0.8),
        (None, "Across Singapore; centres are located in Tampines and Jurong East.", 0.8),
        (None, "Primarily Pasir Ris and Tampines East; support available nationwide (Singapore)", 0.8),
        ("BEDOK", "Singapore", 0.6),  # it takes them, but they would have to travel (#405)
        ("BEDOK", None, 0.6),
        (["BEDOK", "No Location"], "No Service Boundaries", 0.6),
        ("GEYLANG", "Bedok, Geylang Serai, No Service Boundaries", 0.6),
        ("No Location", "Toa Payoh", 0.4),
        ("HOUGANG", "Northeastern Singapore", 0.4),
    ],
)
def test_where_a_scheme_is_decides_how_it_moves(model, planning_area, service_area, expected):
    model.search.return_value = pd.DataFrame(
        [{"scheme_id": "s", "combined_scores": 0.8, "planning_area": planning_area, "service_area": service_area}]
    )

    results = model.aggregate_and_rank_results("activities for seniors", town="SENGKANG")

    assert results["combined_scores"].tolist() == pytest.approx([expected])


@pytest.mark.parametrize(
    ("address", "expected"),
    [
        ("Blk 217C Compassvale Drive, Sengkang, Singapore 543217", 0.9),
        (["1 Kitchener Road, Singapore 200001", "2 Sengkang Square, Singapore 545078"], 0.9),
        ("1 Kitchener Road, Singapore 200001", 0.6),
        ("Blk 50 Commonwealth Drive, Singapore", 0.6),
        ("9 Sengkang Road, Singapore 200001", 0.6),  # a road can run through other towns
        ("Online", 0.8),
        (None, 0.8),
    ],
)
@pytest.mark.parametrize("planning_area", [None, "No Location"])
def test_a_listing_without_a_town_goes_by_its_address(model, planning_area, address, expected):
    scheme = {"scheme_id": "s", "combined_scores": 0.8, "planning_area": planning_area, "service_area": "Singapore"}
    model.search.return_value = pd.DataFrame([scheme | {"address": address}])

    results = model.aggregate_and_rank_results("activities for seniors", town="SENGKANG")

    assert results["combined_scores"].tolist() == pytest.approx([expected])


@pytest.mark.parametrize(
    ("what_it_gives", "service_area", "expected"),
    [
        (["Financial assistance for healthcare"], "No Service Boundaries", 0.8),
        (["Financial assistance (general)"], "Singapore", 0.8),
        (["Transport subsidies"], "Singapore", 0.8),
        (["Legal aid and services"], None, 0.8),
        (["Counselling", "Employment assistance"], "Singapore", 0.6),
        (["Medical transport assistance"], None, 0.6),
        (["Financial assistance (general)"], "South West District", 0.4),
        (["Financial assistance (general)"], None, 0.8),
        (["Counselling"], "No Service Boundaries", 0.6),
    ],
)
def test_help_without_a_trip_stays_put_unless_it_is_only_for_another_area(
    model, what_it_gives, service_area, expected
):
    scheme = {"scheme_id": "s", "combined_scores": 0.8, "planning_area": "GEYLANG", "service_area": service_area}
    model.search.return_value = pd.DataFrame([scheme | {"what_it_gives": what_it_gives}])

    results = model.aggregate_and_rank_results("activities for seniors", town="SENGKANG")

    assert results["combined_scores"].tolist() == pytest.approx([expected])


@pytest.mark.parametrize(("how_to_apply", "expected"), [("Call the hotline", 0.8), ("Visit the centre", 0.6)])
def test_a_phone_line_stays_put_wherever_its_office_is(model, how_to_apply, expected):
    scheme = {"scheme_id": "s", "combined_scores": 0.8, "planning_area": "GEYLANG", "service_area": "Singapore"}
    scheme |= {"what_it_gives": ["Emotional care", "Helpline services"], "how_to_apply": how_to_apply}
    model.search.return_value = pd.DataFrame([scheme])

    results = model.aggregate_and_rank_results("someone to talk to", town="SENGKANG")

    assert results["combined_scores"].tolist() == pytest.approx([expected])


@pytest.mark.parametrize(
    ("what_it_gives", "how_to_apply", "expected"),
    [
        ("Employment assistance", "Apply online for job help or for a course.", 0.8),
        ("Employment assistance", "Contact us to ask about job help. Visits are by appointment only.", 0.6),
        ("Employment assistance", "Apply at the centre. Opening hours are online.", 0.6),
        ("Employment assistance", None, 0.6),
        ("Day care", "Apply online.", 0.6),  # people still go there
    ],
)
def test_job_help_stays_put_only_if_people_can_apply_online(model, what_it_gives, how_to_apply, expected):
    scheme = {"scheme_id": "s", "combined_scores": 0.8, "planning_area": "GEYLANG", "service_area": "Singapore"}
    scheme |= {"what_it_gives": [what_it_gives], "how_to_apply": how_to_apply}
    model.search.return_value = pd.DataFrame([scheme])

    results = model.aggregate_and_rank_results("find a job", town="SENGKANG")

    assert results["combined_scores"].tolist() == pytest.approx([expected])


@pytest.mark.parametrize(
    ("summary", "service_area", "expected"),
    [
        ("Home-delivered meals for people who can't cook.", "Singapore", 0.8),
        ("It delivers groceries to homes.", "No Service Boundaries", 0.8),
        ("Nurses give home care after a stroke.", "Singapore", 0.8),
        ("A nursing home for seniors.", "Singapore", 0.6),
        ("Workshops delivered by volunteers.", "Singapore", 0.6),
        ("Home-delivered meals in Bedok.", "Bedok", 0.4),  # for people who live elsewhere
    ],
)
def test_help_that_comes_to_people_stays_put_wherever_its_office_is(model, summary, service_area, expected):
    scheme = {"scheme_id": "s", "combined_scores": 0.8, "planning_area": "BEDOK", "service_area": service_area}
    model.search.return_value = pd.DataFrame([scheme | {"summary": summary}])

    results = model.aggregate_and_rank_results("meals", town="SENGKANG")

    assert results["combined_scores"].tolist() == pytest.approx([expected])


def test_a_weak_match_without_an_address_does_not_pass_a_good_one_in_another_town(model):
    # Chat showed a group for bereaved parents first to someone whose child speaks late (#405).
    model.search.return_value = pd.DataFrame(
        [
            ("speech", 0.80, 0.95, "BEDOK"),
            ("bereavement", 0.77, 0.68, "No Location"),
            ("early help", 0.70, 0.85, "No Location"),
        ],
        columns=["scheme_id", "combined_scores", "vec_similarity_score", "planning_area"],
    )

    results = model.aggregate_and_rank_results("my child speaks late", town="SENGKANG")

    assert results["scheme_id"].tolist() == ["early help", "speech", "bereavement"]


@pytest.mark.parametrize(("planning_area", "expected"), [("HOUGANG, PUNGGOL", 0.4), ("HOUGANG, SENGKANG", 0.9)])
def test_money_only_for_people_in_other_areas_moves_down(model, planning_area, expected):
    # Someone in Clementi got milk powder first that is only for residents of Hougang, Sengkang and Punggol (#405).
    scheme = {"scheme_id": "s", "combined_scores": 0.8, "planning_area": planning_area, "service_area": None}
    model.search.return_value = pd.DataFrame([scheme | {"what_it_gives": ["Financial assistance (general)"]}])

    results = model.aggregate_and_rank_results("milk powder", town="SENGKANG")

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


@pytest.mark.parametrize("town", ["ANG MO KIO", "ANG MO KEO", "Ang Mo Kong"])
def test_a_misspelt_ang_mo_kio_is_still_ang_mo_kio(town):
    # In Chinese chats the search lost the town in more than half of the tries (#558).
    assert SchemeSearchToolInput(queries=["someone to go to hospital with"], town=town).town == "ANG MO KIO"
