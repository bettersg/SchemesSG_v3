"""Unit tests for the vector retrieval step (SearchModel.search).

Behaviour under test: retrieval asks Firestore for the real cosine distance and
turns a closer match into a higher relevance score. Firestore is mocked so no
live index is needed.
"""

import pytest
from search.retriever import (
    RETRIEVAL_LIMIT,
    SIMILAR_MIN_MATCH,
    SIMILAR_POOL_SIZE,
    SearchModel,
    fetch_schemes_by_ids,
    similar_scheme_ids,
)
from search.scorers import similar_match


def _fake_doc(doc_id, distance):
    class _Doc:
        id = doc_id

        def to_dict(self):
            return {"vector_distance": distance}

    return _Doc()


def _fake_scheme_doc(doc_id, data, *, exists=True):
    class _Doc:
        id = doc_id

        def to_dict(self):
            return data.copy()

    doc = _Doc()
    doc.exists = exists
    return doc


@pytest.fixture
def model(mocker):
    mocker.patch.object(SearchModel, "initialise", return_value=None)
    SearchModel._instance = None
    SearchModel.initialised = True
    m = SearchModel(mocker.MagicMock())
    m.query_cache = {}
    # Embedding step returns a dummy vector.
    m.__class__.embeddings = mocker.MagicMock()
    m.__class__.embeddings.embed_query.return_value = [0.0, 0.0, 0.0]
    m.__class__.db = mocker.MagicMock()
    collection = m.__class__.db.collection.return_value
    collection.select.return_value = collection
    return m


def test_search_preserves_real_distance_as_relevance(model, mocker):
    """A nearer doc (smaller cosine distance) gets a higher relevance score."""
    near, far = _fake_doc("near", 0.1), _fake_doc("far", 0.9)
    model.__class__.db.collection.return_value.find_nearest.return_value.get.return_value = [near, far]

    # Fetch step returns scheme rows for the two ids.
    mocker.patch.object(
        model,
        "fetch_schemes_batch",
        return_value=[
            {"scheme_id": "near", "search_booster": "x"},
            {"scheme_id": "far", "search_booster": "y"},
        ],
    )

    merged = model.search("a query")
    scores = dict(zip(merged["scheme_id"], merged["vec_similarity_score"]))

    assert scores["near"] > scores["far"]


def test_retrieval_limit_within_firestore_maximum():
    """Firestore rejects find_nearest.limit above 1000, so the sentinel must not exceed it."""
    assert RETRIEVAL_LIMIT <= 1000


def test_search_requests_full_pool_and_distance_field(model, mocker):
    """Retrieval asks for the wide pool and the real distance field."""
    model.__class__.db.collection.return_value.find_nearest.return_value.get.return_value = [
        _fake_doc("a", 0.2)
    ]
    mocker.patch.object(
        model, "fetch_schemes_batch", return_value=[{"scheme_id": "a", "search_booster": "x"}]
    )

    model.search("a query")

    _, kwargs = model.__class__.db.collection.return_value.find_nearest.call_args
    assert kwargs["limit"] == RETRIEVAL_LIMIT
    assert kwargs["distance_result_field"] == "vector_distance"


def test_search_projects_only_distance(model, mocker):
    collection = model.__class__.db.collection.return_value
    collection.find_nearest.return_value.get.return_value = [_fake_doc("a", 0.2)]
    mocker.patch.object(model, "fetch_schemes_batch", return_value=[{"scheme_id": "a", "search_booster": "x"}])

    result = model.search("a query")

    collection.select.assert_called_once_with(["vector_distance"])
    assert result["scheme_id"].tolist() == ["a"]
    assert result["vec_similarity_score"].tolist() == [1.0]


def test_empty_projected_results_skip_hydration(model, mocker):
    model.__class__.db.collection.return_value.find_nearest.return_value.get.return_value = []
    fetch = mocker.patch.object(model, "fetch_schemes_batch")

    assert model.search("a query").empty
    fetch.assert_not_called()


def test_scheme_hydration_uses_get_all_and_preserves_requested_order(mocker):
    firestore = mocker.MagicMock()
    firestore.get_all.return_value = [
        _fake_scheme_doc(
            "second",
            {
                "scheme": "Second",
                "scraped_text": "large",
                "approved_by": "reviewer@example.org",
                "search_booster": "kw",
            },
        ),
        _fake_scheme_doc("retired", {"scheme": "Retired", "status": "retired"}),
        _fake_scheme_doc("inactive", {"scheme": "Dead link", "status": "inactive"}),
        _fake_scheme_doc("first", {"scheme": "First"}),
    ]
    manager = mocker.MagicMock(firestore_client=firestore)

    schemes, missing = fetch_schemes_by_ids(
        manager,
        ["first", "second", "retired", "inactive", "missing", "first"],
    )

    assert [scheme["scheme_id"] for scheme in schemes] == ["first", "second"]
    assert schemes[1] == {"scheme": "Second", "search_booster": "kw", "scheme_id": "second"}
    assert missing == ["retired", "inactive", "missing"]
    firestore.get_all.assert_called_once()
    firestore.collection.return_value.document.return_value.get.assert_not_called()


def _similar_db(mocker, *, own, nearest, text):
    """A Firestore whose two collections answer the three reads similar_scheme_ids makes."""
    embeddings, schemes, db = mocker.MagicMock(), mocker.MagicMock(), mocker.MagicMock()
    db.collection.side_effect = {"schemes_embeddings": embeddings, "schemes": schemes}.__getitem__
    snapshot = embeddings.document.return_value.get.return_value
    snapshot.exists = own is not None
    snapshot.get.return_value = own
    embeddings.select.return_value.find_nearest.return_value.get.return_value = [_fake_doc(*doc) for doc in nearest]
    db.get_all.return_value = [_fake_scheme_doc(doc_id, data) for doc_id, data in text.items()]
    return mocker.MagicMock(firestore_client=db), embeddings.select.return_value.find_nearest


DIALYSIS = {
    "scheme": "Peritoneal Dialysis",
    "search_booster": "kidney dialysis,home dialysis,kidney failure",
    "scheme_type": ["Healthcare"],
    "what_it_gives": ["Medical treatment"],
    "who_is_it_for": ["Persons with chronic or terminal illnesses"],
}
RENAL_CENTRE = {
    "scheme": "Renal Centre",
    "search_booster": "kidney dialysis,haemodialysis",
    "scheme_type": ["Healthcare"],
    "what_it_gives": ["Medical treatment"],
    "who_is_it_for": ["Persons with chronic or terminal illnesses"],
}
# The same broad tags for a different illness.
CANCER_FUND = {**RENAL_CENTRE, "scheme": "Cancer Fund", "search_booster": "cancer,chemotherapy"}
CHOIR = {"scheme": "Choir", "search_booster": "singing", "scheme_type": ["Active Ageing"]}


def test_similar_schemes_come_best_match_first_without_the_scheme_itself(mocker):
    manager, find_nearest = _similar_db(
        mocker,
        own=[1.0, 0.0],
        # The home nursing scheme is a hair closer in meaning, but shares no keywords.
        nearest=[("dialysis", 0.0), ("nursing", 0.30), ("renal", 0.31), ("choir", 0.6)],
        text={
            "dialysis": DIALYSIS,
            "nursing": {**RENAL_CENTRE, "search_booster": "wound care,nurse"},
            "renal": RENAL_CENTRE,
            "choir": CHOIR,
        },
    )

    assert similar_scheme_ids(manager, "dialysis") == ["renal", "nursing"]
    assert find_nearest.call_args.kwargs["query_vector"] == [1.0, 0.0]
    assert find_nearest.call_args.kwargs["limit"] == SIMILAR_POOL_SIZE + 1


def test_a_scheme_that_was_just_unlisted_is_not_similar_and_has_none(mocker):
    # They keep their embedding until the next reindex.
    text = {"dialysis": DIALYSIS, "renal": RENAL_CENTRE, "closed": {**RENAL_CENTRE, "status": "inactive"}}
    nearest = [("dialysis", 0.0), ("closed", 0.1), ("deleted", 0.1), ("renal", 0.2), ("far", 0.6)]

    listed, _ = _similar_db(mocker, own=[1.0], nearest=nearest, text=text)
    assert similar_scheme_ids(listed, "dialysis") == ["renal"]

    unlisted, _ = _similar_db(
        mocker, own=[1.0], nearest=nearest, text={**text, "dialysis": {**DIALYSIS, "status": "retired"}}
    )
    assert similar_scheme_ids(unlisted, "dialysis") == []


def test_similar_schemes_are_none_rather_than_the_least_unlike(mocker):
    """An animal clinic has nearest neighbours too, but nothing like it."""
    manager, _ = _similar_db(
        mocker,
        own=[1.0, 0.0],
        nearest=[("clinic", 0.0), ("teeth", 0.50), ("eyes", 0.52), ("choir", 0.6)],
        text={
            "clinic": {
                "scheme": "Animal Clinic",
                "search_booster": "pet clinic,animal vet",
                "scheme_type": ["Healthcare"],
            },
            "teeth": {"scheme": "Dental Clinic", "search_booster": "dentist clinic", "scheme_type": ["Dental"]},
            "eyes": {"scheme": "Eye Clinic", "search_booster": "low vision", "scheme_type": ["Disability Support"]},
            "choir": CHOIR,
        },
    )

    assert similar_scheme_ids(manager, "clinic") == []


def test_the_scale_of_an_embedding_model_does_not_change_what_is_similar(mocker):
    """Models spread their distances differently. Halving them all is the same picture."""
    text = {"dialysis": DIALYSIS, "renal": RENAL_CENTRE, "cancer": CANCER_FUND, "choir": CHOIR}
    distances = {"dialysis": 0.0, "renal": 0.2, "cancer": 0.55, "choir": 0.6}
    wide, _ = _similar_db(mocker, own=[1.0], nearest=list(distances.items()), text=text)
    narrow, _ = _similar_db(mocker, own=[1.0], nearest=[(k, d / 2) for k, d in distances.items()], text=text)

    assert similar_scheme_ids(wide, "dialysis") == similar_scheme_ids(narrow, "dialysis")


def test_a_match_needs_more_than_broad_tags():
    # Closer than nearly everything, the same subject and the same tags.
    assert similar_match(0.6, DIALYSIS, RENAL_CENTRE) > 0.6
    # The same tags, but nothing else says these are alike.
    assert similar_match(0.02, DIALYSIS, CANCER_FUND) < SIMILAR_MIN_MATCH
    assert similar_match(0.0, DIALYSIS, CHOIR) == 0


def test_a_scheme_is_a_perfect_match_for_itself_and_none_for_an_empty_record():
    assert similar_match(1, DIALYSIS, DIALYSIS) == pytest.approx(1)
    assert similar_match(0, {}, {}) == 0


def test_a_scheme_without_keywords_is_matched_on_its_name():
    unnamed = {**DIALYSIS, "search_booster": ""}

    assert similar_match(0, unnamed, {"search_booster": "home dialysis,peritoneal"}) == pytest.approx(0.25)


def test_words_every_scheme_uses_do_not_count_as_keywords():
    one, other = {"search_booster": "financial aid fund,rent"}, {"search_booster": "financial aid fund,choir"}

    assert similar_match(0, one, other) == 0


def test_a_scheme_that_is_not_indexed_has_no_similar_schemes(mocker):
    manager, find_nearest = _similar_db(mocker, own=None, nearest=[], text={})

    assert similar_scheme_ids(manager, "unknown") == []
    find_nearest.assert_not_called()


def test_the_only_indexed_scheme_has_no_similar_schemes(mocker):
    manager, _ = _similar_db(mocker, own=[1.0], nearest=[("only", 0.0)], text={"only": {}})

    assert similar_scheme_ids(manager, "only") == []
