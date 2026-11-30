"""Unit tests for the monthly content-change check (app/content_check.py).

Firestore, the scraper and the AI reviewer are replaced by in-memory fakes.
"""

import asyncio
import hashlib
from datetime import datetime, timezone

import pytest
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
    scraped_pages,
    truncate_record_diff,
    truncate_snapshot_pages,
)


NOW = datetime(2026, 11, 1, tzinfo=timezone.utc)
LINK = "https://example.org/aid"


class FakeStore:
    """Same methods as ContentStore, backed by dicts."""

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
            raise ReviewError(error)
        return changes or []

    review.calls = calls
    return review


def run(store, scrape=None, review=None):
    return asyncio.run(check_scheme("s1", store, scrape or scraper({LINK: "x"}), review or reviewer(), now=NOW))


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

