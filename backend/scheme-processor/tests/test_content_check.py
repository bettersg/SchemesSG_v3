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


def researcher(values=None, draft=True, concerns=(), notes=(), error=None, still_there=()):
    """The agent's draft: `values`, or the quick check's own. `still_there`: contacts it found on another page."""
    calls = []

    async def research(db, scheme_id, scheme, scraped, stale, contacts_gone):
        calls.append({"scheme_id": scheme_id, "scraped": scraped, "fields": [s["field"] for s in stale]})
        if error:
            raise error
        if not draft:
            return None
        drafted = {s["field"]: s for s in stale}
        for field, value in (values or {}).items():
            drafted[field] = {**drafted.get(field, {"field": field, "quote": None, "page_url": None}), "new_value": value}
        return {
            "suggestions": list(drafted.values()),
            "contacts_gone": [c for c in contacts_gone if c["contact"] not in still_there],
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


def test_changed_link_is_a_new_starting_point():
    """43 of the 82 rows of 1 January 2027: a volunteer had just approved the new link."""
    store = FakeStore(scheme({"https://old.example.org/aid": "Call 6123 4567. Age 60 and above"}, phone="6123 4567"))
    review = reviewer([STALE])
    result = run(store, scraper({LINK: "Age 65 and above"}), review)
    assert (result["outcome"], review.calls, store.records) == ("baseline", [], [])
    assert store.scheme["content_pages"] == baseline({LINK: "Age 65 and above"})


ERROR_PAGES = {
    "firewall": "Sucuri WebSite Firewall - Access Denied. Access from your Country was disabled by the administrator.",
    "missing": "Error - SupportGoWhere. Page not found. The page you were looking for may have been deleted",
    "no results": "No Results Found. The page you requested could not be found.",
    "robot": "Robot Challenge Screen. Our system thinks you might be a robot!",
    "blocked": "403 ERROR The request could not be satisfied. Request blocked.",
    "maintenance": "St. Hilda's website is under maintenance. Kindly visit us again shortly.",
}


@pytest.mark.parametrize("page", ERROR_PAGES.values(), ids=ERROR_PAGES)
def test_error_page_is_a_failed_check_and_never_a_starting_point(page):
    for old in (None, {LINK: "Age 60 and above"}):
        store = FakeStore(scheme(old))
        before = store.scheme.get("content_pages")
        assert run(store, scraper({LINK: page}), reviewer([STALE]))["outcome"] == "scrape_failed"
        assert store.scheme.get("content_pages") == before and store.fail_streak == 1 and store.records == []


@pytest.mark.parametrize("page", ERROR_PAGES.values(), ids=ERROR_PAGES)
def test_scheme_whose_saved_page_was_an_error_page_starts_again(monkeypatch, page):
    with monkeypatch.context() as patch:
        patch.setattr(content_check, "error_page", lambda text: None)  # as it was saved before this check existed
        store = FakeStore(scheme({LINK: page}))
    review = reviewer([STALE])
    assert run(store, scraper({LINK: "Age 65 and above"}), review)["outcome"] == "baseline"
    assert review.calls == [] and store.scheme["content_pages"] == baseline({LINK: "Age 65 and above"})


REAL_PAGE = "Youth counselling for those aged 13 to 25. Sessions are held every week at our centre. " * 4


def check(store, scrape, exa, review=None):
    return asyncio.run(check_scheme("s1", store, scrape, review or reviewer(), researcher(), now=NOW, exa=exa))


@pytest.mark.parametrize("refusal", [*(scraper({LINK: ERROR_PAGES[k]}) for k in ("firewall", "robot", "blocked")), scraper(error="Bot protection detected")])
def test_exa_reads_the_page_when_the_site_refuses_our_browser(refusal):
    store = FakeStore(scheme())
    assert check(store, refusal, lambda url: REAL_PAGE)["outcome"] == "baseline"
    [page] = store.scheme["content_pages"]
    assert (page["url"], page["reader"]) == (LINK, "exa") and store.fail_streak == 0
    # Next month it reads the same page the same way, so nothing changed
    assert check(store, refusal, lambda url: REAL_PAGE)["outcome"] == "unchanged"
    review = reviewer()
    check(store, refusal, lambda url: REAL_PAGE.replace("25", "30"), review)
    assert "30" in review.calls[0]  # and a real change is found


@pytest.mark.parametrize("exa", ["", "Too short", ERROR_PAGES["firewall"] * 2], ids=["nothing", "too short", "refused too"])
def test_it_is_a_failed_check_when_exa_cannot_read_it_either(exa):
    store = FakeStore(scheme({LINK: "Age 60 and above"}))
    before = list(store.scheme["content_pages"])
    assert check(store, scraper({LINK: ERROR_PAGES["firewall"]}), lambda url: exa)["outcome"] == "scrape_failed"
    assert store.fail_streak == 1 and store.scheme["content_pages"] == before


@pytest.mark.parametrize("page", ["missing", "no results", "maintenance"])
def test_exa_never_hides_a_page_that_is_gone(page):
    def never(url):
        raise AssertionError("asked Exa")

    assert check(FakeStore(scheme()), scraper({LINK: ERROR_PAGES[page]}), never)["outcome"] == "scrape_failed"


def test_a_contact_that_only_our_browser_sees_is_not_gone():
    """Exa leaves out footers."""
    store = FakeStore(scheme({LINK: REAL_PAGE + "Call 6123 4567"}, phone="6123 4567"))
    assert check(store, scraper({LINK: ERROR_PAGES["robot"]}), lambda url: REAL_PAGE)["outcome"] == "unchanged"
    assert store.records == [] and store.scheme["content_pages"][0]["reader"] == "exa"


def test_scheme_page_that_mentions_an_error_is_still_read():
    page = "Help with online forms. If you see page not found, call us. " + "Seniors can get help with bills. " * 60
    store = FakeStore(scheme())
    assert run(store, scraper({LINK: page}))["outcome"] == "baseline"


@pytest.mark.parametrize("status, outcome", [(404, "scrape_failed"), (503, "scrape_failed"), (403, "baseline"), (None, "baseline")])
def test_http_status_of_the_page(status, outcome):
    async def scrape(url):
        return {"error": None, "pages": [{"url": url, "text": "Oops, nothing here", "status": status}]}

    assert run(FakeStore(scheme()), scrape)["outcome"] == outcome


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
    store = FakeStore(scheme({LINK: "Call 6123 4567 for help"}, how_to_apply="Enquiries: +65 6123-4567"))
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


@pytest.mark.parametrize("gone", ["Call 6123 4567", "Write to old@example.org"])
def test_contact_that_the_listing_never_showed_is_no_reason_for_a_row(gone):
    """9 of the 84 rows of 1 January 2027 had only this."""
    store, research = FakeStore(scheme({LINK: gone}, phone="6999 8888", email="aid@example.org")), researcher()
    assert run(store, scraper({LINK: "Call us"}), research=research)["outcome"] == "unchanged"
    assert store.records == [] and research.calls == []


def test_footer_contact_change_flags_when_main_text_hash_is_same():
    store = FakeStore(scheme(phone="6123 4567"))
    run(store, scrape=scraper({LINK: "Main\nCall 6123 4567"}, main={LINK: "Main"}))
    review = reviewer()
    result = run(store, scrape=scraper({LINK: "Main\nCall 6999 8888"}, main={LINK: "Main"}), review=review)
    assert result["outcome"] == "flagged" and review.calls == []
    assert store.records[0]["pages"] == []
    assert store.records[0]["contact_check"][0]["contact"] == "61234567"


def test_digits_in_the_address_of_a_source_are_not_a_contact_on_the_listing():
    source = '[1](https://example.org/2026/61234567.pdf "Form")'
    assert not content_check.shows_contact({"llm_description": f"Visits. {source}"}, "61234567")
    assert content_check.shows_contact({"llm_description": f"Call 6123 4567. {source}"}, "61234567")
    assert content_check.shows_contact({"description": "Call 6123.4567"}, "61234567")  # an older listing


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
            "reader": None,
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


def test_every_field_where_the_draft_differs_is_suggested():
    """A row used to be half old and half new: only the fields that the quick check picked got the agent's text."""
    store = FakeStore(scheme(OLD_PAGE, summary="Cash help", agency="Example Org", phone="+65 6123 4567"))
    draft = {"eligibility": "- Aged 65 and above", "summary": "Cash help of $300", "agency": "EXAMPLE ORG", "phone": "6123 4567"}
    run(store, scraper(NEW_PAGE), reviewer([STALE]), researcher(draft))
    assert {s["field"]: s["new_value"] for s in store.records[0]["suggestions"]} == {
        "eligibility": "- Aged 65 and above",
        "summary": "Cash help of $300",
    }


def test_field_that_only_gained_sources_joins_a_row_but_never_makes_one():
    cited = {"how_to_apply": 'Apply online. [1](https://example.org/form.pdf "Form")'}
    store = FakeStore(scheme(OLD_PAGE, how_to_apply="Apply online."))
    assert run(store, scraper(NEW_PAGE), reviewer([STALE]), researcher({**cited, "eligibility": "Age 65"}))["outcome"] == "flagged"
    assert [s["field"] for s in store.records[0]["suggestions"]] == ["eligibility", "how_to_apply"]
    store = FakeStore(scheme(OLD_PAGE, how_to_apply="Apply online."))
    same = {**cited, "eligibility": "Age 60 and above"}
    assert run(store, scraper(NEW_PAGE), reviewer([STALE]), researcher(same))["outcome"] == "unchanged"


def test_other_tags_or_search_words_alone_are_no_reason_for_a_row():
    draft = {"eligibility": "Age 60 and above", "search_booster": "old folks", "who_is_it_for": ["Seniors"]}
    store = FakeStore(scheme(OLD_PAGE))
    assert run(store, scraper(NEW_PAGE), reviewer([STALE]), researcher(draft))["outcome"] == "unchanged"
    store = FakeStore(scheme(OLD_PAGE))
    stale_tags = {**STALE, "field": "who_is_it_for", "new_value": ["Seniors"]}
    assert run(store, scraper(NEW_PAGE), reviewer([stale_tags]), researcher(draft))["outcome"] == "flagged"


def test_without_a_draft_nothing_is_written_so_the_scheme_can_be_tried_again():
    store = FakeStore(scheme(OLD_PAGE))
    before = list(store.scheme["content_pages"])
    result = run(store, scraper(NEW_PAGE), reviewer([STALE]), researcher(draft=False))
    assert result["outcome"] == "not_researched"
    assert (store.records, store.stamped, store.scheme["content_pages"]) == ([], None, before)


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


def test_contact_that_left_the_page_is_researched_too():
    gone, page = {LINK: "Call 6123 4567 for help"}, {LINK: "Call us for help"}
    store, research = FakeStore(scheme(gone, phone="6123 4567")), researcher({"phone": "6999 8888"})
    assert run(store, scraper(page), reviewer(), research)["outcome"] == "flagged"
    assert len(research.calls) == 1 and store.records[0]["suggestions"][0]["new_value"] == "6999 8888"

    store = FakeStore(scheme(gone, phone="6123 4567"))
    still_there = researcher({"phone": "6123 4567"}, still_there=["61234567"])
    assert run(store, scraper(page), reviewer(), still_there)["outcome"] == "unchanged"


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


def run_research_changes(monkeypatch, outcome, *stale, tags=None, gone=(), **live):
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
    gone = [{"contact": contact, "pages": [LINK], "replacements": []} for contact in gone]
    result = asyncio.run(research_changes("db", "s1", scheme(**live), {"content": "page"}, list(stale), gone))
    return result, given


def suggested(result):
    return {s["field"]: s["new_value"] for s in result["suggestions"]}


def test_agent_is_told_what_changed_and_gives_every_field(monkeypatch):
    outcome = found(eligibility="- Aged 65 and above", summary="New words")
    outcome["research"]["field_sources"] = {"eligibility": "https://example.org/faq"}
    result, given = run_research_changes(
        monkeypatch, outcome, STALE, gone=["61234567"], tags={"who_is_it_for": ["Seniors"]}
    )
    assert (given["name"], given["link"], given["target_scheme_id"]) == ("Aid Fund", LINK, "s1")
    for part in ("eligibility", STALE["quote"], "61234567"):
        assert part in given["request_note"]
    assert suggested(result) == {
        "eligibility": "- Aged 65 and above",
        "summary": "New words",
        "who_is_it_for": ["Seniors"],
        "scheme": "Aid Fund",
        "link": LINK,
    }
    by_field = {s["field"]: s for s in result["suggestions"]}
    assert by_field["eligibility"] == {**STALE, "new_value": "- Aged 65 and above"}  # the quote that shows the change
    assert by_field["summary"]["quote"] is None


def test_tags_change_only_when_they_are_out_of_date_or_missing(monkeypatch):
    """In the trial, "Financial assistance for daily living expenses" became "Financial assistance (general)"."""
    live = {"who_is_it_for": ["Seniors"], "what_it_gives": ["Food support"], "scheme_type": ["Food Support"]}
    tags = {"who_is_it_for": ["Adults"], "what_it_gives": ["Casework"], "scheme_type": ["Healthcare"]}
    result, given = run_research_changes(monkeypatch, found(summary="x"), STALE, tags=tags, **live)
    assert not tags.keys() & suggested(result).keys() and "tagged" not in given
    stale_tags = {**STALE, "field": "who_is_it_for", "new_value": ["Adults"]}
    result, _ = run_research_changes(monkeypatch, found(summary="x"), stale_tags, tags=tags, **{**live, "scheme_type": None})
    assert {f: v for f, v in suggested(result).items() if f in tags} == {"who_is_it_for": ["Adults"], "scheme_type": ["Healthcare"]}


def test_source_is_the_agents_when_the_quick_check_did_not_pick_the_field(monkeypatch):
    outcome = found(how_to_apply="Call them.")
    outcome["research"]["field_sources"] = {"how_to_apply": "https://example.org/faq"}
    result, _ = run_research_changes(monkeypatch, outcome, STALE)
    assert next(s for s in result["suggestions"] if s["field"] == "how_to_apply")["page_url"] == "https://example.org/faq"


@pytest.mark.parametrize("outcome", [None, RuntimeError("bad draft")], ids=["no draft", "error"])
def test_no_draft_gives_no_values(monkeypatch, outcome):
    assert run_research_changes(monkeypatch, outcome, STALE)[0] is None


@pytest.mark.parametrize("value", [None, "", "Contact Example Org to check if you can apply."])
def test_live_text_stays_when_the_agent_found_nothing(monkeypatch, value):
    """When its proof fails, the agent's text only says who to ask."""
    result, _ = run_research_changes(monkeypatch, found(eligibility=value, phone=None), STALE, phone="6123 4567")
    assert not {"eligibility", "phone"} & suggested(result).keys()
    assert result["notes"] == ["Research gave nothing better for these, so the live text stays: eligibility, phone"]


def test_a_change_that_research_could_not_confirm_still_reaches_a_volunteer(monkeypatch):
    """Otherwise the new page would be the next starting point, and the change would never be found again."""
    outcome = found(eligibility=None, to_check=[content_check.CLOSING_REMOVED, "the fee is not confirmed"])
    result, _ = run_research_changes(monkeypatch, outcome, STALE, {**STALE, "field": "search_booster"})
    assert result["concerns"] == [
        content_check.CLOSING_REMOVED,
        f'The page has something new on eligibility, but research could not confirm it: "{STALE["quote"]}"',
    ]
    assert result["notes"] == [
        "the fee is not confirmed",
        "Research gave nothing better for these, so the live text stays: eligibility",
    ]


def test_a_field_that_lost_most_of_its_rules_never_replaces_the_live_one(monkeypatch):
    """KDF's listing has four rules. In a trial, the proof of all but one failed, and the one that was left would have replaced them."""
    outcome = found(eligibility="- One rule that is left", how_to_apply="Call them.")
    outcome["research"]["mostly_removed"] = ["eligibility"]
    for live, kept in (("- Four good rules", True), (None, False)):
        result, _ = run_research_changes(monkeypatch, outcome, STALE, eligibility=live)
        assert ("eligibility" not in suggested(result)) is kept and "how_to_apply" in suggested(result)


def test_contact_that_the_agent_found_elsewhere_is_not_gone(monkeypatch):
    for phone, left in (("6123 4567", []), ("6999 8888", ["61234567"]), (None, ["61234567"])):
        result, _ = run_research_changes(monkeypatch, found(phone=phone), gone=["61234567"], phone="6123 4567")
        assert [c["contact"] for c in result["contacts_gone"]] == left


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
    assert result["notes"] == ["how to apply could not be confirmed", "Fees differ by centre."]
    assert (suggested(result)["scheme"], suggested(result)["link"]) == ("Aid Fund Plus", "https://example.org/plus")


def test_agents_notes_are_readable(monkeypatch):
    outcome = found(notes="See the [grant form](https://forms.example.org/a?id=1).", eligibility="x")
    assert run_research_changes(monkeypatch, outcome, STALE)[0]["notes"] == ["See the grant form."]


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


@pytest.mark.parametrize("confirmed, words", [(True, "is paused"), (False, "may be paused")])
def test_volunteer_is_told_of_a_pause(monkeypatch, confirmed, words):
    outcome = found(eligibility="x")
    outcome["research"]["paused"] = {"notice": "No intake until further notice", "url": LINK, "confirmed": confirmed}
    [concern] = run_research_changes(monkeypatch, outcome, STALE)[0]["concerns"]
    assert words in concern and "No intake until further notice" in concern and LINK in concern


def test_address_brings_its_planning_area(monkeypatch):
    outcome = found(address="254 Outram Road, Singapore 169051", area="OUTRAM")
    values = suggested(run_research_changes(monkeypatch, outcome, STALE)[0])
    assert (values["address"], values["planning_area"]) == ("254 Outram Road, Singapore 169051", "OUTRAM")
    values = suggested(run_research_changes(monkeypatch, found(address="", area="No Location"), STALE)[0])
    assert not {"address", "planning_area"} & values.keys()


def test_same_tags_in_another_order_are_not_a_change():
    change = {"field": "who_is_it_for", "new_value": ["Caregivers", "Seniors"]}
    assert filter_suggestions([change], {"who_is_it_for": ["Seniors", "Caregivers"]}) == []
    assert filter_suggestions([change], {"who_is_it_for": ["Seniors"]}) == [change]


@pytest.mark.parametrize(
    "field, live, draft, same",
    [
        ("link", LINK, "https://www.example.org/aid/", True),
        ("link", LINK, LINK + "?page_id=2", False),
        ("scheme", "Aid Fund", "AID FUND", True),
        ("phone", "+65 6123 4567, 6999 8888", "6999 8888; 61234567", True),
        ("phone", "6123 4567", "6999 8888", False),
        ("phone", None, "6999 8888", False),
        ("llm_description", "Cash for seniors.", "Cash for seniors", True),
        ("address", "238B Thomson Road, #08-00, Singapore 307685", "NOVENA SQUARE, 238B THOMSON ROAD, SINGAPORE 307685", True),
        ("address", "238B Thomson Road, #08-00, Singapore 307685", "238B Thomson Road, #09-01, Singapore 307685", False),
        ("address", "238B Thomson Road, Singapore 307685", "1 Bedok Road, Singapore 460001", False),
        ("address", None, "1 Bedok Road, Singapore 460001", False),
        ("image", None, "https://example.org/logo.png", False),
        ("how_to_apply", "Use the [form](https://a.sg/2025).", "Use the [form](https://a.sg/2026).", False),
        ("how_to_apply", "Use the [form](https://a.sg/f).", 'Use the [form](https://www.a.sg/f/). [1](https://b.sg "B")', True),
    ],
)
def test_when_a_listing_already_says_it(field, live, draft, same):
    changes = content_check.changes_to_review({field: live}, [{"field": field, "new_value": draft}], [])
    assert (changes == []) is same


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
    result, _ = run_research_changes(monkeypatch, found(area=AREAS, **TWO), NEW_ADDRESS, **live)
    assert suggested(result)["centres"] == {**TWO, "planning_area": AREAS} and result["concerns"] == []
    assert not {"address", "phone", "email", "planning_area"} & suggested(result).keys()


def test_the_same_centres_are_not_a_change(monkeypatch):
    other_order = {field: values[::-1] for field, values in TWO.items()}
    for live in ({**TWO, "planning_area": AREAS}, {**other_order, "planning_area": AREAS[::-1]}):
        result, _ = run_research_changes(monkeypatch, found(area=AREAS, **TWO), NEW_ADDRESS, **live)
        assert suggested(result).keys() == {"scheme", "link"} and result["concerns"] == []


def test_one_address_never_replaces_several_centres(monkeypatch):
    """The quick check gives one line of text, and approving it would drop every other centre."""
    for outcome in (found(address=[], phone=[], email=[], area=[]), found(address=BEDOK, area="BEDOK")):
        result, _ = run_research_changes(monkeypatch, outcome, NEW_ADDRESS, **TWO, planning_area=AREAS)
        assert suggested(result).keys() == {"scheme", "link"}
        [concern] = result["concerns"]
        assert "several centres" in concern and STALE["quote"] in concern


def test_live_phone_stays_when_the_agent_found_none_for_that_centre(monkeypatch):
    new = {"address": [BEDOK, OUTRAM, "9 New Road, Singapore 520009"], "phone": "", "email": ""}
    outcome = found(area=[*AREAS, "TAMPINES"], **new)
    result, _ = run_research_changes(monkeypatch, outcome, NEW_ADDRESS, **TWO, planning_area=AREAS)
    assert suggested(result)["centres"] == {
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
    assert "centres" not in suggested(result)


def test_logo_is_suggested_only_for_a_scheme_without_one(monkeypatch):
    for live, logo, offered in (
        (None, "https://example.org/logo.png", True),
        (None, "http://example.org/logo.png", False),  # an approval takes only https
        ("https://example.org/a.png", "https://example.org/logo.png", False),
    ):
        result, _ = run_research_changes(monkeypatch, found(logo=logo), STALE, image=live)
        assert ("image" in suggested(result)) is offered
