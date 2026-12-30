"""Unit tests for the monthly content-change check (app/content_check.py).

Firestore, the scraper and the AI reviewer are replaced by in-memory fakes.
"""

import asyncio
import hashlib
from datetime import datetime, timezone

import pytest
from app import content_check
from app.content_check import (
    DIFF_TRUNCATION_MARKER,
    MAX_SNAPSHOT_BYTES,
    SNAPSHOT_TRUNCATION_MARKER,
    ReviewError,
    _words,
    changed_pages,
    check_scheme,
    contact_check,
    contacts,
    filter_suggestions,
    format_pages,
    norm_url,
    normalized_diff,
    page_entries,
    page_hash,
    phone_key,
    research_changes,
    scraped_pages,
    truncate_record_diff,
    truncate_snapshot_pages,
)
from app.services.research_agent import PageAttack


NOW = datetime(2026, 11, 1, tzinfo=timezone.utc)
LINK = "https://example.org/aid"


class FakeStore:
    """Same methods as ContentStore, backed by dicts."""

    db = None

    def __init__(self, scheme=None):
        self.scheme = scheme
        self.fail_streak = 0
        self.stamped = None
        self.records = []
        self.texts = {norm_url(u): _words(t) for u, t in (scheme.get("_old_pages") or {}).items()} if scheme else {}

    def get_scheme(self, scheme_id):
        return self.scheme

    def record_failure(self, scheme_id):
        self.fail_streak += 1

    def get_texts(self, scheme_id):
        return dict(self.texts)

    def save_pages(self, scheme_id, pages, *args):
        self.scheme["content_pages"] = pages
        if len(args) == 2:
            new, now = args
            for k, p in new.items():
                self.texts[k] = p.get("normalized_text", "")
            self.stamped = now
        elif len(args) == 1:
            self.stamped = args[0]

    def save_flagged(self, scheme_id, record, now):
        self.records.append(record)
        self.stamped = now
        return "check-1"


def baseline(pages):
    """content_pages as a baseline run would have stored them for {url: text}."""
    return page_entries(scraped_pages({"pages": [{"url": u, "text": t} for u, t in pages.items()]}))


def scheme(old_pages=None, **extra):
    fields = {"scheme": "Aid Fund", "agency": "Example Org", "link": LINK, "eligibility": "Age 60 and above"}
    if old_pages is not None:
        fields["content_pages"] = baseline(old_pages)
        fields["_old_pages"] = old_pages
    return {**fields, **extra}


def scraper(pages=None, error=None, main=None):
    """pages: {url: full text}; main: {url: pruned main text}."""

    async def scrape(url):
        return {
            "content": "",
            "error": error,
            "pages": [{"url": u, "text": t, "main_text": (main or {}).get(u, "")} for u, t in (pages or {}).items()],
        }

    return scrape


def reviewer(changes=None, error=None):
    calls = []

    async def review(scheme, pages):
        calls.append(pages)
        if error:
            raise error if isinstance(error, Exception) else ReviewError(error)
        return changes or []

    review.calls = calls
    return review


def researcher(values=None, researched=True, concerns=(), notes=(), error=None):
    """Gives each out-of-date field the value in `values`, or keeps the quick reviewer's."""
    calls = []

    async def research(db, scheme_id, scheme, scraped, suggestions):
        calls.append({"scheme_id": scheme_id, "scraped": scraped, "fields": [s["field"] for s in suggestions]})
        if error:
            raise error
        return {
            "suggestions": [{**s, "new_value": (values or {}).get(s["field"], s["new_value"])} for s in suggestions],
            "researched": researched,
            "concerns": list(concerns),
            "notes": list(notes),
        }

    research.calls = calls
    return research


def run(store, scrape=None, review=None, research=None):
    return asyncio.run(
        check_scheme(
            "s1", store, scrape or scraper({LINK: "x"}), review or reviewer(), research or researcher(), now=NOW
        )
    )


#### Skips


@pytest.mark.parametrize(
    "fields, detail",
    [
        ({"link_suspect": True}, "link suspect"),
        ({"status": "inactive"}, "status inactive"),
        ({"status": "retired"}, "status retired"),
        ({"link": ""}, "no link"),
    ],
)
def test_skips_without_scraping(fields, detail):
    store = FakeStore(scheme(**fields))
    result = run(store, scrape=scraper(error="should not scrape"))
    assert (result["outcome"], result["detail"]) == ("skipped", detail)
    assert store.fail_streak == 0 and store.stamped is None


def test_missing_scheme():
    assert run(FakeStore(None))["outcome"] == "not_found"


#### Scrape failure and baseline


def test_failed_scrape_counts_and_leaves_hashes():
    store = FakeStore(scheme({LINK: "old"}))
    before = list(store.scheme["content_pages"])
    review = reviewer()
    result = run(store, scrape=scraper(error="MANUAL_REVIEW_NEEDED: Cloudflare"), review=review)
    assert result["outcome"] == "scrape_failed"
    assert store.fail_streak == 1
    assert store.scheme["content_pages"] == before
    assert store.stamped is None and review.calls == []


def test_blank_scrape_counts_as_failed():
    store = FakeStore(scheme())
    assert run(store, scrape=scraper({LINK: "  \n"}))["outcome"] == "scrape_failed"
    assert store.fail_streak == 1


def test_first_check_saves_hashes_and_contacts_without_ai():
    store = FakeStore(scheme())
    review = reviewer()
    result = run(store, scrape=scraper({LINK: "Call 6123 4567", LINK + "/apply": "b"}), review=review)
    assert result["outcome"] == "baseline"
    assert store.scheme["content_pages"] == [
        {"url": LINK, "hash": page_hash("Call 6123 4567"), "contacts": ["61234567"]},
        {"url": LINK + "/apply", "hash": page_hash("b"), "contacts": []},
    ]
    assert "text" not in store.scheme["content_pages"][0]
    assert store.stamped == NOW and review.calls == []


#### Compare


def test_same_hashes_skip_ai():
    store = FakeStore(scheme({LINK: "same"}))
    review = reviewer()
    assert run(store, scrape=scraper({LINK: "same"}), review=review)["outcome"] == "unchanged"
    assert review.calls == [] and store.stamped == NOW


def test_formatting_only_change_keeps_hash():
    store = FakeStore(scheme({LINK: "Opening hours: 9am, Mon-Fri"}))
    review = reviewer()
    result = run(store, scrape=scraper({LINK: "**opening hours** 9am\n\nmon fri"}), review=review)
    assert result["outcome"] == "unchanged" and review.calls == []


def test_hash_uses_main_text_so_footer_noise_is_ignored():
    store = FakeStore(scheme())
    run(store, scrape=scraper({LINK: "Main\nFooter (c) 2026"}, main={LINK: "Main"}))
    review = reviewer()
    result = run(store, scrape=scraper({LINK: "Main\nFooter (c) 2027"}, main={LINK: "Main"}), review=review)
    assert result["outcome"] == "unchanged" and review.calls == []


def test_only_changed_pages_go_to_ai_as_full_text():
    store = FakeStore(scheme({LINK: "Age 60 and above", LINK + "/about": "About us"}))
    review = reviewer([])
    run(store, scrape=scraper({LINK: "Age 65 and above\nFooter", LINK + "/about": "About us"}), review=review)
    assert review.calls == [f"Page: {LINK}\n Age\n-60\n+65\n and above\n+Footer"]


def test_ai_sees_added_text_with_its_capitals_and_punctuation():
    """#497: the AI copied values from normalized text, so approvals saved them lowercase."""
    address = "490 Lorong 6 Toa Payoh, HDB Hub #05-10, Singapore 310490"
    store = FakeStore(scheme({LINK: "Visit us at our centre."}))
    review = reviewer([])
    main = f"Visit us at [{address}](https://maps.example.org/x)."
    run(store, scrape=scraper({LINK: main + "\n\nFooter"}, main={LINK: main}), review=review)
    assert review.calls == [f"Page: {LINK}\n Visit us at\n-our centre\n+{address}."]
    # Snapshots and hashes stay normalized, so change detection is unchanged.
    assert store.texts[norm_url(LINK)] == "visit us at 490 lorong 6 toa payoh hdb hub 05 10 singapore 310490"


def test_new_page_is_sent_as_the_page_writes_it():
    new = scraped_pages({"pages": [{"url": LINK, "text": "Call HDB Hub #05-10,\n\nMon-Fri."}]})
    expected = f"Page: {LINK}\nNew page (no previous snapshot):\n+Call HDB Hub #05-10, Mon-Fri."
    assert format_pages([LINK], new) == expected


def test_text_before_the_first_word_is_kept():
    new = scraped_pages({"pages": [{"url": LINK, "text": "#05-10, HDB Hub"}]})
    assert format_pages([LINK], new).endswith("\n+#05-10, HDB Hub")


def test_added_value_keeps_its_prefix_when_the_diff_line_starts_there():
    diff = normalized_diff("call 6123 4567 mon fri", "call 65 6123 4567 mon fri", "Call +65 6123 4567, Mon-Fri.")
    assert diff == " Call\n++65\n 6123 4567, Mon-Fri."


def test_page_text_that_does_not_line_up_falls_back_to_normalized_words():
    new = scraped_pages({"pages": [{"url": LINK, "text": "İstanbul office"}]})  # İ lowercases to 2 chars
    assert format_pages([LINK], new).endswith(f"\n+{new[norm_url(LINK)]['normalized_text']}")


def test_not_flagged_saves_new_hashes():
    store = FakeStore(scheme({LINK: "Opening hours 9am", LINK + "/news": "old news"}))
    result = run(store, scrape=scraper({LINK: "Opening hours 10am"}), review=reviewer([]))
    assert result["outcome"] == "unchanged"
    assert store.scheme["content_pages"] == baseline({LINK: "Opening hours 10am"})  # /news dropped


def test_flagged_keeps_old_hashes_and_writes_record():
    store = FakeStore(scheme({LINK: "Age 60 and above"}))
    before = list(store.scheme["content_pages"])
    change = {"field": "eligibility", "new_value": "Age 65 and above", "quote": "Age 65", "page_url": LINK}
    result = run(store, scrape=scraper({LINK: "Age 65 and above"}), review=reviewer([change]))
    assert (result["outcome"], result["check_id"]) == ("flagged", "check-1")
    assert store.scheme["content_pages"] == before
    record = store.records[0]
    assert record["status"] == "pending" and record["suggestions"] == [change]
    assert record["pages"] == [{"url": LINK, "change": "changed"}]
    assert record["review_input_truncated"] is False
    # The new hashes travel with the flag, to be saved once a volunteer decides.
    assert record["new_pages"] == baseline({LINK: "Age 65 and above"})
    assert record["new_snapshot"]["pages"][hashlib.sha256(LINK.encode()).hexdigest()]["text"] == "age 65 and above"
    assert record["new_snapshot"]["updated_at"] == NOW


def test_review_error_writes_nothing():
    store = FakeStore(scheme({LINK: "old"}))
    before = list(store.scheme["content_pages"])
    result = run(store, scrape=scraper({LINK: "new"}), review=reviewer(error="RateLimitError"))
    assert result["outcome"] == "error"
    assert store.stamped is None and store.scheme["content_pages"] == before


def test_removed_contact_flags_even_without_ai_suggestion():
    store = FakeStore(scheme({LINK: "Call 6123 4567 for help"}))
    result = run(store, scrape=scraper({LINK: "Call 6999 8888 for help"}), review=reviewer([]))
    assert result["outcome"] == "flagged"
    assert store.records[0]["contact_check"] == [
        {"contact": "61234567", "pages": [LINK], "replacements": ["6999 8888"]}
    ]


@pytest.mark.parametrize(
    "written, key",
    [
        ("6123 4567", "61234567"),
        ("6123-4567", "61234567"),
        ("+65 6123 4567", "61234567"),
        ("(65) 6123 4567", "61234567"),
        ("6512 3456", "65123456"),  # Local number that starts with 65
        ("1800 123 4567", "18001234567"),
        ("1900 123 4567", "19001234567"),
    ],
)
def test_phone_key(written, key):
    assert phone_key(written) == key


def test_contacts_keep_1800_numbers_whole():
    assert contacts("Call 1800 123 4567") == ["18001234567"]


def test_same_number_written_differently_is_not_gone():
    old = {LINK: {"contacts": contacts("Call 6123 4567")}}
    new = {LINK: {"url": LINK, "text": "Call +65 6123-4567"}}
    assert contact_check(old, new) == []


def test_new_1800_number_is_offered_as_the_page_writes_it():
    old = {LINK: {"contacts": contacts("Call 6123 4567")}}
    new = {LINK: {"url": LINK, "text": "Call 1800 123 4567"}}
    assert contact_check(old, new) == [{"contact": "61234567", "pages": [LINK], "replacements": ["1800 123 4567"]}]


def test_international_number_is_offered_once_with_its_prefix():
    old = {LINK: {"contacts": contacts("Call 6123 4567")}}
    new = {LINK: {"url": LINK, "text": "Call +65 6999 8888"}}
    assert contact_check(old, new)[0]["replacements"] == ["+65 6999 8888"]


def test_footer_contact_change_flags_when_main_text_hash_is_same():
    store = FakeStore(scheme())
    run(store, scrape=scraper({LINK: "Main\nCall 6123 4567"}, main={LINK: "Main"}))
    review = reviewer()
    result = run(store, scrape=scraper({LINK: "Main\nCall 6999 8888"}, main={LINK: "Main"}), review=review)
    assert result["outcome"] == "flagged" and review.calls == []
    assert store.records[0]["pages"] == []
    assert store.records[0]["contact_check"][0]["contact"] == "61234567"


#### Helpers


def test_pages_matched_by_url_not_order():
    old = {norm_url(e["url"]): e for e in baseline({LINK: "a", LINK + "/b": "b"})}
    new = scraped_pages({"pages": [{"url": LINK + "/b/", "text": "b"}, {"url": LINK + "?utm_source=x", "text": "a"}]})
    assert changed_pages(old, new) == []


def test_added_page_is_changed_and_removed_page_is_not():
    old = {norm_url(e["url"]): e for e in baseline({LINK + "/old": "gone"})}
    new = scraped_pages({"pages": [{"url": LINK + "/new", "text": "new"}]})
    assert changed_pages(old, new) == [{"url": LINK + "/new", "change": "added"}]


def test_hash_keeps_numbers_intact():
    assert page_hash("Grant: $3,500") != page_hash("Grant: $35.00")
    assert page_hash("Grant: $3,500") == page_hash("grant $3,500")


def test_review_input_is_not_capped():
    new = scraped_pages({"pages": [{"url": LINK, "text": "x" * 250_000}]})
    text = format_pages([LINK], new)
    assert len(text) >= 250_000


def test_scraped_pages_drops_trackers_and_keeps_longest_copy():
    pages = scraped_pages(
        {
            "pages": [
                {"url": LINK, "text": "short"},
                {"url": LINK + "/", "text": "longer\n![](https://pixel.wp.com/g.gif?rand=1)"},
            ]
        }
    )
    assert pages == {
        norm_url(LINK): {
            "url": LINK + "/",
            "text": "longer",
            "main_text": "longer",
            "normalized_text": "longer",
            "hash": page_hash("longer"),
        }
    }


def test_scraped_pages_converts_html():
    pages = scraped_pages(
        {"pages": [{"url": LINK, "text": "<html><body><script>x()</script><p>Hello</p></body></html>"}]}
    )
    assert pages[norm_url(LINK)]["text"] == "Hello"


def test_filter_drops_contacts_copy_backs_and_unknown_fields():
    stored = {"eligibility": "Age 60 and above.", "summary": "Helps seniors"}
    changes = [
        {"field": "phone", "new_value": "6999 8888"},
        {"field": "eligibility", "new_value": "age 60 and above"},  # same words: copy-back
        {"field": "not_a_field", "new_value": "x"},
        {"field": "unknown_tag", "new_value": ["Seniors"]},  # tags belong to the taxonomy tagger
        "not a dict",
        {"field": "summary", "new_value": "Helps seniors and caregivers"},
    ]
    assert filter_suggestions(changes, stored) == [changes[-1]]


def test_contact_in_link_is_not_a_phone_number():
    old = {
        norm_url(e["url"]): e for e in baseline({LINK: "![logo](https://cdn.example.org/487c6111-2149-abcd/logo.png)"})
    }
    new = scraped_pages(
        {"pages": [{"url": LINK, "text": "![logo](https://cdn.example.org/ffff0000-1111-abcd/logo.png)"}]}
    )
    assert old[norm_url(LINK)]["contacts"] == []
    assert contact_check(old, new) == []


def test_truncate_record_diff_keeps_small_record_intact():
    record = {
        "scheme_id": "s1",
        "diff": "small diff",
        "text_diff": "small diff",
        "review_input_truncated": False,
    }
    truncated = truncate_record_diff(record)
    assert truncated == record
    assert "diff_truncated" not in truncated


def test_truncate_record_diff_caps_large_diff_within_1mb():
    large_diff = "diff line +added -removed\n" * 40_000  # ~1MB
    record = {
        "scheme_id": "s1",
        "diff": large_diff,
        "text_diff": large_diff,
        "review_input_truncated": False,
    }
    truncated = truncate_record_diff(record)
    import json

    size = len(json.dumps(truncated, ensure_ascii=False, default=str).encode("utf-8"))
    assert size <= MAX_SNAPSHOT_BYTES
    assert truncated["diff_truncated"] is True
    assert truncated["diff"].endswith(DIFF_TRUNCATION_MARKER)
    assert truncated["text_diff"].endswith(DIFF_TRUNCATION_MARKER)


def test_truncate_snapshot_pages_keeps_small_snapshot_intact():
    payload = {
        "h1": {"url": "https://example.com/1", "text": "hello"},
        "h2": {"url": "https://example.com/2", "text": "world"},
    }
    truncated = truncate_snapshot_pages(payload, NOW)
    assert truncated == payload


def test_truncate_snapshot_pages_caps_large_pages_within_1mb():
    large_text = "word " * 300_000  # ~1.5MB
    payload = {
        "h1": {"url": "https://example.com/1", "text": large_text},
        "h2": {"url": "https://example.com/2", "text": "short intro"},
    }
    truncated = truncate_snapshot_pages(payload, NOW)
    import json

    size = len(json.dumps({"pages": truncated, "updated_at": NOW}, ensure_ascii=False, default=str).encode("utf-8"))
    assert size <= MAX_SNAPSHOT_BYTES
    assert truncated["h2"]["text"] == "short intro"  # smaller page preserved intact
    assert truncated["h1"]["text"].endswith(SNAPSHOT_TRUNCATION_MARKER)


def test_large_diff_provides_full_text_to_llm_but_truncates_for_firestore():
    import json

    huge_new_text = "Grant information updated: " + "detailed eligibility terms and conditions. " * 30_000  # >1.2MB
    store = FakeStore(scheme({LINK: "Grant information old."}))
    llm_received_texts = []

    async def fake_review(scheme_data, pages_text):
        llm_received_texts.append(pages_text)
        return [
            {"field": "eligibility", "new_value": "Updated terms", "quote": "terms and conditions", "page_url": LINK}
        ]

    result = run(store, scrape=scraper({LINK: huge_new_text}), review=fake_review)

    assert result["outcome"] == "flagged"
    # LLM receives the full, untruncated text
    assert len(llm_received_texts) == 1
    assert len(llm_received_texts[0]) >= 1_000_000

    # The record stored in Firestore is safely truncated below 1MB
    record = store.records[0]
    record_size = len(json.dumps(record, ensure_ascii=False, default=str).encode("utf-8"))
    assert record_size <= MAX_SNAPSHOT_BYTES
    assert record["diff_truncated"] is True
    assert record["diff"].endswith(DIFF_TRUNCATION_MARKER)
    assert record["review_input_truncated"] is False


def test_truncate_record_diff_caps_large_new_snapshot():
    import json

    large_text = "word " * 300_000  # ~1.5MB
    record = {
        "scheme_id": "s1",
        "diff": "some diff",
        "text_diff": "some diff",
        "new_snapshot": {
            "pages": {"h1": {"url": "https://example.com", "text": large_text}},
            "updated_at": NOW,
        },
    }
    truncated = truncate_record_diff(record)
    size = len(json.dumps(truncated, ensure_ascii=False, default=str).encode("utf-8"))
    assert size <= MAX_SNAPSHOT_BYTES
    assert truncated["new_snapshot"]["pages"]["h1"]["text"].endswith(SNAPSHOT_TRUNCATION_MARKER)


def test_truncate_record_diff_caps_large_new_snapshot():
    import json

    large_text = "word " * 300_000  # ~1.5MB
    record = {
        "scheme_id": "s1",
        "diff": "some diff",
        "text_diff": "some diff",
        "new_snapshot": {
            "pages": {"h1": {"url": "https://example.com", "text": large_text}},
            "updated_at": NOW,
        },
    }
    truncated = truncate_record_diff(record)
    size = len(json.dumps(truncated, ensure_ascii=False, default=str).encode("utf-8"))
    assert size <= MAX_SNAPSHOT_BYTES
    assert truncated["new_snapshot"]["pages"]["h1"]["text"].endswith(SNAPSHOT_TRUNCATION_MARKER)


#### Research of out-of-date listings (#606)


OLD_PAGE, NEW_PAGE = {LINK: "Open to those aged 60 and above"}, {LINK: "Open to those aged 65 and above"}
STALE = {"field": "eligibility", "new_value": "Age 65 and above", "quote": "aged 65 and above", "page_url": LINK}


@pytest.mark.parametrize(
    "new_pages, changes",
    [(OLD_PAGE, [STALE]), (NEW_PAGE, []), (NEW_PAGE, [{**STALE, "new_value": "age 60 and above."}])],
    ids=["page did not change", "change does not matter", "suggestion says the same as the listing"],
)
def test_agent_runs_only_when_a_field_is_out_of_date(new_pages, changes):
    store, research = FakeStore(scheme(OLD_PAGE)), researcher()
    assert run(store, scraper(new_pages), reviewer(changes), research)["outcome"] == "unchanged"
    assert research.calls == [] and store.records == []


def test_out_of_date_field_gets_the_agents_value_and_keeps_the_quote():
    store = FakeStore(scheme(OLD_PAGE))
    research = researcher({"eligibility": "- Aged 65 and above"}, notes=["how to apply could not be confirmed"])
    result = run(store, scraper(NEW_PAGE), reviewer([STALE]), research)

    assert result["outcome"] == "flagged" and "not researched" not in result["detail"]
    [call] = research.calls
    assert call["scheme_id"] == "s1" and call["fields"] == ["eligibility"]
    assert call["scraped"]["pages"][0]["text"] == NEW_PAGE[LINK]  # the scrape that the check already did
    [record] = store.records
    assert record["suggestions"] == [{**STALE, "new_value": "- Aged 65 and above"}]
    assert record["researched"] is True
    assert record["review_notes"] == ["how to apply could not be confirmed"]


def test_failed_research_still_flags_and_shows_in_the_summary():
    store = FakeStore(scheme(OLD_PAGE))
    result = run(store, scraper(NEW_PAGE), reviewer([STALE]), researcher(researched=False, notes=["Not researched"]))
    assert result["outcome"] == "flagged" and "not researched" in result["detail"]
    [record] = store.records
    assert record["suggestions"] == [STALE] and record["researched"] is False


def test_nothing_is_flagged_when_the_agent_says_the_listing_is_still_right():
    store = FakeStore(scheme(OLD_PAGE, eligibility='Age 60 and above [1](https://example.org/a.pdf "Fact sheet")'))
    result = run(store, scraper(NEW_PAGE), reviewer([STALE]), researcher({"eligibility": "Age 60 and above"}))
    assert result["outcome"] == "unchanged" and store.records == []
    assert store.scheme["content_pages"] == baseline(NEW_PAGE)


def test_a_concern_is_flagged_even_with_no_field_to_change():
    store = FakeStore(scheme(OLD_PAGE))
    research = researcher(
        {"eligibility": "Age 60 and above"}, concerns=["This scheme seems to have ended"], notes=["Closed in May"]
    )
    assert run(store, scraper(NEW_PAGE), reviewer([STALE]), research)["outcome"] == "flagged"
    assert store.records[0]["review_notes"] == ["This scheme seems to have ended", "Closed in May"]


def test_contact_gone_alone_does_not_run_the_agent():
    store, research = FakeStore(scheme({LINK: "Call 6123 4567 for help"})), researcher()
    result = run(store, scraper({LINK: "Call us for help"}), reviewer(), research)
    assert result["outcome"] == "flagged" and research.calls == []
    assert store.records[0]["researched"] is None and store.records[0]["review_notes"] == []


def found(
    concern="none", notes=None, to_check=(), name="Aid Fund", link=LINK, area="No Location", logo=None, **fields
):
    """What research_scheme returns."""
    return {
        "scheme_name": name,
        "scheme_url": link,
        "link_text": "page text",
        "planning_area": area,
        "logo_url": logo,
        "llm_fields": fields,
        "research": {"concern": concern, "duplicate_name": None, "notes": notes, "to_check": list(to_check)},
    }


def run_research_changes(monkeypatch, outcome, *suggestions, tags=None, **live):
    """research_changes with the agent and the tagger replaced. Returns its result and what the agent was given."""
    given = {}

    async def fake_research(db, name, link, scraped, **kwargs):
        given.update(kwargs, name=name, link=link, scraped=scraped)
        if isinstance(outcome, Exception):
            raise outcome
        return outcome

    def fake_tags(fields, name, text):
        given["tagged"] = True
        return tags or {}

    monkeypatch.setattr(content_check, "research_scheme", fake_research)
    monkeypatch.setattr(content_check, "tag_taxonomy", fake_tags)
    result = asyncio.run(research_changes("db", "s1", scheme(**live), {"content": "page"}, list(suggestions)))
    return result, given


def test_agent_is_told_what_changed(monkeypatch):
    result, given = run_research_changes(
        monkeypatch, found(eligibility="- Aged 65 and above", summary="New words"), STALE
    )
    assert (given["name"], given["link"], given["target_scheme_id"]) == ("Aid Fund", LINK, "s1")
    assert "eligibility" in given["request_note"] and STALE["quote"] in given["request_note"]
    assert result == {
        "suggestions": [{**STALE, "new_value": "- Aged 65 and above"}],  # not the summary: nothing said that it's old
        "researched": True,
        "concerns": [],
        "notes": [],
    }
    assert "tagged" not in given


def test_out_of_date_tags_come_from_the_tagger(monkeypatch):
    stale = {**STALE, "field": "who_is_it_for", "new_value": ["Adults"]}
    result, _ = run_research_changes(monkeypatch, found(summary="x"), stale, tags={"who_is_it_for": ["Seniors"]})
    assert result["suggestions"][0]["new_value"] == ["Seniors"]


@pytest.mark.parametrize("value", [None, ""])
def test_a_value_the_agent_cannot_give_stays_and_is_named(monkeypatch, value):
    stale = {**STALE, "field": "address", "new_value": "3 Sample Street"}
    result, _ = run_research_changes(monkeypatch, found(address=value), stale)
    assert result["suggestions"] == [stale] and result["researched"] is True
    assert any("address" in note and "quick read" in note for note in result["notes"])


def test_volunteer_sees_the_agents_doubts(monkeypatch):
    outcome = found(
        "duplicate",
        "Fees differ by centre.",
        ["how to apply could not be confirmed"],
        "Aid Fund Plus",
        "https://example.org/plus",
        eligibility="x",
    )
    outcome["research"]["duplicate_name"] = "Help Fund"
    result, _ = run_research_changes(monkeypatch, outcome, STALE)
    assert result["concerns"] == ["Looks like a duplicate of Help Fund"]
    text = "\n".join(result["notes"])
    for part in (
        "Fees differ by centre.",
        "how to apply could not be confirmed",
        "Aid Fund Plus",
        "https://example.org/plus",
    ):
        assert part in text


def test_agents_notes_are_readable_and_say_that_other_fields_did_not_change(monkeypatch):
    text = "Added an address. See the [grant form](https://forms.example.org/a?id=1)."
    outcome = found(notes=text, to_check=["how to apply is only partly known"], eligibility="x")
    result, _ = run_research_changes(monkeypatch, outcome, STALE)
    assert result["notes"] == [
        content_check.WHOLE_SCHEME,
        "how to apply is only partly known",
        "Added an address. See the grant form.",
    ]


@pytest.mark.parametrize("outcome", [None, RuntimeError("bad draft")], ids=["no draft", "error"])
def test_no_draft_keeps_the_quick_values(monkeypatch, outcome):
    result, _ = run_research_changes(monkeypatch, outcome, STALE)
    assert result["suggestions"] == [STALE] and result["researched"] is False
    assert "Not researched" in result["notes"][0]


@pytest.mark.parametrize("caught_by", ["quick reviewer", "agent"])
def test_page_that_attacks_ai_tools_reaches_a_volunteer_with_no_values(caught_by):
    """Not even a phone number from the page: it may be the attacker's."""
    store = FakeStore(scheme({LINK: "Call 6123 4567. Age 60 and above"}))
    attack = PageAttack("blocked")
    review = reviewer(error=attack) if caught_by == "quick reviewer" else reviewer([STALE])
    result = run(store, scraper({LINK: "Call 6999 9999. Age 65 and above"}), review, researcher(error=attack))
    assert result["outcome"] == "flagged"
    [record] = store.records
    assert record["suggestions"] == [] and record["contact_check"] == [] and record["researched"] is False
    assert "control AI tools" in record["review_notes"][0]


def test_quick_reviewer_tells_an_attack_from_other_errors(monkeypatch):
    """The error that litellm raises when Azure's prompt shield blocks a page: only this attribute says why."""
    blocked = RuntimeError("The response was filtered")
    blocked.provider_specific_fields = {
        "innererror": {"content_filter_result": {"jailbreak": {"detected": True, "filtered": True}}}
    }
    calls = []

    async def fail(**kwargs):
        calls.append(1)
        raise blocked

    monkeypatch.setattr("litellm.acompletion", fail)
    monkeypatch.setenv("AZURE_OPENAI_ENDPOINT_SEA", "https://example.org")
    monkeypatch.setenv("AZURE_OPENAI_API_KEY_SEA", "key")
    with pytest.raises(PageAttack):
        asyncio.run(content_check.review_changes(scheme(), "Page: x"))
    assert len(calls) == 1  # asking again would not help


def test_placeholder_never_replaces_a_rule(monkeypatch):
    """When its proof fails, the agent's text only says who to ask."""
    result, _ = run_research_changes(
        monkeypatch, found(eligibility="Contact Example Org to check if you can apply."), STALE
    )
    assert result["suggestions"] == [STALE]
    assert any("eligibility" in note and "quick read" in note for note in result["notes"])


@pytest.mark.parametrize("confirmed, words", [(True, "is paused"), (False, "may be paused")])
def test_volunteer_is_told_of_a_pause(monkeypatch, confirmed, words):
    outcome = found(eligibility="x")
    outcome["research"]["paused"] = {"notice": "No intake until further notice", "url": LINK, "confirmed": confirmed}
    [concern] = run_research_changes(monkeypatch, outcome, STALE)[0]["concerns"]
    assert words in concern and "No intake until further notice" in concern and LINK in concern


def test_new_address_brings_its_planning_area(monkeypatch):
    stale = {**STALE, "field": "address", "new_value": "254 Outram Road"}
    result, _ = run_research_changes(
        monkeypatch, found(address="254 Outram Road, Singapore 169051", area="OUTRAM"), stale
    )
    assert [(s["field"], s["new_value"]) for s in result["suggestions"]] == [
        ("address", "254 Outram Road, Singapore 169051"),
        ("planning_area", "OUTRAM"),
    ]
    result, _ = run_research_changes(monkeypatch, found(address="", area="No Location"), stale)
    assert [s["field"] for s in result["suggestions"]] == ["address"]


def test_planning_area_is_kept_unless_it_is_the_same():
    stale = {**STALE, "field": "address", "new_value": "254 Outram Road"}

    async def with_area(db, scheme_id, scheme, scraped, suggestions):
        area = {**stale, "field": "planning_area", "new_value": "OUTRAM"}
        return {"suggestions": [*suggestions, area], "researched": True, "concerns": [], "notes": []}

    for live, fields in (("BEDOK", ["address", "planning_area"]), (["OUTRAM"], ["address"])):
        store = FakeStore(scheme(OLD_PAGE, planning_area=live))
        run(store, scraper(NEW_PAGE), reviewer([stale]), with_area)
        assert [s["field"] for s in store.records[0]["suggestions"]] == fields


def test_same_tags_in_another_order_are_not_a_change():
    change = {"field": "who_is_it_for", "new_value": ["Caregivers", "Seniors"]}
    assert filter_suggestions([change], {"who_is_it_for": ["Seniors", "Caregivers"]}) == []
    assert filter_suggestions([change], {"who_is_it_for": ["Seniors"]}) == [change]


def test_a_slash_or_capitals_are_not_another_link_or_name(monkeypatch):
    result, _ = run_research_changes(monkeypatch, found(name="AID FUND", link=LINK + "/", eligibility="x"), STALE)
    assert result["notes"] == []


#### Several centres


BEDOK, OUTRAM = "1 Bedok Road, Singapore 460001", "254 Outram Road, Singapore 169051"
NEW_ADDRESS = {**STALE, "field": "address", "new_value": "Bedok and Outram"}
TWO = {"address": [BEDOK, OUTRAM], "phone": ["6111 1111", ""], "email": ["", "b@example.org"]}
AREAS = ["BEDOK", "OUTRAM"]


@pytest.mark.parametrize(
    "live",
    [
        {"address": [BEDOK], "phone": "6111 1111", "planning_area": "BEDOK"},
        {
            "address": [BEDOK, "9 Old Road, Singapore 460009"],
            "phone": ["6111 1111", ""],
            "planning_area": ["BEDOK"] * 2,
        },
        {"address": None, "planning_area": ["BEDOK", "TAMPINES"]},
    ],
    ids=["one centre until now", "one centre moved", "older listing with only areas"],
)
def test_centres_are_suggested_together(monkeypatch, live):
    result, _ = run_research_changes(monkeypatch, found(area=AREAS, **TWO), STALE, NEW_ADDRESS, **live)
    assert result["suggestions"][1] == {
        **NEW_ADDRESS,
        "field": "centres",
        "new_value": {**TWO, "planning_area": AREAS},
    }
    assert [s["field"] for s in result["suggestions"]] == ["eligibility", "centres"] and result["concerns"] == []


def test_the_same_centres_are_not_a_change(monkeypatch):
    other_order = {field: values[::-1] for field, values in TWO.items()}
    for live in ({**TWO, "planning_area": AREAS}, {**other_order, "planning_area": AREAS[::-1]}):
        result, _ = run_research_changes(monkeypatch, found(area=AREAS, **TWO), NEW_ADDRESS, **live)
        assert result["suggestions"] == [] and result["concerns"] == []


@pytest.mark.parametrize(
    "outcome", [None, found(address=[], phone=[], email=[], area=[])], ids=["no draft", "no centres"]
)
def test_one_address_never_replaces_several_centres(monkeypatch, outcome):
    """The quick reviewer gives one line of text, and approving it would drop every other centre."""
    result, _ = run_research_changes(monkeypatch, outcome, NEW_ADDRESS, **TWO, planning_area=AREAS)
    assert result["suggestions"] == []
    [concern] = result["concerns"]
    assert "several centres" in concern and STALE["quote"] in concern


def test_live_phone_stays_when_the_agent_found_none_for_that_centre(monkeypatch):
    """Only the address was out of date."""
    new = {"address": [BEDOK, OUTRAM, "9 New Road, Singapore 520009"], "phone": "", "email": ""}
    outcome = found(area=[*AREAS, "TAMPINES"], **new)
    result, _ = run_research_changes(monkeypatch, outcome, NEW_ADDRESS, **TWO, planning_area=AREAS)
    [suggestion] = result["suggestions"]
    assert suggestion["new_value"] == {
        "address": new["address"],
        "phone": ["6111 1111", "", ""],
        "email": ["", "b@example.org", ""],
        "planning_area": [*AREAS, "TAMPINES"],
    }


def test_centres_that_differ_only_in_area_are_not_a_change(monkeypatch):
    """The row can't show an area, so its New and Old would look the same."""
    result, _ = run_research_changes(
        monkeypatch, found(area=AREAS, **TWO), NEW_ADDRESS, **TWO, planning_area=["BEDOK"]
    )
    assert result["suggestions"] == []


def test_agent_that_agrees_with_the_quick_value_is_not_called_silent(monkeypatch):
    stale = {**STALE, "field": "address", "new_value": BEDOK}
    result, _ = run_research_changes(monkeypatch, found(address=BEDOK, area="BEDOK"), stale)
    assert [s["field"] for s in result["suggestions"]] == ["address", "planning_area"] and result["notes"] == []


def test_logo_found_for_a_scheme_without_one_is_offered(monkeypatch):
    logo = "https://example.org/logo.png"
    result, _ = run_research_changes(monkeypatch, found(logo=logo, eligibility="x"), STALE)
    assert result["notes"] == [f"This scheme has no logo. Research found one: {logo}"]
    result, _ = run_research_changes(
        monkeypatch, found(logo=logo, eligibility="x"), STALE, image="https://example.org/a.png"
    )
    assert result["notes"] == []
