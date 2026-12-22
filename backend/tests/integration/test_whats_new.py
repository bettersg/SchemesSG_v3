"""Tests for the what's-new sync job and endpoint."""

import json
from datetime import datetime, timezone

from whats_new import whats_new as wn


ENTRY = {
    "kind": "new",
    "title": {
        "en": "Ask in your own language",
        "zh": "用您的语言提问",
        "ms": "Tanya dalam bahasa anda",
        "ta": "உங்கள் மொழியில் கேளுங்கள்",
    },
    "body": {
        "en": "Type in Chinese and get a reply in Chinese.",
        "zh": "用中文输入，就会得到中文回复。",
        "ms": "Taip dalam bahasa Cina.",
        "ta": "சீன மொழியில் தட்டச்சு செய்யுங்கள்.",
    },
    "refs": [],
}


def _release(tag, published_at, notes="notes"):
    return {"tag": tag, "published_at": published_at, "notes": notes}


def test_sync_rewrites_only_unseen_releases(fake_firestore, mocker):
    fake_firestore.seed("whatsNew", "v1.0.0", {"tag": "v1.0.0", "published_at": "2026-10-01T00:00:00Z", "entries": []})
    mocker.patch("whats_new.whats_new.get_firestore_client", return_value=fake_firestore)
    mocker.patch(
        "whats_new.whats_new._fetch_releases",
        return_value=[
            _release("v1.1.0", "2026-11-01T00:00:00Z", notes="feat: x"),
            _release("v1.0.0", "2026-10-01T00:00:00Z"),
        ],
    )
    rewrite = mocker.patch("whats_new.whats_new._rewrite", return_value=[ENTRY])

    assert wn.sync_whats_new_core() == 1

    rewrite.assert_called_once_with("feat: x")
    stored = fake_firestore.get_document("whatsNew", "v1.1.0")
    added_at = datetime.fromisoformat(stored.pop("added_at"))
    assert stored == {"tag": "v1.1.0", "published_at": "2026-11-01T00:00:00Z", "entries": [ENTRY]}
    assert (datetime.now(timezone.utc) - added_at).total_seconds() < 60


def test_sync_skips_a_release_the_llm_fails_on_so_next_run_retries(fake_firestore, mocker):
    mocker.patch("whats_new.whats_new.get_firestore_client", return_value=fake_firestore)
    mocker.patch(
        "whats_new.whats_new._fetch_releases",
        return_value=[_release("v2.0.0", "2026-11-02T00:00:00Z"), _release("v1.9.0", "2026-11-01T00:00:00Z")],
    )
    mocker.patch("whats_new.whats_new._rewrite", side_effect=[RuntimeError("content_filter"), []])

    assert wn.sync_whats_new_core() == 1

    assert fake_firestore.get_document("whatsNew", "v2.0.0") is None
    assert fake_firestore.get_document("whatsNew", "v1.9.0")["entries"] == []


def test_fetch_releases_reads_the_atom_feed_as_plain_text(mocker):
    response = mocker.MagicMock()
    response.content = b"""<?xml version="1.0" encoding="UTF-8"?>
<feed xmlns="http://www.w3.org/2005/Atom">
  <entry>
    <id>tag:github.com,2008:Repository/812147991/v4.4.0</id>
    <updated>2026-11-01T11:35:42Z</updated>
    <title>Release name, not the tag</title>
    <content type="html">&lt;h3&gt;Features&lt;/h3&gt;&lt;ul&gt;&lt;li&gt;add an area picker &amp;amp; filters&lt;/li&gt;&lt;/ul&gt;</content>
  </entry>
</feed>"""
    get = mocker.patch("whats_new.whats_new.requests.get", return_value=response)

    assert wn._fetch_releases() == [
        {"tag": "v4.4.0", "published_at": "2026-11-01T11:35:42Z", "notes": "Features\nadd an area picker & filters"}
    ]
    response.raise_for_status.assert_called_once()
    assert get.call_args.kwargs["timeout"] == 10


def test_rewrite_keeps_only_refs_the_notes_actually_cite(mocker):
    structured = mocker.MagicMock()
    structured.invoke.return_value = wn.Entries(entries=[wn.Entry(**{**ENTRY, "refs": [465, 999, 46]})])
    manager = mocker.patch("whats_new.whats_new.LLMManager")
    manager.return_value.get_llm.return_value.with_structured_output.return_value = structured

    [entry] = wn._rewrite("reduce search overhead (#465)\nfix filters (#4650)")

    # 999 is invented; 46 only appears inside #4650, so neither becomes a link.
    assert entry["refs"] == [465]


def test_rewrite_caps_entries(mocker):
    structured = mocker.MagicMock()
    structured.invoke.return_value = wn.Entries(entries=[wn.Entry(**ENTRY)] * 9)
    manager = mocker.patch("whats_new.whats_new.LLMManager")
    manager.return_value.get_llm.return_value.with_structured_output.return_value = structured

    entries = wn._rewrite("feat: x")

    assert entries == [ENTRY] * wn.MAX_ENTRIES
    assert "feat: x" in structured.invoke.call_args.args[0][1][1]


def _scheme_doc(mocker, doc_id, **data):
    doc = mocker.MagicMock(id=doc_id)
    doc.to_dict.return_value = {"created_at": datetime(2026, 11, 20, tzinfo=timezone.utc), **data}
    return doc


def _embedding(mocker, doc_id, created):
    snap = mocker.MagicMock(id=doc_id, exists=True, create_time=created)
    return snap


def test_recent_schemes_dates_each_scheme_by_the_reindex_that_made_it_searchable(mocker):
    nov16 = datetime(2026, 11, 16, 9, 6, tzinfo=timezone.utc)
    dec01 = datetime(2026, 12, 1, 8, 40, tzinfo=timezone.utc)
    db = mocker.MagicMock()
    query = db.collection.return_value.where.return_value.order_by.return_value.select.return_value.limit.return_value
    query.stream.return_value = [
        _scheme_doc(mocker, "older", scheme="Eldercare Grant", agency="AIC"),
        _scheme_doc(mocker, "pending", scheme="Not indexed yet"),
        _scheme_doc(mocker, "gone", scheme="Retired", status="retired"),
        _scheme_doc(mocker, "newer", scheme="Rent Relief"),
    ]
    db.get_all.return_value = [_embedding(mocker, "older", nov16), _embedding(mocker, "newer", dec01)]

    schemes = wn._recent_schemes(db)

    condition = db.collection.return_value.where.call_args.kwargs["filter"]
    assert (condition.field_path, condition.op_string) == ("created_at", ">=")
    assert (datetime.now(timezone.utc) - condition.value).days == wn.NEW_SCHEME_DAYS
    selected = db.collection.return_value.where.return_value.order_by.return_value.select.call_args.args[0]
    assert "approved_by" not in selected and "scraped_text" not in selected
    # Index metadata only: never pull the 2048-number vectors.
    assert db.get_all.call_args.kwargs["field_paths"] == []
    # Newest reindex first; the unindexed scheme waits for the next run; retired never shows.
    assert [(s["scheme_id"], s["added_on"]) for s in schemes] == [("newer", dec01), ("older", nov16)]
    assert schemes[1]["agency"] == "AIC"


def test_schemes_updated_at_is_when_the_index_was_last_rewritten(mocker):
    db = mocker.MagicMock()
    sample = mocker.MagicMock(update_time=datetime(2026, 12, 1, 8, 40, tzinfo=timezone.utc))
    db.collection.return_value.select.return_value.limit.return_value.stream.return_value = iter([sample])

    assert wn._schemes_updated_at(db) == sample.update_time
    db.collection.assert_called_once_with("schemes_embeddings")


def test_whats_new_returns_updates_with_entries_newest_first(mock_request, fake_firestore, mocker):
    fake_firestore.seed(
        "whatsNew", "v1.0.0", {"tag": "v1.0.0", "published_at": "2026-10-01T00:00:00Z", "entries": [ENTRY]}
    )
    fake_firestore.seed(
        "whatsNew", "v1.1.0", {"tag": "v1.1.0", "published_at": "2026-11-01T00:00:00Z", "entries": [ENTRY]}
    )
    fake_firestore.seed("whatsNew", "v1.0.1", {"tag": "v1.0.1", "published_at": "2026-10-15T00:00:00Z", "entries": []})
    mocker.patch("whats_new.whats_new.get_firestore_client", return_value=fake_firestore)
    mocker.patch("whats_new.whats_new._recent_schemes", return_value=[{"scheme_id": "abc"}])
    mocker.patch(
        "whats_new.whats_new._schemes_updated_at", return_value=datetime(2026, 12, 1, 8, 40, tzinfo=timezone.utc)
    )

    response = wn.whats_new(mock_request(method="GET"))

    assert response.status_code == 200
    assert "max-age" in response.headers["Cache-Control"]
    assert response.headers["Vary"] == "Origin"
    body = json.loads(response.get_data())
    assert [u["tag"] for u in body["updates"]] == ["v1.1.0", "v1.0.0"]
    assert body["new_schemes"] == [{"scheme_id": "abc"}]
    assert body["schemes_updated_at"] == "2026-12-01T08:40:00+00:00"


def test_whats_new_answers_warmup_without_reading_firestore(mock_request, mocker):
    client = mocker.patch("whats_new.whats_new.get_firestore_client")

    response = wn.whats_new(mock_request(method="GET", args={"is_warmup": "true"}))

    assert response.status_code == 200
    client.assert_not_called()


def test_whats_new_rejects_non_get(mock_request):
    assert wn.whats_new(mock_request(method="POST")).status_code == 405


def test_whats_new_returns_500_when_firestore_fails(mock_request, mocker):
    mocker.patch("whats_new.whats_new.get_firestore_client", side_effect=RuntimeError("down"))

    assert wn.whats_new(mock_request(method="GET")).status_code == 500
