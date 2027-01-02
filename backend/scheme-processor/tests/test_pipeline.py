"""What the pipeline saves for the reviewer. No network, model or Firestore."""

import asyncio
from unittest.mock import AsyncMock, MagicMock

import pytest
from app import pipeline
from app.clients import firestore


LIMIT = 1_048_487  # Firestore refuses a longer text, and with it every other field of the same write
RESEARCH = {
    "llm_fields": {"eligibility": "- Aged 60 or above"},
    "planning_area": "ROCHOR",
    "logo_url": None,
    "scheme_url": "https://charity.sg/",
    "scheme_name": "Befriending",
    "link_text": "",
    "research": {"notes": None, "to_check": []},
}


def run(monkeypatch, page, refuse=lambda data: len(data.get("scraped_text", "").encode()) > LIMIT):
    saved, db = {}, MagicMock()

    def update(data):
        if refuse(data):
            raise ValueError("400 The value of property is longer than 1048487 bytes")
        saved.update(data)

    db.collection.return_value.document.return_value.update.side_effect = update
    monkeypatch.setattr(pipeline, "get_firestore_client", lambda: db)
    monkeypatch.setattr(pipeline, "scrape_url", AsyncMock(return_value={"content": page, "logo_url": None, "error": None}))
    monkeypatch.setattr(pipeline, "research_scheme", AsyncMock(return_value=RESEARCH))
    monkeypatch.setattr(pipeline, "tag_taxonomy", lambda *_args: {})
    result = asyncio.run(pipeline.process_scheme("doc", "Befriending", "https://charity.sg/", {}))
    return result, saved


@pytest.mark.parametrize("page", ["A short page. " * 50, "x" * 3_000_000, "慈" * 1_000_000])
def test_a_page_of_any_size_keeps_the_draft(monkeypatch, page):
    result, saved = run(monkeypatch, page)

    assert result["success"] and saved["review_status"] == "pending"
    assert saved["pipeline_status"] == "completed" and saved["llm_fields"] == RESEARCH["llm_fields"]
    assert page.startswith(saved["scraped_text"]) and saved["scraped_text"]
    assert len(saved["scraped_text"].encode()) <= firestore.MAX_PAGE_TEXT_BYTES


def test_the_draft_is_saved_without_the_page_when_it_still_does_not_fit(monkeypatch):
    result, saved = run(monkeypatch, "A page", refuse=lambda data: bool(data.get("scraped_text")))

    assert result["success"] and saved["review_status"] == "pending"
    assert saved["llm_fields"] == RESEARCH["llm_fields"] and saved["scraped_text"] == ""


def test_nothing_is_up_for_review_when_the_draft_was_not_saved(monkeypatch):
    result, saved = run(monkeypatch, "A page", refuse=lambda data: "llm_fields" in data)

    assert "review_status" not in saved
    assert not result["success"] and "could not be saved" in result["error"]
    assert saved["pipeline_status"] == "failed"


def test_an_update_that_the_agent_did_not_finish_keeps_the_live_centres(monkeypatch):
    live = {"address": ["1 Bedok Road, Singapore 460001", "2 Tampines Road, Singapore 520002"], "planning_area": ["BEDOK", "TAMPINES"]}
    saved, db = {}, MagicMock()
    db.collection.return_value.document.return_value.get.return_value.to_dict.return_value = live
    db.collection.return_value.document.return_value.update.side_effect = saved.update
    monkeypatch.setattr(pipeline, "get_firestore_client", lambda: db)
    monkeypatch.setattr(pipeline, "scrape_url", AsyncMock(return_value={"content": "", "logo_url": None, "error": None}))
    monkeypatch.setattr(pipeline, "research_scheme", AsyncMock(return_value=None))
    monkeypatch.setattr(pipeline, "tag_taxonomy", lambda *_args: {})

    asyncio.run(pipeline.process_scheme("doc", "Befriending", "https://charity.sg/", {}, "update", "scheme-1"))

    assert saved["llm_fields"]["address"] == live["address"] and saved["planning_area"] == ["BEDOK", "TAMPINES"]


def test_an_update_keeps_a_live_rule_that_the_agent_could_not_find(monkeypatch):
    research = {**RESEARCH, "llm_fields": {"eligibility": "Contact Charity to check who can apply.", "summary": "New"}}
    saved, db = {}, MagicMock()
    db.collection.return_value.document.return_value.get.return_value.to_dict.return_value = {"eligibility": "Age 60"}
    db.collection.return_value.document.return_value.update.side_effect = saved.update
    monkeypatch.setattr(pipeline, "get_firestore_client", lambda: db)
    monkeypatch.setattr(pipeline, "scrape_url", AsyncMock(return_value={"content": "x", "logo_url": None, "error": None}))
    monkeypatch.setattr(pipeline, "research_scheme", AsyncMock(return_value=research))
    monkeypatch.setattr(pipeline, "tag_taxonomy", lambda *_args: {})

    asyncio.run(pipeline.process_scheme("doc", "Befriending", "https://charity.sg/", {}, "update", "scheme-1"))

    assert saved["llm_fields"] == {"summary": "New"}


@pytest.mark.parametrize("live_logo, saved_logo", [("https://a.sg/logo.png", None), (None, "https://a.sg/banner.jpg")])
def test_the_first_image_of_the_page_only_fills_a_missing_logo(monkeypatch, live_logo, saved_logo):
    saved, db = {}, MagicMock()
    db.collection.return_value.document.return_value.get.return_value.to_dict.return_value = {"image": live_logo}
    db.collection.return_value.document.return_value.update.side_effect = saved.update
    page = {"content": "x", "logo_url": "https://a.sg/banner.jpg", "error": None}
    monkeypatch.setattr(pipeline, "get_firestore_client", lambda: db)
    monkeypatch.setattr(pipeline, "scrape_url", AsyncMock(return_value=page))
    monkeypatch.setattr(pipeline, "research_scheme", AsyncMock(return_value=RESEARCH))
    monkeypatch.setattr(pipeline, "tag_taxonomy", lambda *_args: {})

    asyncio.run(pipeline.process_scheme("doc", "Befriending", "https://charity.sg/", {}, "update", "scheme-1"))

    assert saved["logo_url"] == saved_logo
