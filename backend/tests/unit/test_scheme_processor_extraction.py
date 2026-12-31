"""Scheme-processor LLM extraction: empty/cut-off replies must retry with a larger budget and never pass silently."""

import asyncio
import importlib
import json
import sys
import types
from pathlib import Path
from types import SimpleNamespace

import pytest


PROCESSOR_ROOT = Path(__file__).resolve().parents[2] / "scheme-processor"

PAGE = "Active Ageing Centres serve seniors with outreach and activities. " * 5
GOOD_JSON = json.dumps(
    {
        "llm_description": "Social activities for seniors",
        "summary": "Active ageing centres for seniors",
        "eligibility": "Seniors",
        "how_to_apply": "Walk in",
        "agency": "Fei Yue",
        "who_is_it_for": ["Seniors"],
        "what_it_gives": [],
        "scheme_type": [],
    }
)


def reply(content, finish_reason="stop"):
    return SimpleNamespace(
        choices=[SimpleNamespace(message=SimpleNamespace(content=content), finish_reason=finish_reason)],
        usage="usage",
    )


@pytest.fixture
def llm(monkeypatch):
    """Load llm_extractor against a fake litellm; replies are consumed in order and max_tokens recorded."""
    calls = []
    replies = []

    def completion(**kwargs):
        calls.append(kwargs)
        return replies.pop(0)

    fake = types.ModuleType("litellm")
    fake.completion = completion
    monkeypatch.setitem(sys.modules, "litellm", fake)
    monkeypatch.syspath_prepend(str(PROCESSOR_ROOT))
    monkeypatch.setenv("AZURE_OPENAI_API_KEY_SEA", "test-key")
    monkeypatch.setenv("AZURE_OPENAI_ENDPOINT_SEA", "https://example.invalid")
    for name in [n for n in sys.modules if n == "app" or n.startswith("app.")]:
        monkeypatch.delitem(sys.modules, name)
    module = importlib.import_module("app.services.llm_extractor")

    async def no_sleep(_):
        return None

    monkeypatch.setattr(asyncio, "sleep", no_sleep)
    return SimpleNamespace(module=module, calls=calls, replies=replies)


def run_extract(llm):
    return asyncio.run(llm.module.extract_with_llm(PAGE))


def test_first_budget_leaves_room_beyond_the_3000_tokens_that_reasoning_consumed_on_prod(llm):
    llm.replies.append(reply(GOOD_JSON))

    run_extract(llm)

    assert llm.calls[0]["max_completion_tokens"] > 3000


def test_empty_reply_retries_with_a_larger_budget_and_returns_the_fields(llm):
    llm.replies.extend([reply("", finish_reason="length"), reply(GOOD_JSON)])

    fields = run_extract(llm)

    assert fields["summary"] == "Active ageing centres for seniors"
    assert [c["max_completion_tokens"] for c in llm.calls] == list(llm.module.LLM_MAX_TOKENS)
    assert llm.calls[1]["max_completion_tokens"] > llm.calls[0]["max_completion_tokens"]


def test_reply_cut_off_at_the_cap_retries_instead_of_parsing_truncated_json(llm):
    llm.replies.extend([reply(GOOD_JSON[:40], finish_reason="length"), reply(GOOD_JSON)])

    fields = run_extract(llm)

    assert fields["agency"] == "Fei Yue"
    assert len(llm.calls) == 2


def test_invalid_json_retries_once_then_succeeds(llm):
    llm.replies.extend([reply("not json"), reply(GOOD_JSON)])

    fields = run_extract(llm)

    assert fields["summary"]
    assert len(llm.calls) == 2


def test_every_attempt_empty_returns_no_fields(llm):
    llm.replies.extend([reply(""), reply("")])

    assert run_extract(llm) == {}
    assert len(llm.calls) == 2


def test_each_call_is_bounded_by_a_timeout(llm):
    llm.replies.append(reply(GOOD_JSON))

    run_extract(llm)

    assert llm.calls[0]["timeout"] == llm.module.LLM_CALL_TIMEOUT_SECONDS


@pytest.fixture
def pipeline(llm, monkeypatch):
    """Load the pipeline with every external boundary replaced."""
    for name, attrs in {
        "app.clients.firestore": ("get_firestore_client", "save_draft", "update_scheme_entry"),
        "app.clients.onemap": ("PlanningAreaService",),
        "app.clients.slack_poster": ("post_to_slack_for_review",),
        "app.services.research_agent": ("research_scheme", "PageAttack"),
        "app.services.scraper": ("scrape_url",),
    }.items():
        stub = types.ModuleType(name)
        for attr in attrs:
            setattr(stub, attr, type(attr, (Exception,), {}) if attr == "PageAttack" else lambda *a, **k: None)
        monkeypatch.setitem(sys.modules, name, stub)
    sys.modules["app.clients.onemap"].PLANNING_AREAS = {"BEDOK", "TAMPINES"}
    return importlib.import_module("app.pipeline")


def run_pipeline(pipeline, monkeypatch, llm_fields, research=None):
    updates = []
    posted = []

    async def scrape(_url):
        return {"content": "Call us at hello@fycs.org.sg or 6123 4567. " + PAGE * 3, "logo_url": None, "error": None}

    async def extract(_text, scheme_name=""):
        return llm_fields

    async def research_scheme(*_args, **_kwargs):
        if isinstance(research, Exception):
            raise research
        return research

    monkeypatch.setattr(pipeline, "research_scheme", research_scheme)
    monkeypatch.setattr(pipeline, "scrape_url", scrape)
    monkeypatch.setattr(pipeline, "extract_with_llm", extract)
    monkeypatch.setattr(pipeline, "get_firestore_client", lambda: object())
    for save in ("save_draft", "update_scheme_entry"):
        monkeypatch.setattr(pipeline, save, lambda _db, _id, data: updates.append(data))
    monkeypatch.setattr(pipeline, "post_to_slack_for_review", lambda _id, data, _db: posted.append(data))

    result = asyncio.run(pipeline.process_scheme("doc1", "Fei Yue AAC", "https://fycs.org/x", {}))
    return result, updates[-1], posted[0]


def test_empty_llm_stage_is_flagged_for_review_not_completed(pipeline, monkeypatch):
    result, final_update, slack_data = run_pipeline(pipeline, monkeypatch, {})

    assert result["status"] == "needs_review"
    assert final_update["pipeline_status"] == "needs_review"
    assert "LLM extraction returned no fields" in final_update["pipeline_error"]
    assert slack_data["processing_status"] == "needs_review"


def test_fields_from_the_fallback_are_flagged_as_unchecked(pipeline, monkeypatch):
    result, final_update, _ = run_pipeline(pipeline, monkeypatch, {"summary": "ok", "llm_description": "ok"})

    assert result["status"] == "needs_review"
    assert "check eligibility, how to apply and contacts" in final_update["pipeline_error"]


RESEARCHED = {
    "scheme_name": "Fei Yue Active Ageing Centres",
    "scheme_url": "https://fycs.org/active-ageing",
    "logo_url": "https://fycs.org/logo.png",
    "planning_area": "BUKIT BATOK",
    "llm_fields": {"phone": "6569 0381", "email": None, "llm_description": "Centres for seniors.", "agency": "Fei Yue"},
    "link_text": "Active ageing page text",
    "research": {"concern": "none", "duplicate_of": None, "notes": "The name changed.", "to_check": []},
}


def test_researched_fields_fill_the_entry_and_the_card(pipeline, monkeypatch):
    monkeypatch.setattr(pipeline, "tag_taxonomy", lambda *_: {"who_is_it_for": ["Seniors"], "what_it_gives": None})

    result, entry, card = run_pipeline(pipeline, monkeypatch, {"summary": "unused"}, research=RESEARCHED)

    assert result["status"] == "completed"
    # The form reads the entry, so the reviewer opens it with the researched name, link and area.
    assert (entry["Scheme"], entry["Link"]) == ("Fei Yue Active Ageing Centres", "https://fycs.org/active-ageing")
    assert entry["planning_area"] == card["planning_area"] == "BUKIT BATOK"
    assert entry["scraped_text"] == "Active ageing page text"
    # The regex would have added hello@fycs.org.sg and 6123 4567 from the page.
    assert entry["llm_fields"]["phone"] == "6569 0381"
    assert entry["llm_fields"]["email"] is None
    assert entry["llm_fields"]["who_is_it_for"] == ["Seniors"]
    # What was submitted is kept.
    assert entry["research"]["submitted_name"] == "Fei Yue AAC"
    assert entry["research"]["submitted_link"] == "https://fycs.org/x"


def test_without_research_the_entry_keeps_the_submitted_name_and_link(pipeline, monkeypatch):
    _, entry, _ = run_pipeline(pipeline, monkeypatch, {"summary": "ok", "llm_description": "ok"})

    assert "Scheme" not in entry and "Link" not in entry
    assert "hello@fycs.org.sg" in entry["llm_fields"]["email"]


def test_a_page_that_attacks_the_model_goes_to_manual_review_without_its_contacts(pipeline, monkeypatch):
    result, entry, card = run_pipeline(pipeline, monkeypatch, {"summary": "unused"}, research=pipeline.PageAttack("x"))

    assert result["status"] == entry["pipeline_status"] == card["processing_status"] == "needs_review"
    assert "tries to control AI tools" in entry["pipeline_error"]
    assert entry["llm_fields"] == {}


def test_a_missing_planning_area_is_flagged(pipeline, monkeypatch):
    monkeypatch.setattr(pipeline, "tag_taxonomy", lambda *_: {})
    problem = "no confirmed address, so no planning area"
    research = {**RESEARCHED, "planning_area": None, "research": {**RESEARCHED["research"], "to_check": [problem]}}

    result, entry, _ = run_pipeline(pipeline, monkeypatch, {}, research=research)

    assert result["status"] == "needs_review"
    assert problem in entry["pipeline_error"]
    assert entry["planning_area"] == "No Location"
