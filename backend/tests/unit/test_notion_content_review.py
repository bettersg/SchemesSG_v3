"""Unit tests for the Notion content review queue: monthly push and hourly sweep (#407)."""

from copy import deepcopy
from datetime import datetime, timedelta, timezone

import pytest
from batch_jobs import entry_review
from batch_jobs import notion_content_review as review
from batch_jobs.notion_client import NotionClient, decode_row, rich_text

from tests.fakes import FakeFirestore


CFG = {"token": "secret", "data_source": "ds-review"}
NOW = datetime(2026, 11, 1, 10, 0, tzinfo=timezone.utc)
LINK = "https://example.org/carefund"
C = review.FIELD_TO_COLUMN  # Firestore field -> Notion column name (with emoji)
NEW_PAGES = [{"url": LINK, "hash": "new-hash", "contacts": ["67654321"]}]
NEW_SNAPSHOT = {
    "pages": {
        "hash-1": {"url": LINK, "text": "open to Citizens and PRs aged 60 and above"},
    },
    "updated_at": NOW,
}
_SENTINEL = object()


def as_notion_returns(piece):
    """Seen on the real API: an address without a path gets a slash."""
    url = (piece["text"].get("link") or {}).get("url")
    url = url + "/" if url and url.count("/") == 2 else url
    return {"plain_text": piece["text"]["content"], "href": url, "annotations": piece.get("annotations", {})}


def block_cells(block):
    """A block's rich texts: one for a box, one per cell for a table, and those of what is folded in it."""
    if block["type"] == "toggle":
        return [block["toggle"]["rich_text"], *(cell for each in block["toggle"]["children"] for cell in block_cells(each))]
    if block["type"] == "table":
        return [cell for line in block["table"]["children"] for cell in line["table_row"]["cells"]]
    return [block[block["type"]]["rich_text"]]


class FakeNotion(NotionClient):
    """In-memory Notion behind the real client's request seam (page size 2 to exercise pagination)."""

    def __init__(self):
        self.pages = {}
        self.children = {}
        self.schema = {}
        self.trashed = []
        self.calls = []
        self.users = [{"id": "u1", "type": "person", "person": {"email": "Ann@example.org"}}]

    def _call(self, method, path, body=None):
        self.calls.append((method, path))
        parts = path.split("?")[0].split("/")
        if parts[1] == "users":
            return {"results": self.users, "has_more": False}
        if path.endswith("/query"):
            rows = [p for p in self.pages.values() if p["parent"] == parts[2] and p["id"] not in self.trashed]
            if body.get("filter"):
                wanted = {f["select"]["equals"] for f in body["filter"]["or"]}
                rows = [p for p in rows if decode_row(p).get("Status") in wanted]
            start = int(body.get("start_cursor") or 0)
            more = start + 2 < len(rows)
            return {
                "results": deepcopy(rows[start : start + 2]),
                "has_more": more,
                "next_cursor": str(start + 2) if more else None,
            }
        if method == "PATCH" and parts[1] == "data_sources":
            self.schema.update(deepcopy(body["properties"]))
            return {}
        if method == "POST" and path == "/pages":
            page_id = f"page-{len(self.pages) + 1}"
            self.pages[page_id] = {"id": page_id, "parent": body["parent"]["data_source_id"], "properties": {}}
            self.children[page_id] = deepcopy(body.get("children") or [])
            self._apply(page_id, body["properties"])
            return deepcopy(self.pages[page_id])
        if method == "PATCH" and parts[1] == "pages":
            if body.get("in_trash"):
                self.trashed.append(parts[2])
            else:
                self._apply(parts[2], body["properties"])
            return deepcopy(self.pages[parts[2]])
        if parts[1] == "blocks":
            page_id = parts[2]
            if method == "GET":
                blocks = [{"id": f"{page_id}-b{i}"} for i, _ in enumerate(self.children.get(page_id, []))]
                return {"results": blocks, "has_more": False}
            if method == "DELETE":
                owner = page_id.rsplit("-b", 1)[0]
                self.children[owner] = self.children[owner][1:]
                return {}
            if method == "PATCH":
                at = 0 if body.get("position") == {"type": "start"} else len(self.children[page_id])
                self.children[page_id][at:at] = deepcopy(body["children"])
                return {}
        raise AssertionError(f"Unexpected Notion call {method} {path}")

    def _apply(self, page_id, properties):
        """Store a write the way Notion returns it on read."""
        for name, payload in properties.items():
            kind = next(iter(payload))
            value = payload[kind]
            if kind in ("title", "rich_text"):
                value = [as_notion_returns(piece) for piece in value]
            self.pages[page_id]["properties"][name] = {"type": kind, kind: value}

    def row(self, page_id):
        return decode_row(self.pages[page_id], review.LINKED_COLUMNS)

    def set_values(self, page_id, **values):
        """A volunteer editing the row in Notion."""
        types = {**review.COLUMN_TYPES, "Reviewer": "people"}
        for name, value in values.items():
            if types[name] == "people":
                self.pages[page_id]["properties"][name] = {"type": "people", "people": [{"id": "u1", "name": value}]}
            else:
                from batch_jobs.notion_client import encode_properties

                self._apply(page_id, encode_properties({name: value}, types, review.LINKED_COLUMNS))

    def body_text(self, page_id):
        return "".join(
            piece.get("text", {}).get("content", "")
            for block in self.children[page_id]
            for cell in block_cells(block)
            for piece in cell
        )

    def compared(self, page_id):
        """The table in the row's body: {column: (live, suggested)}, and the first cell's full text under it."""
        table = next(block for block in self.children[page_id] if block["type"] == "toggle")["toggle"]["children"][0]
        rows = [["".join(p["text"]["content"] for p in cell) for cell in line["table_row"]["cells"]] for line in table["table"]["children"][1:]]
        return {name.split("\n")[0]: (old, new, name) for name, old, new in rows}


def scheme(**overrides):
    data = {
        "scheme": "Care Fund",
        "link": LINK,
        "llm_description": "Monthly cash help for seniors.",
        "description": "Old legacy description.",
        "summary": "Up to $300 a month.",
        "eligibility": "Citizens aged 65 and above.",
        "how_to_apply": "Apply online.",
        "who_is_it_for": ["Seniors", "Legacy tag"],
        "what_it_gives": ["Financial assistance (general)"],
        "scheme_type": ["Financial Assistance"],
        "agency": "Care FSC",
        "address": "1 Sample Street",
        "phone": "6123 4567",
        "email": "help@example.org",
        "service_area": "Toa Payoh",
        "search_booster": "elderly cash aid",
        "planning_area": "Toa Payoh",
        "content_pages": [{"url": LINK, "hash": "old-hash", "contacts": ["61234567"]}],
    }
    data.update(overrides)
    return data


def flag(
    db,
    check_id="check-1",
    scheme_id="s1",
    suggestions=None,
    contact_check=None,
    new_snapshot=_SENTINEL,
    **extra,
):
    snapshot = deepcopy(NEW_SNAPSHOT) if new_snapshot is _SENTINEL else new_snapshot
    data = {
        "scheme_id": scheme_id,
        "status": "pending",
        "suggestions": suggestions
        if suggestions is not None
        else [
            {
                "field": "eligibility",
                "new_value": "Citizens and PRs aged 60 and above.",
                "quote": "open to Citizens and PRs aged 60 and above",
                "page_url": LINK,
            }
        ],
        "contact_check": contact_check or [],
        "new_pages": NEW_PAGES,
        **extra,
    }
    if snapshot is not None:
        data["new_snapshot"] = snapshot
    db.seed("contentChecks", check_id, data)


def setup(**scheme_overrides):
    db = FakeFirestore()
    db.seed("schemes", "s1", scheme(**scheme_overrides))
    return db, FakeNotion()


def push(db, notion, check_ids=("check-1",), now=NOW):
    return review.push_flagged(list(check_ids), db=db, notion=notion, cfg=CFG, now=now)


def sweep(db, notion, now=NOW + timedelta(days=3)):
    return review.sweep_decided(db=db, notion=notion, cfg=CFG, now=now)


#### Monthly push


def test_push_creates_row_with_new_value_prefilled_and_new_and_old_in_box():
    db, notion = setup()
    flag(db)
    assert push(db, notion) == {"created": 1, "updated": 0, "skipped_decided": 0, "failed": 0}

    row = notion.row("page-1")
    assert row[C["eligibility"]] == "Citizens and PRs aged 60 and above."  # AI's new value
    assert row[C["summary"]] == "Up to $300 a month."  # unchanged field = stored value
    assert row[C["llm_description"]] == "Monthly cash help for seniors."  # llm_description, not legacy
    assert row[C["who_is_it_for"]] == ["Seniors"]  # tag no longer on the allowed list is not shown
    assert row["Changed by AI"] == ["Eligibility"]
    assert (row["Status"], row["Scheme ID"], row["Check ID"]) == (review.STATUS_WAITING, "s1", "check-1")
    assert notion.body_text("page-1").startswith("Check the fields above against the scheme's website.")
    assert "Nothing is saved until you do. Rejected leaves schemes.sg as it is." in notion.body_text("page-1")
    old, new, name = notion.compared("page-1").pop("🎯 Eligibility")
    assert (old, new) == ("Citizens aged 65 and above.", "Citizens and PRs aged 60 and above.")
    assert name.endswith('Open the source page\n"open to Citizens and PRs aged 60 and above"')
    record = db.get_document("contentChecks", "check-1")
    assert (record["notion_page_id"], record["pushed_at"]) == ("page-1", NOW)


def test_push_shows_what_the_agent_could_not_confirm():
    db, notion = setup()
    flag(db, review_notes=["This scheme seems to have ended", "how to apply could not be confirmed"])
    push(db, notion)
    body = notion.body_text("page-1")
    assert "- This scheme seems to have ended\n- how to apply could not be confirmed" in body
    assert body.index("This scheme seems to have ended") < body.index("On schemes.sg now")


def test_push_has_no_notes_box_without_notes():
    db, notion = setup()
    flag(db)  # also a record saved before review_notes existed
    push(db, notion)
    assert len(notion.children["page-1"]) == 2  # how-to note and the table


def test_push_shows_old_vocabulary_tags_translated():
    db, notion = setup(scheme_type=["Financial Assistance", "Legal Aid"])
    flag(db)
    push(db, notion)

    row = notion.row("page-1")
    assert row[C["scheme_type"]] == ["Financial Assistance"]
    assert row[C["what_it_gives"]] == ["Financial assistance (general)", "Legal aid and services"]  # moved field


def test_push_shows_when_the_listing_was_last_updated_in_either_stored_form():
    db, notion = setup(last_scraped_update=datetime(2025, 3, 4, 2, 0, tzinfo=timezone.utc))
    db.seed("schemes", "s2", scheme(last_scraped_update={"_seconds": 1700000000, "_nanoseconds": 0}))  # old import
    flag(db)
    flag(db, "check-2", scheme_id="s2")
    push(db, notion, ["check-1", "check-2"])

    assert notion.row("page-1")["Last updated"] == "2025-03-04"  # listing date, not the push date
    assert notion.row("page-2")["Last updated"] == "2023-11-14"


def test_push_sets_tag_dropdowns_to_the_allowed_lists_without_commas():
    db, notion = setup()
    flag(db)
    push(db, notion)

    for field, allowed in review.TAG_OPTIONS.items():
        options = [o["name"] for o in notion.schema[C[field]]["multi_select"]["options"]]
        assert options == [review.notion_option(tag) for tag in allowed]
        assert not any("," in option for option in options)  # Notion rejects commas in option names


def test_comma_tag_shows_with_slashes_in_notion_and_saves_with_commas():
    tag = "Benefits and perks for PWDs (transport, discounts, facilities)"
    db, notion = setup(what_it_gives=[tag])
    flag(db)
    push(db, notion)
    assert notion.row("page-1")[C["what_it_gives"]] == [
        "Benefits and perks for PWDs (transport / discounts / facilities)"
    ]

    notion.set_values("page-1", Status="Approved")
    sweep(db, notion)
    assert db.get_document("schemes", "s1")["what_it_gives"] == [tag]


def test_push_refreshes_pending_row_and_deletes_replaced_check():
    db, notion = setup()
    flag(db)
    push(db, notion)
    flag(db, "check-2", suggestions=[{"field": "summary", "new_value": "Up to $400 a month.", "page_url": LINK}])

    assert push(db, notion, ["check-2"])["updated"] == 1
    assert list(notion.pages) == ["page-1"]  # same row, no duplicate
    row = notion.row("page-1")
    assert (row[C["summary"]], row[C["eligibility"]], row["Check ID"]) == (
        "Up to $400 a month.",
        "Citizens aged 65 and above.",
        "check-2",
    )
    assert row["Changed by AI"] == ["Summary"]
    assert list(notion.compared("page-1")) == ["💡 Summary"]
    assert "🎯 Eligibility: changed by AI" not in notion.body_text("page-1")  # old box replaced
    assert db.get_document("contentChecks", "check-1") is None  # replaced check deleted
    assert db.get_document("contentChecks", "check-2")["notion_page_id"] == "page-1"


@pytest.mark.parametrize("status", ["Approved", "Rejected"])
def test_push_leaves_decided_row_for_the_sweep(status):
    db, notion = setup()
    flag(db)
    push(db, notion)
    notion.set_values("page-1", Status=status, **{C["eligibility"]: "Volunteer text"})
    flag(db, "check-2")

    assert push(db, notion, ["check-2"])["skipped_decided"] == 1
    assert notion.row("page-1")["Status"] == status
    assert notion.row("page-1")[C["eligibility"]] == "Volunteer text"
    assert "notion_page_id" not in db.get_document("contentChecks", "check-2")


def test_push_and_sweep_do_nothing_without_notion_settings(monkeypatch):
    monkeypatch.delenv("NOTION_API_TOKEN", raising=False)
    monkeypatch.delenv("NOTION_CONTENT_CHECK_DATA_SOURCE_ID", raising=False)
    assert review.push_flagged(["check-1"]) == {"skipped": "notion not configured"}
    assert review.sweep_decided() == {"skipped": "notion not configured"}


def test_push_failure_for_one_check_does_not_stop_the_others():
    db, notion = setup()
    flag(db)
    assert push(db, notion, ["missing", "check-1"])["failed"] == 1
    assert notion.row("page-1")["Scheme ID"] == "s1"


def test_push_pending_finds_a_record_saved_by_the_monthly_job():
    db, notion = setup()
    # Every field check_scheme saves; its status is lowercase while Notion's is review.STATUS_WAITING.
    flag(
        db,
        scheme="Care Fund",
        link=LINK,
        created_at=NOW,
        pages=[{"url": LINK, "change": "changed"}],
        diff="- old\n+ new",
        text_diff="- old\n+ new",
        review_input_truncated=False,
        model="test-model",
        prompt_version="test-prompt",
    )

    result = review.push_pending(db=db, notion=notion, cfg=CFG, now=NOW)

    assert result["created"] == 1
    assert notion.row("page-1")["Status"] == review.STATUS_WAITING
    assert db.get_document("contentChecks", "check-1")["notion_page_id"] == "page-1"


def test_push_pending_skips_records_already_in_notion():
    db, notion = setup()
    flag(db, notion_page_id="page-9")
    assert review.push_pending(db=db, notion=notion, cfg=CFG, now=NOW)["created"] == 0
    assert notion.pages == {}


def test_contact_gone_from_site_replaces_phone():
    db, notion = setup()
    gone = [{"contact": "61234567", "pages": [LINK + "/contact"], "replacements": ["6765 4321"]}]
    flag(db, suggestions=[], contact_check=gone)
    push(db, notion)
    row = notion.row("page-1")
    assert (row[C["phone"]], row["Changed by AI"]) == ("6765 4321", ["Phone"])
    body = notion.body_text("page-1")
    assert "6123 4567" in body  # previous value in the box
    assert "💬 Quote" not in body  # the contact check gives no quote


def test_contact_gone_keeps_the_whole_1800_replacement():
    changes = review.contact_changes(
        {"phone": "+65 6123 4567"},
        [{"contact": "61234567", "pages": [LINK], "replacements": ["1800 123 4567"]}],
    )
    assert changes["phone"]["new_value"] == "1800 123 4567"


def test_gone_1800_number_matches_the_stored_phone():
    changes = review.contact_changes(
        {"phone": "1800 123 4567, 6222 3333"},
        [{"contact": "18001234567", "pages": [LINK], "replacements": ["6765 4321"]}],
    )
    assert changes["phone"]["new_value"] == "6222 3333, 6765 4321"


def test_replacement_already_on_the_scheme_is_not_added_twice():
    changes = review.contact_changes(
        {"phone": "6123 4567, 6765-4321"},
        [{"contact": "61234567", "pages": [LINK], "replacements": ["+65 6765 4321", "6765 4321"]}],
    )
    assert changes["phone"]["new_value"] == "6765-4321"


def test_contact_gone_that_is_not_in_the_fields_gets_a_note():
    db, notion = setup()
    flag(db, suggestions=[], contact_check=[{"contact": "old@example.org", "pages": [LINK], "replacements": []}])
    push(db, notion)
    assert notion.row("page-1")["Changed by AI"] == []
    assert "No longer on the website: old@example.org" in notion.body_text("page-1")


def test_long_description_survives_the_round_trip():
    long_text = "Monthly cash help. " * 300  # > 2000 chars, Notion's limit per text piece
    db, notion = setup()
    flag(db, suggestions=[{"field": "llm_description", "new_value": long_text, "page_url": LINK}])
    push(db, notion)
    notion.set_values("page-1", Status="Approved")
    sweep(db, notion)
    saved = db.get_document("schemes", "s1")
    assert saved["llm_description"] == long_text.strip() and saved["description"] == long_text.strip()


def test_long_text_with_emoji_fits_notions_limit():
    """Notion counts an emoji as two characters. Two schemes never reached the board because of that (January 2027)."""
    text = "🎉" * 2500
    sent = [piece["text"]["content"] for piece in rich_text(text)]
    assert "".join(sent) == text and max(len(each.encode("utf-16-le")) // 2 for each in sent) <= 2000


#### Hourly sweep


@pytest.fixture
def warnings():
    """Warning messages loguru logs during the test."""
    messages = []
    sink = review.logger.add(lambda m: messages.append(m.record["message"]), level="WARNING")
    yield messages
    review.logger.remove(sink)


def test_push_saves_the_scheme_as_stored_before_tags_are_translated():
    db, notion = setup(scheme_type=["Financial Assistance", "Legal Aid"], planning_area=["BEDOK", "TAMPINES"])
    flag(db)
    push(db, notion)

    pushed = db.get_document("contentChecks", "check-1")["pushed_values"]
    assert set(pushed) == set(review.FIELD_COLUMNS.values())
    assert pushed["scheme_type"] == ["Financial Assistance", "Legal Aid"]  # raw, not translated
    assert pushed["eligibility"] == "Citizens aged 65 and above."  # Firestore's value, not the AI's
    assert pushed["planning_area"] == ["BEDOK", "TAMPINES"]


def test_approved_row_writes_ai_and_volunteer_changes_and_new_hashes_then_trashes_row():
    db, notion = setup()
    flag(db)
    push(db, notion)
    notion.set_values(
        "page-1",
        Status="Approved",
        Reviewer="Alex Tan",
        **{
            C["summary"]: "Up to $350 a month.",  # a fix the AI did not suggest
            C["llm_description"]: "New description.",
            C["who_is_it_for"]: ["Seniors", "Legacy tag", "Made-up tag", "Caregivers"],
            C["service_area"]: "Islandwide",
        },
    )

    assert sweep(db, notion) == {"approved": 1, "rejected": 0, "skipped": 0, "already_applied": 0, "failed": 0}
    saved = db.get_document("schemes", "s1")
    assert saved["eligibility"] == "Citizens and PRs aged 60 and above."
    assert saved["summary"] == "Up to $350 a month."
    assert saved["llm_description"] == saved["description"] == "New description."
    assert saved["who_is_it_for"] == ["Seniors", "Caregivers"]  # tags not on the allowed list dropped
    assert saved["service_area"] == "Islandwide"
    assert saved["content_pages"] == NEW_PAGES
    assert saved["last_scraped_update"] == NOW + timedelta(days=3)  # website "Last updated" = approval time
    content = db.get_document("schemeContent", "s1")
    assert content["pages"] == NEW_SNAPSHOT["pages"]
    assert content["updated_at"] == NOW + timedelta(days=3)
    record = db.get_document("contentChecks", "check-1")
    assert (record["status"], record["decided_by"]) == ("approved", "ann@example.org")  # the leaderboard counts by email
    assert "expires_at" not in record and "new_snapshot" not in record  # kept for the leaderboard, without the page text
    assert notion.trashed == ["page-1"]


def test_approve_counts_source_numbers_across_both_fields():
    form, sheet = "https://example.org/form.pdf", "https://example.org/sheet.pdf"
    db, notion = setup(how_to_apply=f'Send the form [1]({form} "Form")')
    flag(db, suggestions=[{"field": "eligibility", "new_value": f'Aged 60 and above [1]({sheet} "Sheet")'}])
    push(db, notion)
    notion.set_values("page-1", Status="Approved")
    sweep(db, notion)

    saved = db.get_document("schemes", "s1")
    assert saved["eligibility"] == f'Aged 60 and above [1]({sheet} "Sheet")'
    assert saved["how_to_apply"] == f'Send the form [2]({form} "Form")'


def test_source_numbers_start_in_the_description():
    page, form = "https://example.org/visits", "https://example.org/form.pdf"
    db, notion = setup(how_to_apply=f'Send the form [1]({form} "Form")')
    text = f'Visits are on Saturdays. [1]({page} "Visits") Everyone is welcome.'
    flag(db, suggestions=[{"field": "llm_description", "new_value": text}])
    push(db, notion)
    notion.set_values("page-1", Status="Approved")
    sweep(db, notion)

    saved = db.get_document("schemes", "s1")
    assert saved["llm_description"] == saved["description"] == text
    assert saved["how_to_apply"] == f'Send the form [2]({form} "Form")'


def test_approve_leaves_source_numbers_alone_when_neither_field_changed():
    db, notion = setup(how_to_apply='Send the form [2](https://example.org/form.pdf "Form")')
    flag(db, suggestions=[{"field": "summary", "new_value": "Up to $350 a month."}])
    push(db, notion)
    notion.set_values("page-1", Status="Approved")
    sweep(db, notion)
    assert db.get_document("schemes", "s1")["how_to_apply"].startswith("Send the form [2]")


def test_approve_keeps_firestore_changes_made_after_the_push(warnings):
    db, notion = setup(who_is_it_for=["Seniors"])  # only allowed tags, so the row shows them unchanged
    flag(db)
    push(db, notion)
    db.seed("schemes", "s1", scheme(agency="New FSC", who_is_it_for=["Caregivers"]))  # e.g. console edit, re-tag
    notion.set_values("page-1", Status="Approved")

    sweep(db, notion)
    saved = db.get_document("schemes", "s1")
    assert saved["agency"] == "New FSC"  # untouched in Notion: newer Firestore value kept
    assert saved["who_is_it_for"] == ["Caregivers"]
    assert saved["eligibility"] == "Citizens and PRs aged 60 and above."  # AI's change still saved
    assert warnings == []


def test_field_that_someone_else_changed_goes_back_to_the_volunteer_once():
    db, notion = setup()
    flag(db)
    push(db, notion)
    db.seed("schemes", "s1", scheme(summary="Console summary."))
    notion.set_values("page-1", Status="Approved", **{C["summary"]: "Volunteer summary."})

    assert sweep(db, notion)["failed"] == 1
    assert db.get_document("schemes", "s1")["summary"] == "Console summary."
    assert notion.row("page-1")["Status"] == review.STATUS_WAITING and "Summary: Console summary." in notion.body_text("page-1")

    notion.set_values("page-1", Status="Approved")
    assert sweep(db, notion)["approved"] == 1
    saved = db.get_document("schemes", "s1")
    assert (saved["summary"], saved["eligibility"]) == ("Volunteer summary.", "Citizens and PRs aged 60 and above.")


def test_approve_copying_the_old_value_back_keeps_it():
    db, notion = setup()
    flag(db)
    push(db, notion)
    notion.set_values("page-1", Status="Approved", **{C["eligibility"]: "Citizens aged 65 and above."})

    sweep(db, notion)
    assert db.get_document("schemes", "s1")["eligibility"] == "Citizens aged 65 and above."


def test_missing_column_is_skipped_not_blanked(warnings):
    db, notion = setup()
    flag(db, suggestions=[{"field": "llm_description", "new_value": "AI description.", "page_url": LINK}])
    push(db, notion)
    del notion.pages["page-1"]["properties"][C["llm_description"]]  # column renamed in Notion
    notion.set_values("page-1", Status="Approved", **{C["summary"]: "Up to $350 a month."})

    sweep(db, notion)
    saved = db.get_document("schemes", "s1")
    assert saved["llm_description"] == "Monthly cash help for seniors."
    assert saved["description"] == "Old legacy description."
    assert saved["summary"] == "Up to $350 a month."  # rest of the row still saved
    assert any(C["llm_description"] in m and "missing" in m for m in warnings)


def test_untouched_list_planning_area_stays_a_list():
    db, notion = setup(planning_area=["BEDOK", "TAMPINES"])
    flag(db)
    push(db, notion)
    lines = "1 Sample Street | 6123 4567 | help@example.org | BEDOK\nTAMPINES | 6123 4567 | help@example.org"
    assert notion.row("page-1")[C["centres"]] == lines  # one phone and email for both
    notion.set_values("page-1", Status="Approved")
    sweep(db, notion)

    assert db.get_document("schemes", "s1")["planning_area"] == ["BEDOK", "TAMPINES"]


def test_edited_list_planning_area_is_saved_as_a_list():
    db, notion = setup(planning_area=["BEDOK"])
    flag(db)
    push(db, notion)
    notion.set_values("page-1", Status="Approved", **{C["planning_area"]: "PASIR RIS"})
    sweep(db, notion)

    assert db.get_document("schemes", "s1")["planning_area"] == ["PASIR RIS"]


def test_planning_area_is_picked_from_the_fixed_list():
    db, notion = setup()
    flag(db)
    push(db, notion)
    options = [option["name"] for option in notion.schema[C["planning_area"]]["select"]["options"]]
    assert len(options) == 57 and options[:2] == ["ANG MO KIO", "BEDOK"] and options[-2:] == ["No Location", "See Centres"]
    assert notion.row("page-1")[C["planning_area"]] == "TOA PAYOH"  # stored as Toa Payoh
    assert approve(db, notion, **{C["planning_area"]: "BISHAN"})[1]["planning_area"] == "BISHAN"


def test_links_and_bold_that_are_pasted_into_a_plain_field_are_not_saved():
    db, notion = setup()
    flag(db)
    push(db, notion)
    bold = {"text": {"content": "Care Fund Plus"}, "annotations": {"bold": True}}
    notion._apply(
        "page-1",
        {
            C["phone"]: {"rich_text": [{"text": {"content": "6999 8888", "link": {"url": "tel:+6569998888"}}}]},
            C["address"]: {"rich_text": [{"text": {"content": "9 New Road", "link": {"url": "https://maps.example.org/a"}}}]},
            review.NAME_COLUMN: {"rich_text": [bold]},
            review.TITLE_COLUMN: {"title": [bold]},
        },
    )
    notion.set_values("page-1", Status="Approved")
    assert sweep(db, notion)["approved"] == 1
    saved = db.get_document("schemes", "s1")
    assert (saved["phone"], saved["address"], saved["scheme"]) == ("6999 8888", "9 New Road", "Care Fund Plus")


def test_a_live_rule_list_does_not_stop_an_approval():
    db, notion = setup(eligibility=["Aged 60 and above", "Citizens"])
    flag(db, suggestions=[{"field": "llm_description", "new_value": "Cash help. [1](https://example.org/a)"}])
    push(db, notion)
    notion.set_values("page-1", Status="Approved")
    assert sweep(db, notion)["approved"] == 1
    assert db.get_document("schemes", "s1")["eligibility"] == ["Aged 60 and above", "Citizens"]


def test_centres_with_an_older_area_can_be_approved_as_the_row_shows_them():
    db, notion = setup(
        address=["1 A Road, Singapore 111111", "2 B Road, Singapore 222222"],
        phone=["6111 1111", "6222 2222"],
        email=["", ""],
        planning_area=["BEDOK", "South West District"],
    )
    flag(db)
    push(db, notion)
    notion.set_values("page-1", **{C["centres"]: notion.row("page-1")[C["centres"]].replace("6111 1111", "6111 9999")})
    notion.set_values("page-1", Status="Approved")
    assert sweep(db, notion)["approved"] == 1
    saved = db.get_document("schemes", "s1")
    assert (saved["phone"], saved["planning_area"]) == (["6111 9999", "6222 2222"], ["BEDOK", "South West District"])


@pytest.mark.parametrize("old", ["South West District", "Toa Payoh", "Bedok, Geylang Serai", "", None])
def test_older_planning_area_stays_until_someone_picks_one(old):
    db, notion = setup(planning_area=old)
    flag(db)
    push(db, notion)
    assert approve(db, notion)[1]["planning_area"] == old


def test_emptied_planning_area_is_saved_as_no_location():
    db, notion = setup()
    flag(db)
    push(db, notion)
    assert approve(db, notion, **{C["planning_area"]: None})[1]["planning_area"] == "No Location"


def test_approve_saves_translated_tags_even_when_untouched():
    db, notion = setup(scheme_type=["Financial Assistance", "Legal Aid"])
    flag(db)
    push(db, notion)
    notion.set_values("page-1", Status="Approved")

    sweep(db, notion)
    saved = db.get_document("schemes", "s1")
    assert saved["scheme_type"] == ["Financial Assistance"]
    assert saved["what_it_gives"] == ["Financial assistance (general)", "Legal aid and services"]
    assert saved["who_is_it_for"] == ["Seniors"]  # "Legacy tag" is not on the allowed list


def test_record_without_pushed_values_compares_with_the_scheme_now():
    db, notion = setup()
    flag(db)
    push(db, notion)
    record = db.get_document("contentChecks", "check-1")
    del record["pushed_values"]  # pushed before pushed_values existed
    db.seed("contentChecks", "check-1", record)
    notion.set_values("page-1", Status="Approved", **{C["summary"]: "Up to $350 a month."})

    sweep(db, notion)
    saved = db.get_document("schemes", "s1")
    assert saved["summary"] == "Up to $350 a month."
    assert saved["eligibility"] == "Citizens and PRs aged 60 and above."
    assert saved["address"] == "1 Sample Street"


def test_rejected_row_keeps_fields_but_saves_new_hashes():
    db, notion = setup()
    flag(db)
    push(db, notion)
    notion.set_values("page-1", Status="Rejected")

    assert sweep(db, notion)["rejected"] == 1
    saved = db.get_document("schemes", "s1")
    assert saved["eligibility"] == "Citizens aged 65 and above."  # AI's value not applied
    assert saved["content_pages"] == NEW_PAGES  # same change won't flag again
    assert saved["last_scraped_update"] == NOW + timedelta(days=3)  # reviewed: listing confirmed as is
    content = db.get_document("schemeContent", "s1")
    assert content["pages"] == NEW_SNAPSHOT["pages"]
    assert content["updated_at"] == NOW + timedelta(days=3)
    assert db.get_document("contentChecks", "check-1")["status"] == "rejected"
    assert notion.trashed == ["page-1"]


def test_retired_scheme_is_not_written_and_row_is_removed():
    db, notion = setup()
    flag(db)
    push(db, notion)
    db.seed("schemes", "s1", scheme(status="retired"))
    notion.set_values("page-1", Status="Approved")

    assert sweep(db, notion)["skipped"] == 1
    assert db.get_document("schemes", "s1") == scheme(status="retired")
    record = db.get_document("contentChecks", "check-1")
    assert (record["status"], record["skip_reason"]) == ("skipped", "scheme retired")
    assert notion.trashed == ["page-1"]


def test_row_about_a_link_that_was_replaced_is_not_written():
    db, notion = setup()
    flag(db)
    push(db, notion)
    db.seed("schemes", "s1", scheme(link="https://example.org/new"))
    notion.set_values("page-1", Status="Approved")

    assert sweep(db, notion)["skipped"] == 1
    assert db.get_document("schemes", "s1")["eligibility"] == "Citizens aged 65 and above."
    assert notion.trashed == ["page-1"]


def test_firestore_failure_keeps_row_for_next_run():
    db, notion = setup()
    flag(db)
    push(db, notion)
    notion.set_values("page-1", Status="Approved")
    db.fail_writes_for = {"schemes"}

    assert sweep(db, notion)["failed"] == 1
    assert notion.trashed == []
    assert db.get_document("contentChecks", "check-1")["status"] == "pending"

    db.fail_writes_for = set()
    assert sweep(db, notion)["approved"] == 1
    assert notion.trashed == ["page-1"]


@pytest.mark.parametrize("status", ["Approved", "Rejected"])
def test_retry_after_failed_trash_only_trashes_the_row(status):
    db, notion = setup()
    flag(db)
    push(db, notion)
    notion.set_values("page-1", Status=status)
    real_trash = notion.trash_page
    notion.trash_page = lambda page_id: (_ for _ in ()).throw(RuntimeError("Notion down"))

    assert sweep(db, notion)["failed"] == 1
    first_scheme = db.get_document("schemes", "s1")
    first_record = db.get_document("contentChecks", "check-1")
    assert first_record["status"] == status.lower()
    db.seed("schemes", "s1", {**first_scheme, "summary": "Edited after the decision."})

    notion.trash_page = real_trash
    assert sweep(db, notion, now=NOW + timedelta(days=4))["already_applied"] == 1
    assert notion.trashed == ["page-1"]
    saved = db.get_document("schemes", "s1")
    assert saved["summary"] == "Edited after the decision."  # not overwritten by the retry
    assert saved["last_scraped_update"] == first_scheme["last_scraped_update"]  # not moved forward
    assert db.get_document("contentChecks", "check-1") == first_record


def test_sweep_ignores_pending_rows():
    db, notion = setup()
    flag(db)
    push(db, notion)
    assert sweep(db, notion) == {"approved": 0, "rejected": 0, "skipped": 0, "already_applied": 0, "failed": 0}
    assert notion.trashed == []


def test_approved_row_without_new_snapshot_completes_without_error():
    db, notion = setup()
    flag(db, new_snapshot=None)
    push(db, notion)
    notion.set_values("page-1", Status="Approved")

    assert sweep(db, notion)["approved"] == 1
    assert db.get_document("schemeContent", "s1") is None
    assert db.get_document("schemes", "s1")["content_pages"] == NEW_PAGES


def test_rejected_row_without_new_snapshot_completes_without_error():
    db, notion = setup()
    flag(db, new_snapshot=None)
    push(db, notion)
    notion.set_values("page-1", Status="Rejected")

    assert sweep(db, notion)["rejected"] == 1
    assert db.get_document("schemeContent", "s1") is None
    assert db.get_document("schemes", "s1")["content_pages"] == NEW_PAGES


def test_approved_row_without_new_snapshot_completes_without_error():
    db, notion = setup()
    flag(db, new_snapshot=None)
    push(db, notion)
    notion.set_values("page-1", Status="Approved")

    assert sweep(db, notion)["approved"] == 1
    assert db.get_document("schemeContent", "s1") is None
    assert db.get_document("schemes", "s1")["content_pages"] == NEW_PAGES


def test_rejected_row_without_new_snapshot_completes_without_error():
    db, notion = setup()
    flag(db, new_snapshot=None)
    push(db, notion)
    notion.set_values("page-1", Status="Rejected")

    assert sweep(db, notion)["rejected"] == 1
    assert db.get_document("schemeContent", "s1") is None
    assert db.get_document("schemes", "s1")["content_pages"] == NEW_PAGES



def test_scheduled_review_reads_notion_config_from_secret_manager():
    """Both are bound from Secret Manager; without them the hourly job silently does nothing."""
    endpoint = review.scheduled_notion_content_review.__firebase_endpoint__
    keys = {s["key"] for s in endpoint.secretEnvironmentVariables}
    assert {"NOTION_API_TOKEN", "NOTION_CONTENT_CHECK_DATA_SOURCE_ID"} <= keys


@pytest.mark.parametrize("project, used", [("schemessg", True), ("schemessg-v3-dev", False), (None, False)])
def test_only_production_uses_the_board(monkeypatch, project, used):
    """Development has both secrets too."""
    monkeypatch.setenv("NOTION_API_TOKEN", "t")
    monkeypatch.setenv("NOTION_CONTENT_CHECK_DATA_SOURCE_ID", "d")
    monkeypatch.setenv("FB_PROJECT_ID", project) if project else monkeypatch.delenv("FB_PROJECT_ID", raising=False)
    assert (review.notion_config() is not None) is used
    if not used:
        assert "skipped" in review.sweep_decided(db=FakeFirestore(), notion=FakeNotion())
        assert "skipped" in review.push_pending(db=FakeFirestore(), notion=FakeNotion())


#### Several centres


BEDOK, OUTRAM = "1 Bedok Road, Singapore 460001", "254 Outram Road, Singapore 169051"
CENTRES = {
    "address": [BEDOK, OUTRAM],
    "phone": ["6111 1111", ""],
    "email": ["", "b@example.org"],
    "planning_area": ["BEDOK", "OUTRAM"],
}
CENTRE_LINES = f"{BEDOK} | 6111 1111 | BEDOK\n{OUTRAM} |  | b@example.org | OUTRAM"
SEEN_IN_CENTRES = [C[field] for field in ("address", "phone", "email", "planning_area")]


@pytest.fixture
def no_lookup(monkeypatch):
    """No call to OneMap. Returns the addresses that would have been looked up."""
    asked = []
    monkeypatch.setattr("new_scheme.centres._look_up", lambda addresses, seconds: asked.extend(addresses) or {})
    return asked


def approve(db, notion, **values):
    notion.set_values("page-1", Status="Approved", **values)
    result = sweep(db, notion)
    return result, db.get_document("schemes", "s1")


def saved_centres(saved):
    return {field: saved[field] for field in CENTRES}


def test_listing_with_one_centre_keeps_its_own_columns():
    db, notion = setup()
    flag(db)
    push(db, notion)
    row = notion.row("page-1")
    assert row[C["centres"]] == "" and row[C["address"]] == "1 Sample Street" and row[C["phone"]] == "6123 4567"
    assert notion.schema[C["centres"]] == {"rich_text": {}}  # the push adds the column


@pytest.mark.parametrize(
    "live, lines",
    [
        (CENTRES, CENTRE_LINES),
        ({**CENTRES, "phone": "6111 1111", "email": None}, f"{BEDOK} | 6111 1111 | BEDOK\n{OUTRAM} | 6111 1111 | OUTRAM"),
        ({"address": None, "phone": None, "email": None, "planning_area": ["BEDOK", "OUTRAM"]}, "BEDOK\nOUTRAM"),
        ({**CENTRES, "planning_area": "BEDOK"}, f"{BEDOK} | 6111 1111\n{OUTRAM} |  | b@example.org"),
    ],
    ids=["lists", "one phone for every centre", "only areas", "several addresses with one area"],
)
def test_several_centres_show_one_line_each_and_stay_as_they_are(live, lines, no_lookup):
    db, notion = setup(**live)
    flag(db)
    push(db, notion)
    row = notion.row("page-1")
    assert row[C["centres"]] == lines
    assert {row[column] for column in SEEN_IN_CENTRES} == {review.SEE_CENTRES}
    result, saved = approve(db, notion)
    assert result["approved"] == 1 and saved["eligibility"] == "Citizens and PRs aged 60 and above."
    assert saved_centres(saved) == live  # approving another field does not touch them


def test_volunteer_can_add_change_and_remove_centres(no_lookup):
    db, notion = setup(**CENTRES)
    flag(db)
    push(db, notion)
    new = "3 Tampines Road, Singapore 520003"
    _, saved = approve(db, notion, **{C["centres"]: f"{OUTRAM} | 6222 2222 | b@example.org\n{new}"})
    assert saved_centres(saved) == {
        "address": [OUTRAM, new],
        "phone": ["6222 2222", ""],
        "email": ["b@example.org", ""],
        "planning_area": ["OUTRAM", "No Location"],
    }
    assert no_lookup == [new]


def test_agents_centres_are_saved_as_lists_with_their_areas(no_lookup):
    """Also for a listing that had one centre until now."""
    db, notion = setup()
    flag(db, suggestions=[{"field": "centres", "new_value": CENTRES, "quote": "Two centres", "page_url": LINK}])
    push(db, notion)
    row = notion.row("page-1")
    assert row[C["centres"]] == CENTRE_LINES and row["Changed by AI"] == ["Centres"]
    assert notion.compared("page-1")[C["centres"]][:2] == ("1 Sample Street | 6123 4567 | help@example.org | Toa Payoh", CENTRE_LINES)
    _, saved = approve(db, notion)
    assert saved_centres(saved) == CENTRES
    assert no_lookup == []  # the agent already found the areas


def test_going_from_several_centres_to_one_saves_plain_text(no_lookup):
    db, notion = setup(**CENTRES)
    flag(db)
    push(db, notion)
    _, saved = approve(db, notion, **{C["centres"]: f"{BEDOK} | 6111 1111"})
    assert saved_centres(saved) == {"address": BEDOK, "phone": "6111 1111", "email": "", "planning_area": "BEDOK"}


def test_emptying_centres_does_not_delete_them(no_lookup, warnings):
    db, notion = setup(**CENTRES)
    flag(db)
    push(db, notion)
    _, saved = approve(db, notion, **{C["centres"]: " "})
    assert saved_centres(saved) == CENTRES
    assert any("Centres" in message for message in warnings)


def test_contact_gone_from_one_of_several_centres_is_for_the_volunteer_to_place(no_lookup):
    """The page doesn't say which centre a new number is for, so none is filled in."""
    db, notion = setup(**CENTRES)
    gone = {"contact": "61111111", "pages": [LINK], "replacements": ["6333 3333"]}
    flag(db, suggestions=[], contact_check=[gone])
    push(db, notion)
    body = notion.body_text("page-1")
    assert notion.row("page-1")[C["centres"]] == CENTRE_LINES
    assert "61111111" in body and "6333 3333" in body and "Centres" in body


def test_one_value_never_replaces_several_centres(no_lookup):
    """A record from before "centres" existed can still suggest a single address."""
    db, notion = setup(**CENTRES)
    flag(db, suggestions=[{"field": "address", "new_value": "9 New Road"}])
    push(db, notion)
    _, saved = approve(db, notion, **{C["address"]: "9 New Road"})
    assert saved_centres(saved) == CENTRES


def test_line_that_cannot_be_read_goes_back_to_the_volunteer(no_lookup):
    db, notion = setup(**CENTRES)
    flag(db)
    push(db, notion)
    result, saved = approve(db, notion, **{C["centres"]: f"{BEDOK} | 6111 1111 | a@example.org | Mondays"})
    assert result["failed"] == 1 and saved_centres(saved) == CENTRES
    assert notion.row("page-1")["Status"] == review.STATUS_WAITING and notion.trashed == []
    assert "too many parts" in notion.body_text("page-1")[:200]  # first thing in the row
    result, saved = approve(db, notion, **{C["centres"]: f"{BEDOK} | 6111 1111 | a@example.org"})
    assert result["approved"] == 1 and saved["email"] == "a@example.org"


@pytest.mark.parametrize(
    "line, area",
    [
        (f"{BEDOK} | 6111 1111 | tampines", "TAMPINES"),  # typed by a person, who knows better
        (f"{BEDOK} | 6111 1111", "BEDOK"),
        ("3 Tampines Road, Singapore 520003 | 6111 1111 | BEDOK", "TAMPINES"),  # only the address was changed
        ("9 Nowhere Road | 6111 1111 | BEDOK", "BEDOK"),  # not found, so the area that was typed
    ],
    ids=["other area", "area removed", "area of the old address", "address not found"],
)
def test_area_at_the_end_of_a_centres_line(monkeypatch, line, area):
    monkeypatch.setattr("new_scheme.centres._look_up", lambda addresses, seconds: {each: "TAMPINES" for each in addresses if "Tampines" in each})
    db, notion = setup(**CENTRES)
    flag(db)
    push(db, notion)
    _, saved = approve(db, notion, **{C["centres"]: f"{line}\n{CENTRE_LINES.splitlines()[1]}"})
    assert saved["planning_area"] == [area, "OUTRAM"] and saved["phone"] == ["6111 1111", ""]


def test_misspelt_area_does_not_become_an_email(no_lookup):
    db, notion = setup(**CENTRES)
    flag(db)
    push(db, notion)
    result, saved = approve(db, notion, **{C["centres"]: f"{BEDOK} | 6111 1111 | BEDOKK\n{OUTRAM}"})
    assert result["failed"] == 1 and saved_centres(saved) == CENTRES
    assert "no phone, email or planning area" in notion.body_text("page-1")[:200]


#### The name, in two places


@pytest.mark.parametrize(
    "title, field",
    [("Care Fund Plus", "Care Fund"), ("Care Fund", "Care Fund Plus"), ("Care Fund Plus", "Care Fund Plus"), ("", "Care Fund Plus")],
    ids=["page name", "field", "both, as the board's rule does", "page name emptied"],
)
def test_name_can_be_changed_in_either_place(title, field):
    db, notion = setup()
    flag(db)
    push(db, notion)
    assert notion.row("page-1")[review.NAME_COLUMN] == "Care Fund" and notion.schema[review.NAME_COLUMN] == {"rich_text": {}}
    _, saved = approve(db, notion, **{"Scheme name": title, review.NAME_COLUMN: field})
    assert saved["scheme"] == "Care Fund Plus" and list(saved["reviewer_edits"]) == ["scheme"]


def test_two_different_new_names_go_back():
    db, notion = setup()
    flag(db)
    push(db, notion)
    result, saved = approve(db, notion, **{"Scheme name": "Care A", review.NAME_COLUMN: "Care B"})
    assert result["failed"] == 1 and saved["scheme"] == "Care Fund" and "Make them the same" in notion.body_text("page-1")


#### Schemes with only some contact details


NO_CONTACTS = {"address": "", "phone": "", "email": "", "planning_area": "No Location"}
ONLY_EMAIL = {**NO_CONTACTS, "email": "a@b.sg"}


@pytest.mark.parametrize("missing", ["", None], ids=["empty text", "nothing stored"])
def test_only_an_email_uses_the_email_field_and_not_centres(missing, no_lookup):
    live = {**ONLY_EMAIL, "address": missing, "phone": missing}
    db, notion = setup(**live)
    flag(db)
    push(db, notion)
    row = notion.row("page-1")
    assert [row[C[f]] for f in ("centres", "address", "phone", "email", "planning_area")] == ["", "", "", "a@b.sg", "No Location"]
    assert saved_centres(approve(db, notion)[1]) == live  # approving another field leaves all four as they were


@pytest.mark.parametrize(
    "typed, expected",
    [
        ({"email": "new@b.sg"}, {"email": "new@b.sg"}),
        ({"email": "a@b.sg, c@d.sg"}, {"email": "a@b.sg, c@d.sg"}),
        ({"phone": "6111 1111"}, {"phone": "6111 1111"}),
        ({"address": BEDOK}, {"address": BEDOK, "planning_area": "BEDOK"}),
        ({"email": ""}, {"email": ""}),
        ({"centres": "new@b.sg"}, {"email": "new@b.sg"}),
        ({"centres": f"{BEDOK} | 6111 1111"}, {"address": BEDOK, "phone": "6111 1111", "email": "", "planning_area": "BEDOK"}),
    ],
    ids=["email", "two emails", "phone added", "address added", "email removed", "one email in Centres", "one place in Centres"],
)
def test_one_place_is_always_saved_as_text(monkeypatch, typed, expected):
    """Never as lists, which are for several centres, also when someone uses Centres for it."""
    monkeypatch.setattr("new_scheme.centres._look_up", lambda addresses, seconds: {BEDOK: "BEDOK"})
    db, notion = setup(**ONLY_EMAIL)
    flag(db)
    push(db, notion)
    saved = approve(db, notion, **{C[field]: value for field, value in typed.items()})[1]
    assert saved_centres(saved) == {**ONLY_EMAIL, **expected}


def test_hourly_job_can_look_up_areas():
    secrets = review.scheduled_notion_content_review.__firebase_endpoint__.secretEnvironmentVariables
    assert "ONEMAP_EMAIL_PASSWORD" in {secret["key"] for secret in secrets}


def test_rejecting_the_agents_centres_keeps_the_one_centre(no_lookup):
    """The columns then still say "See Centres", which is not an address."""
    db, notion = setup()
    flag(db, suggestions=[{"field": "centres", "new_value": CENTRES}])
    push(db, notion)
    _, saved = approve(db, notion, **{C["centres"]: ""})
    assert saved_centres(saved) == {field: scheme()[field] for field in CENTRES}


def test_new_centre_typed_in_an_empty_box_does_not_replace_the_others(no_lookup):
    db, notion = setup()
    flag(db)
    push(db, notion)
    new = "3 Tampines Road, Singapore 520003"
    result, saved = approve(db, notion, **{C["centres"]: new})
    assert result["failed"] == 1 and saved["address"] == "1 Sample Street"
    old = "1 Sample Street | 6123 4567 | help@example.org"
    assert notion.row("page-1")["Status"] == review.STATUS_WAITING and old in notion.body_text("page-1")[:300]
    result, saved = approve(db, notion, **{C["centres"]: f"{old}\n{new}"})
    assert result["approved"] == 1 and saved["address"] == ["1 Sample Street", new]


def test_change_in_the_wrong_column_goes_back_instead_of_getting_lost(no_lookup):
    db, notion = setup(**CENTRES)
    flag(db)
    push(db, notion)
    result, saved = approve(db, notion, **{C["phone"]: "6999 9999"})
    assert result["failed"] == 1 and saved_centres(saved) == CENTRES
    assert notion.row("page-1")["Status"] == review.STATUS_WAITING and notion.trashed == []
    assert "Phone" in notion.body_text("page-1")[:200]


def test_known_areas_are_not_lost_when_onemap_has_no_answer(monkeypatch):
    waits = []
    monkeypatch.setattr("new_scheme.centres._look_up", lambda addresses, seconds: waits.append(seconds) or {})
    db, notion = setup(**{**CENTRES, "address": [BEDOK, OUTRAM, "5 Third Road"], "planning_area": ["BEDOK", "OUTRAM"]})
    flag(db)
    push(db, notion)
    lines = notion.row("page-1")[C["centres"]].replace("6111 1111", "6222 2222")
    result, saved = approve(db, notion, **{C["centres"]: lines})
    assert result["failed"] == 1 and saved["planning_area"] == ["BEDOK", "OUTRAM"]
    assert notion.row("page-1")["Status"] == review.STATUS_WAITING and "5 Third Road" in notion.body_text("page-1")[:300]
    assert waits[0] > 5  # nobody is waiting for this job, as they are for a Slack form


@pytest.mark.parametrize("broken", ["add_first", "update_page"])
def test_notion_error_while_sending_back_does_not_stop_the_sweep(no_lookup, monkeypatch, broken):
    db, notion = setup(**CENTRES)
    db.seed("schemes", "s2", scheme())
    flag(db)
    flag(db, check_id="check-2", scheme_id="s2")
    push(db, notion, ("check-1", "check-2"))
    notion.set_values("page-1", Status="Approved", **{C["centres"]: "a | b | c | d"})
    notion.set_values("page-2", Status="Approved")

    def fail(*args, **kwargs):
        raise RuntimeError("Notion is down")

    with monkeypatch.context() as patch:
        patch.setattr(notion, broken, fail)
        result = sweep(db, notion)
    assert result["approved"] == 1 and result["failed"] == 1 and notion.trashed == ["page-2"]
    before = notion.body_text("page-1").count("Not saved")
    sweep(db, notion)
    assert notion.body_text("page-1").count("Not saved") <= 1 and before == 0


#### Logo


OLD_LOGO, NEW_LOGO = "https://example.org/old.png", "https://example.org/new.png"


def files(*links):
    """A Files column as Notion returns it. An upload has no lasting link."""
    upload = {"type": "file", "file": {"url": "https://notion.example/x.png", "expiry_time": "2026-11-01T11:00:00Z"}}
    return {
        "type": "files",
        "files": [{"name": "a", **({"type": "external", "external": {"url": u}} if u else upload)} for u in links],
    }


def approve_logo(live, *links):
    db, notion = setup(image=live)
    flag(db)
    push(db, notion)
    notion.pages["page-1"]["properties"][C["image"]] = files(*links)
    result, saved = approve(db, notion)
    return result, saved["image"], notion


def test_row_shows_the_logo_and_leaves_it_when_nobody_changes_it():
    db, notion = setup(image=OLD_LOGO)
    flag(db)
    push(db, notion)
    assert notion.pages["page-1"]["properties"][C["image"]]["files"] == [
        {"name": C["image"], "type": "external", "external": {"url": OLD_LOGO}}
    ]
    assert notion.schema[C["image"]] == {"files": {}}  # the push adds the column
    result, saved = approve(db, notion)
    assert result["approved"] == 1 and saved["image"] == OLD_LOGO


def test_new_logo_is_saved():
    result, saved, _ = approve_logo(OLD_LOGO, NEW_LOGO)
    assert result["approved"] == 1 and saved == NEW_LOGO


def test_scheme_without_a_logo_can_get_one():
    assert approve_logo(None, NEW_LOGO)[1] == NEW_LOGO
    result, saved, notion = approve_logo(None, "")  # an upload
    assert result["failed"] == 1 and saved is None and "upload" in notion.body_text("page-1")[:250]


def test_wrong_logo_can_be_removed():
    """The site then shows the organisation's initials."""
    assert approve_logo(OLD_LOGO)[1] == ""


def test_svg_logo_is_fine():
    assert approve_logo(OLD_LOGO, "https://example.org/logo.svg?v=2")[1] == "https://example.org/logo.svg?v=2"


@pytest.mark.parametrize("live", [None, "http://example.org/old.png"], ids=["no logo", "older http link"])
def test_approving_without_touching_the_logo_keeps_it(live):
    db, notion = setup(image=live)
    flag(db)
    push(db, notion)
    assert notion.row("page-1")[C["image"]] == ([live] if live else [])
    assert approve(db, notion)[1]["image"] == live


@pytest.mark.parametrize(
    "links, reason",
    [
        (("",), "upload"),
        (("http://example.org/new.png",), "https"),
        ((OLD_LOGO, NEW_LOGO), "more than one"),
        ((NEW_LOGO, ""), "more than one"),
    ],
    ids=["uploaded", "http", "old one still there", "new and uploaded"],
)
def test_logo_that_cannot_be_used_goes_back_to_the_volunteer(links, reason):
    result, saved, notion = approve_logo(OLD_LOGO, *links)
    assert result["failed"] == 1 and saved == OLD_LOGO
    assert notion.row("page-1")["Status"] == review.STATUS_WAITING and reason in notion.body_text("page-1")[:250]


@pytest.mark.parametrize("host", ["app.notion.com", "www.notion.so", "file.notion.so", "prod-files.notionusercontent.com"])
def test_logo_link_that_only_works_in_notion_goes_back(host):
    result, saved, notion = approve_logo(OLD_LOGO, f"https://{host}/image/https%3A%2F%2Fexample.org%2Fnew.png")
    assert result["failed"] == 1 and saved == OLD_LOGO and "only works in Notion" in notion.body_text("page-1")


#### The scheme's link


NEW_SITE = "https://example.org/new-page"


@pytest.mark.parametrize(
    "typed",
    [
        {"plain_text": NEW_SITE},
        {"plain_text": NEW_SITE, "href": NEW_SITE},
        {"plain_text": "Care Fund | Example", "href": NEW_SITE},
    ],
    ids=["text", "link", "pasted as the page's title"],
)
def test_reviewer_can_type_another_link(typed):
    db, notion = setup()
    flag(db)
    push(db, notion)
    assert notion.row("page-1")[C["link"]] == LINK and notion.schema[C["link"]] == {"rich_text": {}}
    assert approve_typed(db, notion, "link", [typed])["link"] == NEW_SITE


def test_untouched_link_stays_also_in_a_row_from_before_it_was_text():
    db, notion = setup(link="https://Example.org")
    flag(db)
    push(db, notion)
    notion.pages["page-1"]["properties"][C["link"]] = {"type": "url", "url": "https://Example.org"}
    saved = approve(db, notion)[1]
    assert saved["link"] == "https://Example.org" and "link" not in saved.get("reviewer_edits", {})


def test_link_that_is_not_an_address_goes_back():
    db, notion = setup()
    flag(db)
    push(db, notion)
    assert approve_typed(db, notion, "link", [{"plain_text": "the Care Fund page"}])["link"] == LINK
    assert notion.row("page-1")["Status"] == review.STATUS_WAITING and "one web address" in notion.body_text("page-1")


#### Links, bold and sources


FORM, SHEET = "https://example.org/form.pdf", "https://example.org/sheet_(2026).pdf#page=2"
SOURCED = f'**Who:** aged 60 and above [1]({SHEET} "Fact sheet, page 2") [2](https://Example.org "Home page")\n- Use [the form]({FORM}).'


def pieces(notion, field):
    return notion.pages["page-1"]["properties"][C[field]]["rich_text"]


def approve_typed(db, notion, field, value):
    """Approve after a reviewer typed in a field: `value` is what Notion then returns."""
    notion.pages["page-1"]["properties"][C[field]] = {"type": "rich_text", "rich_text": value}
    return approve(db, notion)[1]


def test_reviewer_sees_links_instead_of_markdown_and_approving_saves_it_as_it_was():
    db, notion = setup()
    flag(db, suggestions=[{"field": "eligibility", "new_value": SOURCED}])
    push(db, notion)
    shown = "Who: aged 60 and above [1] [2]\n- Use the form."
    assert "".join(piece["plain_text"] for piece in pieces(notion, "eligibility")) == shown
    assert {p["plain_text"]: p["href"] for p in pieces(notion, "eligibility") if p["href"]} == {
        "[1]": SHEET, "[2]": "https://Example.org/", "the form": FORM,
    }
    _, new, name = notion.compared("page-1")[C["eligibility"]]
    assert new == shown and "[1] Fact sheet, page 2\n[2] Home page" in name  # what each number is
    saved = approve(db, notion)[1]
    assert saved["eligibility"] == SOURCED and "reviewer_edits" not in saved


def test_source_in_the_middle_of_a_paragraph():
    text = f'Cash help every month [1]({SHEET} "Fact sheet, page 2"). It also pays for meals [2]({FORM} "Form").\n\n- For seniors'
    db, notion = setup()
    flag(db, suggestions=[{"field": "llm_description", "new_value": text}])
    push(db, notion)
    _, new, name = notion.compared("page-1")[C["llm_description"]]
    assert new == "Cash help every month [1]. It also pays for meals [2].\n\n- For seniors"
    assert "[1] Fact sheet, page 2\n[2] Form" in name
    saved = approve(db, notion)[1]
    assert saved["llm_description"] == saved["description"] == text


def test_source_keeps_its_name_when_its_address_is_also_a_normal_link():
    texts = {"eligibility": f'Aged 60 and above [1]({FORM} "Form (2026)")', "how_to_apply": f"Send [the form]({FORM})."}
    db, notion = setup()
    flag(db, suggestions=[{"field": field, "new_value": text} for field, text in texts.items()])
    push(db, notion)
    saved = approve(db, notion)[1]
    assert {field: saved[field] for field in texts} == texts


def test_live_text_with_sources_is_not_a_change():
    db, notion = setup(eligibility=SOURCED)
    flag(db, suggestions=[{"field": "summary", "new_value": "Up to $400 a month."}])
    push(db, notion)
    db.collection("schemes").document("s1").update({"eligibility": "Changed elsewhere."})
    assert approve(db, notion)[1]["eligibility"] == "Changed elsewhere."


def test_reviewer_can_change_and_add_a_source():
    db, notion = setup(eligibility=SOURCED)
    flag(db)
    push(db, notion)
    other = "https://example.org/other"
    saved = approve_typed(db, notion, "eligibility", [
        {"plain_text": "Aged 60 and above "}, {"plain_text": "[1]", "href": SHEET}, {"plain_text": " "},
        {"plain_text": "[2]", "href": other}, {"plain_text": "\nAsk "}, {"plain_text": "a@b.sg", "href": "mailto:a@b.sg"},
        {"plain_text": " or "}, {"plain_text": "www.b.sg", "href": "http://www.b.sg/"}, {"plain_text": " or "},
        {"plain_text": "our page", "href": "/2f1b"}, {"plain_text": "\nBring ID ", "annotations": {"bold": True}},
        {"plain_text": "3", "href": FORM},
    ])
    assert saved["eligibility"] == (
        f'Aged 60 and above [1]({SHEET} "Fact sheet, page 2") [2]({other})\n'
        f"Ask a@b.sg or www.b.sg or our page\n**Bring ID** [3]({FORM})"
    )


def test_text_with_more_links_than_notion_takes_is_kept_whole():
    text = "\n".join(f'- Rule {n} [{n}](https://example.org/{n} "Page {n}")' for n in range(1, 90))
    db, notion = setup()
    flag(db, suggestions=[{"field": "eligibility", "new_value": text}])
    push(db, notion)
    assert len(pieces(notion, "eligibility")) <= 100
    assert all(len(cell) <= 100 for block in notion.children["page-1"] for cell in block_cells(block))
    assert approve(db, notion)[1]["eligibility"] == text


def test_lines_that_stay_the_same_are_gray():
    db, notion = setup(eligibility="- Aged 65\n- Citizens")
    flag(db, suggestions=[{"field": "eligibility", "new_value": "- Aged 60\n- Citizens"}])
    push(db, notion)
    cells = notion.children["page-1"][-1]["toggle"]["children"][0]["table"]["children"][1]["table_row"]["cells"]
    gray = [[p["text"]["content"] for p in cell if p.get("annotations", {}).get("color") == "gray"] for cell in cells]
    assert gray == [[], ["- Citizens"], ["- Citizens"]]


#### What a reviewer typed stays


LATER = NOW + timedelta(days=30)


def next_month(db, notion, suggestions):
    flag(db, "check-2", suggestions=suggestions)
    push(db, notion, ["check-2"], now=LATER)
    return notion.row("page-2")


def test_ai_does_not_replace_what_a_reviewer_typed():
    db, notion = setup()
    flag(db)
    push(db, notion)
    _, saved = approve(db, notion, **{C["eligibility"]: "Aged 62 and above.", C["phone"]: "6999 9999"})
    assert saved["reviewer_edits"] == dict.fromkeys(["eligibility", "phone"], NOW + timedelta(days=3))

    row = next_month(db, notion, [
        {"field": "eligibility", "new_value": "Aged 60 and above."}, {"field": "summary", "new_value": "Up to $400."},
    ])
    assert (row[C["eligibility"]], row[C["summary"]]) == ("Aged 62 and above.", "Up to $400.")
    assert row["Changed by AI"] == ["Summary"]
    old, new, name = notion.compared("page-2")[C["eligibility"]]
    assert (old, new) == ("Aged 62 and above.", "Aged 60 and above.")
    assert "Not filled in: a reviewer wrote the current text on 4 Nov 2026" in name
    boxes = [b["callout"]["rich_text"] for b in notion.children["page-2"] if b["type"] == "callout"]
    assert any("- Eligibility: the AI suggests another text" in p["text"]["content"] for box in boxes for p in box)

    notion.set_values("page-2", Status="Approved")
    sweep(db, notion, now=LATER)
    saved = db.get_document("schemes", "s1")
    assert (saved["eligibility"], saved["summary"]) == ("Aged 62 and above.", "Up to $400.")
    assert saved["reviewer_edits"]["eligibility"] == NOW + timedelta(days=3)


def test_taking_the_ais_value_ends_that():
    db, notion = setup(reviewer_edits={"eligibility": NOW, "phone": NOW})
    flag(db)
    push(db, notion)
    _, saved = approve(db, notion, **{C["eligibility"]: "Citizens and PRs aged 60 and above."})
    assert saved["reviewer_edits"] == {"phone": NOW}


def test_old_value_that_a_reviewer_put_back_is_theirs_too():
    db, notion = setup()
    flag(db)
    push(db, notion)
    _, saved = approve(db, notion, **{C["eligibility"]: "Citizens aged 65 and above."})
    assert saved["eligibility"] == "Citizens aged 65 and above." and list(saved["reviewer_edits"]) == ["eligibility"]


def test_list_of_centres_does_not_replace_an_address_that_a_reviewer_typed(no_lookup):
    db, notion = setup(reviewer_edits={"address": NOW})
    flag(db, suggestions=[{"field": "centres", "new_value": CENTRES}])
    push(db, notion)
    row = notion.row("page-1")
    assert (row[C["centres"]], row[C["address"]]) == ("", "1 Sample Street")
    _, saved = approve(db, notion, **{C["centres"]: CENTRE_LINES})
    assert saved_centres(saved) == CENTRES and "address" not in saved["reviewer_edits"]


#### The planning area follows the address


@pytest.mark.parametrize(
    "found, area", [({OUTRAM: "OUTRAM"}, "OUTRAM"), ({}, "No Location")], ids=["found", "not found"]
)
def test_scheme_that_moved_does_not_stay_in_its_old_area(monkeypatch, found, area):
    monkeypatch.setattr("new_scheme.centres._look_up", lambda addresses, seconds: found)
    db, notion = setup(address=BEDOK, planning_area="BEDOK")
    flag(db)
    push(db, notion)
    _, saved = approve(db, notion, **{C["address"]: OUTRAM})
    assert (saved["address"], saved["planning_area"]) == (OUTRAM, area)


def test_new_unit_in_the_same_building_keeps_its_area(no_lookup):
    db, notion = setup(address=BEDOK, planning_area=["BEDOK"])
    flag(db)
    push(db, notion)
    _, saved = approve(db, notion, **{C["address"]: "1 Bedok Road, #02-01, Singapore 460001"})
    assert saved["planning_area"] == ["BEDOK"] and no_lookup == []


def test_area_of_the_suggested_address_is_used_only_for_that_address(monkeypatch):
    suggested = [{"field": "address", "new_value": OUTRAM}, {"field": "planning_area", "new_value": "OUTRAM"}]
    monkeypatch.setattr("new_scheme.centres._look_up", lambda addresses, seconds: {BEDOK: "BEDOK"})
    for edits, area in (
        ({}, "OUTRAM"),
        ({C["address"]: BEDOK}, "BEDOK"),  # the volunteer corrected the address
        ({C["address"]: BEDOK, C["planning_area"]: "CHANGI"}, "CHANGI"),  # and typed an area
    ):
        db, notion = setup()
        flag(db, suggestions=suggested)
        push(db, notion)
        assert approve(db, notion, **edits)[1]["planning_area"] == area


#### Submissions: new schemes, updates and retirements (#637)


NEW_LINK = "https://new.example.org/aid"
DRAFT = {
    "llm_description": "Food parcels every month.",
    "summary": "Food for families.",
    "eligibility": f'- Families on ComCare [1]({NEW_LINK}/form.pdf "Form")',
    "how_to_apply": "Call them.",
    "who_is_it_for": ["Low income families"],
    "what_it_gives": ["Food support"],
    "scheme_type": ["Food Support"],
    "agency": "Food Group",
    "address": "1 Bedok Road, Singapore 460001",
    "phone": "6999 8888",
    "email": None,
    "service_area": "No Service Boundaries",
    "search_booster": "groceries",
}


def submit(db, kind, entry_id="entry-1", **entry):
    db.seed(
        "schemeEntries",
        entry_id,
        {
            "typeOfRequest": kind,
            "review_status": "pending",
            "pipeline_status": "completed",
            "Scheme": "Food Aid",
            "Link": NEW_LINK,
            "llm_fields": DRAFT,
            "planning_area": "BEDOK",
            "logo_url": "https://new.example.org/logo.png",
            "scraped_text": "page text",
            "research": {"to_check": ["Fee not confirmed"], "notes": "Name changed.", "submitted_name": "Food help"},
            **entry,
        },
    )


def update_entry(db, **entry):
    submit(db, "update", targetSchemeId="s1", **{"Scheme": "Care Fund", "Link": LINK, **entry})


def push_waiting(db, notion, now=NOW):
    return review.push_pending(db=db, notion=notion, cfg=CFG, now=now)


def test_new_scheme_gets_a_row_and_approving_it_adds_the_scheme(no_lookup):
    db, notion = FakeFirestore(), FakeNotion()
    submit(db, "New")
    assert push_waiting(db, notion)["created"] == 1
    row = notion.row("page-1")
    assert (row["Type"], row["Scheme name"], row["Scheme ID"], row["Check ID"]) == ("New", "Food Aid", "", "entry-1")
    assert row[C["eligibility"]] == DRAFT["eligibility"].replace(' "Form"', "") and row["Changed by AI"] == []
    assert "Names of the numbered sources[1] Form" in notion.body_text("page-1")
    body = notion.body_text("page-1")
    for part in ("not on schemes.sg yet", "Fee not confirmed", "Name changed.", "The name that was sent in: Food help"):
        assert part in body
    assert push_waiting(db, notion) == {"created": 0, "updated": 0, "skipped_decided": 0, "failed": 0}

    notion.set_values("page-1", Status="Approved", Reviewer="Ann", **{C["summary"]: "Food parcels for families."})
    assert sweep(db, notion)["approved"] == 1
    entry = db.get_document("schemeEntries", "entry-1")
    saved = db.get_document("schemes", entry["approved_scheme_id"])
    assert (entry["Status"], entry["approved_by"], "review_status" in entry) == ("approved", "ann@example.org", False)
    assert entry["reviewed_data"]["scheme_name"] == "Food Aid" and entry["llm_fields"]["phone"] == "6999 8888"
    assert list(saved["reviewer_edits"]) == ["summary"]
    expected = {
        **DRAFT,
        "scheme": "Food Aid",
        "link": NEW_LINK,
        "image": "https://new.example.org/logo.png",
        "summary": "Food parcels for families.",
        "description": DRAFT["llm_description"],
        "email": "",
        "planning_area": "BEDOK",
        "status": "active",
        "scraped_text": "page text",
        "source_entry_id": "entry-1",
        "approved_by": "ann@example.org",
    }
    assert {field: saved[field] for field in expected} == expected
    assert saved["created_at"] and saved["approved_at"] and notion.trashed == ["page-1"]


def test_notion_approval_saves_the_same_fields_as_a_slack_approval(no_lookup, mocker):
    """Nobody should be able to tell from a scheme where it was approved."""
    import json

    from new_scheme import approval_handler

    from tests.fakes import FakeSlackClient

    db, notion = FakeFirestore(), FakeNotion()
    for entry_id in ("in-slack", "in-notion"):
        submit(db, "new", entry_id)
    push(db, notion, check_ids=(), now=NOW)
    review.push_flagged([], db=db, notion=notion, cfg=CFG, now=NOW, entry_ids=["in-notion"])
    notion.set_values("page-1", Status="Approved", Reviewer="Ann")
    sweep(db, notion)

    text = {"scheme_name": "Food Aid", "scheme_url": NEW_LINK, "agency": "Food Group", "image_url": "https://new.example.org/logo.png",
            "centres": "1 Bedok Road, Singapore 460001 | 6999 8888", **{f: DRAFT[f] for f in ("llm_description", "eligibility", "how_to_apply")}}  # fmt: skip
    tags = {f: [{"value": tag} for tag in DRAFT[f]] for f in ("who_is_it_for", "what_it_gives", "scheme_type")}
    values = {f"{f}_block": {f: {"value": v}} for f, v in text.items()}
    values |= {f"{f}_block": {f: {"selected_options": v}} for f, v in tags.items()}
    mocker.patch.object(approval_handler, "get_firestore_client", return_value=db)
    event = {"user": {"id": "U1"}, "view": {"private_metadata": json.dumps({"doc_id": "in-slack"}), "state": {"values": values}}}
    assert approval_handler.handle_new_scheme_approval(FakeSlackClient("ann@example.org"), event, "in-slack") == {"response_action": "clear"}

    slack, board = (
        db.get_document("schemes", db.get_document("schemeEntries", entry_id)["approved_scheme_id"])
        for entry_id in ("in-slack", "in-notion")
    )
    assert {**slack, "source_entry_id": ""} == {**board, "source_entry_id": ""}


def test_update_shows_what_changes_and_saves_only_that(no_lookup):
    db, notion = setup(status="inactive", link_check_fail_streak=3, image="https://example.org/old.png")
    fields = {"eligibility": "Citizens aged 60 and above.", "summary": "up to $300 a month", "how_to_apply": None}
    update_entry(db, llm_fields=fields, planning_area="No Location", logo_url=None, Changes="The age is 60 now")
    push_waiting(db, notion)
    row = notion.row("page-1")
    assert (row["Type"], row["Changed by AI"]) == ("Edit", ["Eligibility"])  # the summary says the same as before
    assert row[C["how_to_apply"]] == "Apply online."  # the draft has none, so the live text stays
    assert "The request says: The age is 60 now" in notion.body_text("page-1")

    db.seed("schemes", "s1", {**db.get_document("schemes", "s1"), "agency": "Renamed FSC"})
    notion.set_values("page-1", Status="Approved", Reviewer="Ann")
    assert sweep(db, notion)["approved"] == 1
    saved = db.get_document("schemes", "s1")
    assert saved["eligibility"] == "Citizens aged 60 and above." and saved["agency"] == "Renamed FSC"
    assert saved["status"] == "active" and "link_check_fail_streak" not in saved
    assert saved["image"] == "https://example.org/old.png" and saved["source_entry_id"] == "entry-1"
    assert saved["content_pages"][0]["hash"] == "old-hash"  # only the monthly check sets this
    entry = db.get_document("schemeEntries", "entry-1")
    assert entry["approved_scheme_id"] == "s1" and entry["reviewed_data"]["agency"] == "Renamed FSC"


def test_update_does_not_rewrite_an_address_that_is_the_same_place(no_lookup):
    for live, changed in (("1 Bedok Road, #02-03, Singapore 460001", []), ("9 Old Road, Singapore 460009", ["Address"])):
        db, notion = setup(address=live, planning_area="BEDOK")
        update_entry(db, llm_fields={"address": "BLK 1, 1 BEDOK ROAD, SINGAPORE 460001"}, logo_url=None)
        push_waiting(db, notion)
        assert notion.row("page-1")["Changed by AI"] == changed


def test_update_keeps_the_live_centres_that_the_draft_leaves_out(no_lookup):
    live = {"address": ["1 Bedok Road, Singapore 460001", "2 Tampines Road, Singapore 520002"], "phone": ["6111 1111", "6222 2222"],
            "email": "", "planning_area": ["BEDOK", "TAMPINES"]}  # fmt: skip
    db, notion = setup(**live)
    update_entry(db, llm_fields={"address": "1 Bedok Road, Singapore 460001", "phone": "6333 3333"}, planning_area="BEDOK")
    push_waiting(db, notion)
    assert notion.row("page-1")[C["centres"]].splitlines() == [
        "1 Bedok Road, Singapore 460001 | 6333 3333 | BEDOK",
        "2 Tampines Road, Singapore 520002 | 6222 2222 | TAMPINES",
    ]
    notion.set_values("page-1", Status="Approved")
    sweep(db, notion)
    saved = db.get_document("schemes", "s1")
    assert (saved["address"], saved["phone"]) == (live["address"], ["6333 3333", "6222 2222"])


def test_retire_row_says_what_it_does_and_takes_the_scheme_off_the_site():
    db, notion = setup()
    db.seed("schemes", "s2", scheme(scheme="Care Fund Plus", link="https://example.org/plus"))
    db.seed("schemes_embeddings", "s1", {"embedding": [1]})
    submit(db, "retire", targetSchemeId="s1", retiredReason="Same programme", mergedInto="s2", llm_fields=None)
    push_waiting(db, notion)
    row, body = notion.row("page-1"), notion.body_text("page-1")
    assert (row["Type"], row["Scheme name"]) == ("Retire", "Care Fund")
    for part in ("off SchemesSG and out of search", "Same programme", "Care Fund Plus (https://example.org/plus)"):
        assert part in body

    notion.set_values("page-1", Status="Approved", Reviewer="Ann", **{C["summary"]: "Typed by mistake"})
    assert sweep(db, notion)["approved"] == 1
    saved = db.get_document("schemes", "s1")
    assert (saved["status"], saved["merged_into"], saved["retired_by"]) == ("retired", "s2", "ann@example.org")
    assert saved["summary"] == "Up to $300 a month." and db.get_document("schemes_embeddings", "s1") is None
    assert db.get_document("schemeEntries", "entry-1")["Status"] == "approved"


@pytest.mark.parametrize("kind", ["new", "update", "retire"])
def test_rejected_submission_changes_no_scheme(kind):
    db, notion = setup()
    submit(db, kind, targetSchemeId="s1", retiredReason="Ended")
    push_waiting(db, notion)
    notion.set_values("page-1", Status="Rejected", Reviewer="Ann")
    assert sweep(db, notion)["rejected"] == 1
    assert db.list_documents("schemes") == {"s1": scheme()}  # not even "Last updated"
    entry = db.get_document("schemeEntries", "entry-1")
    assert (entry["Status"], entry["rejected_by"], "review_status" in entry) == ("rejected", "ann@example.org", False)
    assert notion.trashed == ["page-1"]


@pytest.mark.parametrize("kind", ["new", "update", "retire"])
def test_submission_is_saved_once_when_the_row_could_not_be_removed(kind, no_lookup):
    db, notion = setup()
    submit(db, kind, targetSchemeId="s1", retiredReason="Ended")
    push_waiting(db, notion)
    notion.set_values("page-1", Status="Approved")
    trash, notion.trash_page = notion.trash_page, lambda page_id: (_ for _ in ()).throw(RuntimeError("Notion down"))
    assert sweep(db, notion)["failed"] == 1
    after = db.list_documents("schemes")
    notion.trash_page = trash
    assert sweep(db, notion, now=NOW + timedelta(days=4))["already_applied"] == 1
    assert db.list_documents("schemes") == after and notion.trashed == ["page-1"]


@pytest.mark.parametrize("failing", ["schemes", "schemeEntries"])
def test_submission_is_never_half_saved(failing, no_lookup):
    db, notion = FakeFirestore(), FakeNotion()
    submit(db, "new")
    push_waiting(db, notion)
    notion.set_values("page-1", Status="Approved")
    db.fail_writes_for = {failing}
    assert sweep(db, notion)["failed"] == 1
    assert db.list_documents("schemes") == {} and notion.trashed == []
    db.fail_writes_for = set()
    assert sweep(db, notion)["approved"] == 1 and len(db.list_documents("schemes")) == 1


def test_submission_and_monthly_check_of_one_scheme_have_rows_of_their_own():
    db, notion = setup()
    flag(db)
    update_entry(db, llm_fields={"eligibility": "Citizens aged 55 and above."})
    push_waiting(db, notion)
    assert [notion.row(page)["Check ID"] for page in ("page-1", "page-2")] == ["check-1", "entry-1"]
    assert "Another row is about this scheme too" in notion.body_text("page-2") and "/p/page1" in notion.body_text("page-2")
    # Next month's check refreshes the row of the last one, not the submission's
    flag(db, check_id="check-2")
    push(db, notion, ["check-2"])
    assert [notion.row(page)["Check ID"] for page in ("page-1", "page-2")] == ["check-2", "entry-1"]
    assert db.get_document("schemeEntries", "entry-1") is not None and len(notion.pages) == 2

    notion.set_values("page-1", Status="Approved")
    assert sweep(db, notion)["approved"] == 1
    notion.set_values("page-2", Status="Approved")
    assert sweep(db, notion)["failed"] == 1  # the same field: the volunteer has to see what was approved in between
    assert "Eligibility: Citizens and PRs aged 60 and above." in notion.body_text("page-2")
    assert db.get_document("schemes", "s1")["eligibility"] == "Citizens and PRs aged 60 and above."
    notion.set_values("page-2", Status="Approved")
    assert sweep(db, notion)["approved"] == 1
    assert db.get_document("schemes", "s1")["eligibility"] == "Citizens aged 55 and above."


def test_push_that_failed_halfway_does_not_make_a_second_row():
    db, notion = FakeFirestore(), FakeNotion()
    submit(db, "new")
    db.fail_writes_for = {"schemeEntries"}
    assert push_waiting(db, notion)["failed"] == 1
    db.fail_writes_for = set()
    assert push_waiting(db, notion)["updated"] == 1 and len(notion.pages) == 1


@pytest.mark.parametrize("kind, live", [("update", {"status": "retired"}), ("retire", {"status": "retired"})])
def test_submission_about_a_scheme_that_is_gone_can_only_be_rejected(kind, live):
    db, notion = setup()
    submit(db, kind, targetSchemeId="s1", retiredReason="Ended")
    push_waiting(db, notion)
    db.seed("schemes", "s1", scheme(**live))
    notion.set_values("page-1", Status="Approved")
    assert sweep(db, notion)["failed"] == 1
    assert notion.row("page-1")["Status"] == review.STATUS_WAITING and "Set Status to Rejected" in notion.body_text("page-1")
    assert db.get_document("schemes", "s1") == scheme(**live)


def test_new_scheme_with_only_an_email(no_lookup):
    db, notion = FakeFirestore(), FakeNotion()
    submit(db, "new", llm_fields={**DRAFT, "address": None, "phone": None, "email": "a@b.sg"}, planning_area=None)
    push_waiting(db, notion)
    row = notion.row("page-1")
    assert (row[C["centres"]], row[C["address"]], row[C["phone"]], row[C["email"]]) == ("", "", "", "a@b.sg")
    notion.set_values("page-1", Status="Approved")
    sweep(db, notion)
    saved = db.get_document("schemes", db.get_document("schemeEntries", "entry-1")["approved_scheme_id"])
    assert saved_centres(saved) == ONLY_EMAIL


@pytest.mark.parametrize("columns", [("Scheme name", review.NAME_COLUMN), (C["link"],)], ids=["name", "link"])
def test_new_scheme_needs_a_name_and_a_link(columns, no_lookup):
    db, notion = FakeFirestore(), FakeNotion()
    submit(db, "new")
    push_waiting(db, notion)
    notion.set_values("page-1", Status="Approved", **dict.fromkeys(columns, ""))
    assert sweep(db, notion)["failed"] == 1
    assert db.list_documents("schemes") == {} and "needs a name and a link" in notion.body_text("page-1")


def test_reviewer_is_the_last_editor_when_nobody_is_named():
    db, notion = setup()
    flag(db)
    push(db, notion)
    notion.set_values("page-1", Status="Approved")
    notion.pages["page-1"]["last_edited_by"] = {"object": "user", "id": "u1"}
    sweep(db, notion)
    assert db.get_document("contentChecks", "check-1")["decided_by"] == "ann@example.org"


def test_reviewer_is_never_this_job():
    """The board's rule puts whoever edits a row in Reviewer, and this job edits rows too."""
    page = {"properties": {"Reviewer": {"people": [{"id": "bot", "type": "bot"}]}}, "last_edited_by": {"id": "u1"}}
    assert review.reviewer_of(page, {"u1": "ann@example.org"}) == "ann@example.org"


def test_entry_notes_say_what_the_slack_card_said():
    entry = {
        "typeOfRequest": "update",
        "pipeline_error": "MANUAL_REVIEW_NEEDED: research didn't finish",
        "shared_link": {"doc_id": "s9", "scheme": "Other Aid", "link": LINK},
        "research": {
            "concern": "duplicate",
            "duplicate_of": "s8",
            "duplicate_name": "Help Fund",
            "paused": {"notice": "No intake", "url": LINK, "confirmed": False},
        },
    }
    notes = "\n".join(entry_review.entry_notes(entry, {"phone": "6123 4567"}))
    for part in ("Looks like a duplicate of Help Fund (s8)", "may be paused", "No intake", "Other Aid (s9)", "research didn't finish"):
        assert part in notes
    assert "MANUAL_REVIEW" not in notes
    assert "the live text stays. Check that it is still right: phone" in notes  # the draft has none


#### What the review of #637 found


def test_a_row_that_only_renumbered_a_field_never_brings_its_old_text_back():
    """Two rows, two fields. The sources are counted across both, so the first row's approval touched the second's field."""
    sheet, form = "https://example.org/sheet.pdf", "https://example.org/form.pdf"
    db, notion = setup(how_to_apply=f"Old steps. [1]({form})")
    flag(db, suggestions=[{"field": "eligibility", "new_value": f"Aged 60 and above. [1]({sheet})"}])
    push(db, notion)
    db.seed("schemes", "s1", scheme(how_to_apply=f"New steps. [1]({form})"))  # approved on another row
    notion.set_values("page-1", Status="Approved")

    assert sweep(db, notion)["approved"] == 1
    saved = db.get_document("schemes", "s1")
    assert saved["eligibility"] == f"Aged 60 and above. [1]({sheet})"
    assert saved["how_to_apply"] == f"New steps. [2]({form})"


@pytest.mark.parametrize("broken", ["update_page", "add_first"])
def test_a_change_counts_as_seen_only_once_the_volunteer_was_told(broken, monkeypatch):
    db, notion = setup()
    flag(db)
    push(db, notion)
    db.seed("schemes", "s1", scheme(eligibility="Approved on another row."))
    notion.set_values("page-1", Status="Approved")
    with monkeypatch.context() as patch:
        patch.setattr(notion, broken, lambda *a: (_ for _ in ()).throw(RuntimeError("Notion down")))
        sweep(db, notion)

    notion.set_values("page-1", Status="Approved")
    assert sweep(db, notion)["approved"] == 0
    assert db.get_document("schemes", "s1")["eligibility"] == "Approved on another row."
    assert "Eligibility: Approved on another row." in notion.body_text("page-1")


def test_approvals_are_saved_when_notion_gives_no_emails(monkeypatch):
    db, notion = setup()
    flag(db)
    push(db, notion)
    notion.set_values("page-1", Status="Approved", Reviewer="Ann")
    monkeypatch.setattr(notion, "list_users", lambda: (_ for _ in ()).throw(RuntimeError("403: no user information")))
    assert sweep(db, notion)["approved"] == 1
    assert db.get_document("contentChecks", "check-1")["decided_by"] == "u1"


def test_monthly_check_never_takes_over_the_row_of_a_submission():
    db, notion = setup()
    update_entry(db, llm_fields={"eligibility": "Citizens aged 55 and above."})
    push_waiting(db, notion)
    flag(db)
    assert push_waiting(db, notion)["created"] == 1
    assert [notion.row(page)["Check ID"] for page in ("page-1", "page-2")] == ["entry-1", "check-1"]


def test_a_guessed_logo_never_competes_with_the_one_we_have():
    live = {"image": "https://a.sg/logo.png"}
    entry = {"typeOfRequest": "update", "Scheme": "A", "Link": LINK, "llm_fields": {}, "logo_url": "https://a.sg/banner.jpg"}
    assert "image" not in [s["field"] for s in entry_review.draft_changes(entry, live)]
