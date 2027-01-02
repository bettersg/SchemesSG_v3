"""The research agent: what it may open, what it may submit, and what happens when it fails. No network or model."""

import asyncio
import json
import re
import socket
from datetime import date, timedelta
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

import pytest
from app.clients import onemap
from app.clients.onemap import PLANNING_AREAS
from app.services import (
    citations,
    fact_check,
    research_agent,
    research_checks,
    research_draft,
    research_hooks,
    research_result,
    web_reader,
)
from app.services.fact_check import (
    Evidence,
    FactCheck,
    LineCheck,
)
from app.services.research_checks import check_draft
from app.services.research_draft import Research, SchemeDraft
from langchain_core.messages import AIMessage, ToolMessage


ASK_ELIGIBILITY = "Contact Example Charity to check if you can apply."
ASK_STEPS = "Contact Example Charity to ask how to apply."
LINK = "https://www.example-charity.sg/befriending"
PAGE = (
    "Befriending for seniors. You must be **60 years old and above** and live in [Rochor](https://charity.sg/rochor). "
    "To join, call our office and a coordinator will visit you at home. "
    "Call +65 6294-2350 or write to help@charity.sg. 81 Dunlop Street, Singapore 209408."
)
GOOD = {
    "scheme": "Befriending",
    "link": LINK,
    "agency": "Example Charity",
    "address": "81 Dunlop Street, Singapore 209408",
    "phone": "6294 2350",
    "email": "help@charity.sg",
    "summary": "A volunteer visits seniors.",
    "search_booster": "lonely, befriender",
    "description": "Befriending pairs a senior with a volunteer. " + "It helps people feel less alone at home. " * 6
    + "\n\nVolunteers visit each week and call in between visits.",
    "eligibility": "- Aged 60 or above\n- Living in Rochor",
    "how_to_apply": "Call the charity's office.\n\n1. A coordinator visits you at home.\n\nEnquiries: 6294 2350",
    "evidence": [
        {"line": "Aged 60 or above", "quote": "must be 60 years old and above", "url": LINK, "scope": "scheme"},
        {"line": "Living in Rochor", "quote": "60 years old and above and live in Rochor", "url": LINK, "scope": "scheme"},
        {"line": "Call the charity's office.", "quote": "To join, call our office", "url": LINK, "scope": "scheme"},
        {"line": "A coordinator visits you at home.", "quote": "a coordinator will visit you at home", "url": LINK, "scope": "scheme"},
    ],
}


LINK_WORKS = web_reader.link_works  # the real one; the tests below replace it


@pytest.fixture(autouse=True)
def boundaries(monkeypatch):
    monkeypatch.delenv("EXA_API_KEY", raising=False)
    monkeypatch.setattr(web_reader, "image_problem", lambda _url: None)
    monkeypatch.setattr(web_reader, "link_works", lambda url: not url.endswith("/dead"))
    area = MagicMock()
    area.return_value.get_planning_area.return_value = "ROCHOR"
    monkeypatch.setattr(research_checks, "PlanningAreaService", area)


def run_with_page(**kwargs):
    links = {"https://charity.sg/rochor", "https://charity.sg/dead"}
    return Research(
        listed={"other": {"scheme": "Other", "status": "active"}}, pages={LINK: PAGE}, links=links, compared=True, **kwargs
    )


# --- What it may open


@pytest.mark.parametrize(
    "address", ["127.0.0.1", "10.0.0.5", "169.254.169.254", "192.168.1.1", "::1", "fd00::1", "0.0.0.0", "100.64.0.1"]
)
def test_private_hosts_are_never_opened(monkeypatch, address):
    monkeypatch.setattr(socket, "getaddrinfo", lambda *a, **k: [(0, 0, 0, "", (address, 443))])
    monkeypatch.setattr(web_reader.requests, "get", MagicMock(side_effect=AssertionError("must not be requested")))

    assert not web_reader.is_public_url("https://looks-fine.sg/")
    assert "not a public web address" in web_reader.read_page("https://looks-fine.sg/").error


@pytest.mark.parametrize("url", ["file:///etc/passwd", "ftp://a.sg/", "https://", "http://[bad", "javascript:alert(1)"])
def test_only_web_addresses_are_opened(url):
    assert not web_reader.is_public_url(url)


def test_a_redirect_to_a_private_host_is_refused(monkeypatch):
    hosts = {"public.sg": "8.8.8.8", "metadata.internal": "169.254.169.254"}
    monkeypatch.setattr(socket, "getaddrinfo", lambda host, *a, **k: [(0, 0, 0, "", (hosts[host], 80))])
    hop = MagicMock(is_redirect=True, headers={"location": "http://metadata.internal/token"})
    hop.__enter__.return_value = hop
    get = MagicMock(return_value=hop)
    monkeypatch.setattr(web_reader.requests, "get", get)

    assert "not a public web address" in web_reader.read_page("https://public.sg/").error
    assert get.call_count == 1


def test_page_keeps_footer_contacts_and_decodes_hidden_emails():
    code = "2a" + "".join(f"{ord(c) ^ 0x2A:02x}" for c in "hi@charity.sg")
    html = f"""<title>T</title><header><img src="/logo.png"></header><main>Hello</main>
      <a href="https://other.org/x">Other</a><a href="/apply">Apply</a><script>var a = "6999 9999"</script>
      <footer>Tel 6294 2350 <span data-cfemail="{code}">[protected]</span></footer>"""

    page = web_reader.parse_html(html.encode(), "https://charity.sg/home")

    assert "6294 2350" in page.text and "hi@charity.sg" in page.text
    assert "6999 9999" not in page.text
    assert page.logos == ["https://charity.sg/logo.png"]
    assert page.links[0] == ("https://charity.sg/apply", "Apply")
    assert "[Apply](https://charity.sg/apply)" in page.text  # so a step can link the form where it names it


CLASSES = (
    "Class 1 label for drivers. Online via eService\nLog in with the SingPass of the driver.\nBy Email\nSubmit the documents. "
    "Fee of 1 dollar."
)


@pytest.mark.parametrize(
    ("line", "quote", "reason"),
    [
        ("Class 1, online: log in with the driver's Singpass", "Log in with the SingPass of the driver", ""),
        ("Class 3, online: log in with the driver's Singpass", "Log in with the SingPass of the driver", "3 is not in its quote"),
        ("Class 1, online: pay 5 dollars", "Log in with the SingPass of the driver", "5 is not in its quote"),
        ("Pay 1 dollar", "Log in with the SingPass of the driver", "1 is not in its quote"),
        ("Apply online or by email.", "Online via eService ... By Email", ""),  # the second part is a whole line
        ("Apply online or by email.", "Online via eService ... the driver", "not on any page"),
        ("Apply by email.", "By Email", "not on any page"),  # too little to prove anything
    ],
)
def test_a_name_with_a_number_and_a_short_heading_can_be_proven(line, quote, reason):
    item = Evidence(line=line, quote=quote, url=LINK, scope="scheme")

    failed = fact_check.missing_proof([line], [item], {LINK: CLASSES})

    assert (reason in failed[line]) if reason else failed == {}


def test_the_card_asks_for_a_review_when_most_steps_were_removed():
    run = run_with_page(name="Befriending", draft=SchemeDraft(**{**GOOD, "how_to_apply": "Step a here.\n\n1. Step b here.\n2. Lost a label?"}))
    run.unproven = {"Step a here.": "x", "Step b here.": "x"}

    research = research_result.result(run)["research"]
    assert any("half or more of how to apply was removed" in item for item in research["to_check"])
    assert research["mostly_removed"] == ["how_to_apply"]  # so that an update keeps the live steps
    run.unproven = {"Step a here.": "x"}
    research = research_result.result(run)["research"]
    assert not any("was removed" in item for item in research["to_check"]) and research["mostly_removed"] == []


def test_an_address_with_a_stray_bracket_can_be_linked():
    page = web_reader.parse_html(b'<main><a href="/form-editable)-final.pdf">SSA form</a></main>', "https://charity.sg/")
    run = run_with_page(draft=SchemeDraft(**{**GOOD, "how_to_apply": f"Complete the {page.text}."}))
    run.links = {target for target, _ in page.documents}

    assert page.text == "[SSA form](https://charity.sg/form-editable%29-final.pdf)"
    assert "how_to_apply" not in check_draft(research_checks.tidy(run.draft), run)


@pytest.mark.parametrize(
    ("written", "phone"),
    [
        ("1800 8585 885", "1800 858 5885"),
        ("62942350, +65 6294-2350", "6294 2350, 6294 2350"),
        ("6562 9423", "6562 9423"),  # not a country code
        ("12345", "12345"),
    ],
)
def test_phones_are_written_in_the_local_format(written, phone):
    assert research_checks.tidy(SchemeDraft(**{**GOOD, "phone": written})).phone == phone


@pytest.mark.parametrize("kind", ["html", "markdown"])
def test_a_long_page_names_the_parts_that_it_does_not_show(kind):
    row = "<tr><td>Copy of the vehicle registration</td><td colspan=3>To submit if there are changes from the last application</td></tr>"
    if kind == "html":
        body = f"<h2>For <b>Drivers</b></h2><table>{row * 50}</table><h2>For <b>Agencies</b></h2><p>Log in with CorpPass</p>{'<p>More words</p>' * 400}"
        page = web_reader.parse_scraped(f"<html><body>{body}</body></html>", LINK)
    else:
        page = web_reader.parse_scraped(
            "## For Drivers\n" + "A line of text\n" * 700 + "## For Agencies\nLog in with CorpPass\n" + "More words\n" * 400
            + "\n\n---PAGE BREAK---\n\n## Another page", LINK
        )

    start = web_reader.describe(page, 7000)
    assert "CorpPass" not in start and "Headings of parts not shown below" in start
    named = next(line for line in start.splitlines() if line.startswith("Headings of parts"))
    assert named.endswith("find: For Agencies")
    assert "Log in with CorpPass" in web_reader.describe(page, 7000, find="For Agencies")
    assert "Headings of parts" not in web_reader.describe(page, 100_000)


def test_a_table_keeps_its_rows_and_columns_with_merged_cells_repeated():
    html = """<main>Documents<table><caption>For drivers</caption>
      <tr><th rowspan=2>Document</th><th colspan=2>Type of application</th></tr><tr><th>New</th><th>Change of vehicle</th></tr>
      <tr><td>Mobility report <a href="/f.pdf">form</a></td><td>✓</td><td>✘</td></tr><tr><td>Licence | copy</td><td colspan=2>✓</td></tr></table>
      <table><tr><td rowspan=0>Class 1</td><td>Report</td></tr><tr><td>Licence</td></tr></table>
      <table><tr><td>Menu</td></tr><tr><td>About us</td></tr></table>
      <table><tr><td><table><tr><td>Name</td><td>Call</td></tr><tr><td>Ann</td><td>6294 2350</td></tr></table></td></tr></table></main>"""

    page = web_reader.parse_html(html.encode(), "https://charity.sg/docs")

    assert page.text.splitlines() == [
        "Documents",
        "For drivers",
        "| Document | Type of application | Type of application |",
        "| Document | New | Change of vehicle |",
        "| Mobility report [form](https://charity.sg/f.pdf) | ✓ | ✘ |",
        "| Licence / copy | ✓ | ✓ |",
        "| Class 1 | Report |",
        "| Class 1 | Licence |",
        "Menu",
        "About us",
        "| Name | Call |",
        "| Ann | 6294 2350 |",
    ]
    text = fact_check.plain(page.text)
    assert fact_check.find_quote(text, "Document New Change of vehicle")
    assert fact_check.find_quote(text, "New ... Mobility report form")  # a short part must be a whole cell
    assert not fact_check.find_quote(text, "Mobility ... Licence copy Type")
    assert not fact_check.find_quote(text, "About ... Mobility report form")
    assert not fact_check.find_quote("| Not | eligible |", "Not eligible")  # two cells
    assert web_reader.is_document("https://charity.sg/f.pdf", "form") and page.documents[0][0] == "https://charity.sg/f.pdf"


def pdf_bytes(*pages):
    """A small real PDF with one line of text per page."""
    kids = " ".join(f"{3 + 2 * i} 0 R" for i in range(len(pages)))
    font = "<</Type/Font/Subtype/Type1/BaseFont/Helvetica>>"
    objects = ["<</Type/Catalog/Pages 2 0 R>>", f"<</Type/Pages/Kids[{kids}]/Count {len(pages)}>>"]
    for i, text in enumerate(pages):
        stream = f"BT /F1 12 Tf 10 100 Td ({text}) Tj ET"
        objects.append(f"<</Type/Page/Parent 2 0 R/Contents {4 + 2 * i} 0 R/Resources<</Font<</F1 {font}>>>>/MediaBox[0 0 900 200]>>")
        objects.append(f"<</Length {len(stream)}>>stream\n{stream}\nendstream")
    body, offsets = "%PDF-1.4\n", []
    for number, item in enumerate(objects, 1):
        offsets.append(len(body))
        body += f"{number} 0 obj{item}endobj\n"
    table = "".join(f"{offset:010d} 00000 n \n" for offset in offsets)
    size = len(objects) + 1
    return f"{body}xref\n0 {size}\n0000000000 65535 f \n{table}trailer<</Size {size}/Root 1 0 R>>\nstartxref\n{len(body)}\n%%EOF".encode()


def test_a_long_pdf_shows_its_outline_and_the_pages_that_match(monkeypatch):
    filler = "General information about the company and its history. " * 12
    pages = [f"Home Care Services {filler}", f"Private nursing {filler}", f"Subsidised nursing for seniors with a means test {filler}"]
    monkeypatch.setattr(web_reader, "fetch", lambda url: (url, "application/octet-stream", pdf_bytes(*pages)))

    page = web_reader.read_page("https://charity.sg/booklet.pdf")
    start, found = web_reader.describe(page, 900), web_reader.describe(page, 900, find="subsidised means test")

    assert "3 Subsidised nursing for seniors" in start and "call read_page again with find" in start
    assert "[Page 1]" in start and "[Page 3]" not in start
    assert "[Page 3]" in found and "[Page 1]" not in found
    assert web_reader.pdf_page(page.text, page.text.index("means test")) == 3


def test_a_government_form_is_read_with_its_choices_through_a_short_link(monkeypatch):
    form_id = "692903ff8b29a56240741bc1"
    form = {"title": "School form", "form_fields": [{"title": "1st choice", "fieldOptions": ["Katong School", "Delta School"]}]}
    replies = {
        "https://go.gov.sg/apply": f'<p id="url" data-href="https://form.gov.sg/{form_id}">You will be redirected</p>'.encode(),
        f"https://form.gov.sg/{form_id}": b"<div id=root></div>",
        f"https://form.gov.sg/api/v3/forms/{form_id}": {"form": form},
    }

    def get(url, **_kwargs):
        reply = MagicMock(is_redirect=False, status_code=200, headers={"content-type": "text/html"})
        reply.iter_content.return_value = [replies[url]]
        reply.json.return_value = replies[url]
        reply.__enter__.return_value = reply
        return reply

    monkeypatch.setattr(web_reader.requests, "get", get)
    monkeypatch.setattr(web_reader, "is_public_url", lambda _url: True)

    page = web_reader.read_page("https://go.gov.sg/apply")

    assert page.url == f"https://form.gov.sg/{form_id}"
    assert "Choices: Katong School | Delta School" in web_reader.describe(page, 1000, name="Delta School")


def test_a_closed_government_form_does_not_count_as_a_working_link(monkeypatch):
    old = "https://form.gov.sg/62df6ef76916ee001367010f"
    message = {"message": "Please use the new form at https://go.gov.sg/newform. Thank you.", "isPageFound": True}
    monkeypatch.setattr(web_reader, "fetch", lambda url: (old, "text/html", b"<div id=root></div>"))
    reply = MagicMock(status_code=404, **{"json.return_value": message})
    monkeypatch.setattr(web_reader.requests, "get", lambda *_a, **_k: reply)
    monkeypatch.setattr(web_reader, "exa_page_text", MagicMock(side_effect=AssertionError("an old copy must not be used")))
    monkeypatch.setattr(web_reader, "link_works", LINK_WORKS)

    run = run_with_page()
    shown = research_agent.read_page.func(old, SimpleNamespace(context=run))

    assert not web_reader.link_works("https://go.gov.sg/oldform")
    assert "this form is closed" in shown and "https://go.gov.sg/newform" in run.links

    reply.status_code, reply.json.return_value = 500, {"message": "Try again later"}
    assert "could not check" in web_reader.read_page(old).error  # neither closed nor open
    assert not web_reader.link_works(old)


def test_text_shown_only_after_a_click_is_found_and_can_be_quoted():
    data = r'{"title":"Delta School","content":"\\u003cp\\u003eAges 16 to 18, apply by 30 September.\\u003c/p\\u003e"}'
    body = f"<main>Pick a school to see its dates.</main><script>self.data.push('{data}')</script>"
    page = web_reader.parse_html(body.encode(), "https://moe.gov.sg/dates")

    shown = web_reader.describe(page, 1000, name="Delta School (DS)")

    assert "Ages 16 to 18" in shown and web_reader.HIDDEN_MARK in page.text
    assert fact_check.find_quote(page.text, "Ages 16 to 18, apply by 30 September")
    assert 'The words "Other School" are not on this page.' in web_reader.describe(page, 1000, name="Other School")


def test_hidden_text_is_found_even_when_the_page_also_shows_the_name():
    data = r'{"title":"Delta School","content":"Ages 16 to 18 only. A hospital doctor must send the referral before 30 September."}'
    shown = "Welcome to Delta School. " + "We teach work skills to young people in the west of Singapore. " * 3
    page = web_reader.parse_html(f"<main>{shown}</main><script>x('{data}')</script>".encode(), "https://moe.gov.sg/delta")

    web_reader.describe(page, 1000, name="Delta School")
    once = page.text
    web_reader.describe(page, 1000, name="Delta School", find="Delta School")

    assert "must send the referral before 30 September" in once
    assert page.text == once  # asking again adds nothing
    plain = web_reader.parse_html(f"<head><style>.delta-school {{}}</style></head><main>{shown}</main>".encode(), "https://moe.gov.sg/d")
    web_reader.describe(plain, 1000, name="Delta School")
    assert web_reader.HIDDEN_MARK not in plain.text  # nor does a page that hides nothing


def test_a_passage_is_not_sent_twice():
    short = web_reader.Page(url="u", text="Befriending is for seniors.")
    long = web_reader.Page(url="u", text="General news. " * 200 + "Befriending is for seniors.")

    assert web_reader.describe(short, 1000, name="Befriending").count("is for seniors") == 1
    assert web_reader.describe(long, 1000, name="Befriending").count("is for seniors") == 1  # past the part that is shown


def test_a_malformed_address_costs_only_itself(monkeypatch):
    page = web_reader.parse_html(b'<a href="https://[broken/intake">Bad</a><a href="/good">Good</a><p>Text</p>', "https://charity.sg/")
    assert [url for url, _ in page.links] == ["https://charity.sg/good"] and "Text" in page.text

    assert web_reader.parse_scraped("[Bad](https://[broken/x.pdf) [Good](https://charity.sg/a.pdf)", "u").documents == [
        ("https://charity.sg/a.pdf", "Good")
    ]

    closed = web_reader.Page(url="u", error="this form is closed. Its message: use https://[broken/intake or https://go.gov.sg/new")
    monkeypatch.setattr(web_reader, "read_page", lambda _url: closed)
    model = ScriptedModel(FIND, ("read_page", {"url": "u"}), ("submit_draft", {**GOOD, "link": "https://[broken"}), ("revise_draft", {"link": LINK}))

    assert research(monkeypatch, model)["scheme_url"] == LINK


def test_a_scanned_pdf_is_reported_not_guessed(monkeypatch):
    monkeypatch.setattr(web_reader, "fetch", lambda url: (url, "application/pdf", pdf_bytes("", "")))

    assert "scanned images" in web_reader.read_page("https://charity.sg/scan.pdf").error


def test_a_draft_is_sent_back_once_when_the_submitted_pdfs_were_not_opened(monkeypatch):
    pdf = "https://charity.sg/booklet.pdf"
    monkeypatch.setattr(f"{__name__}.PAGE", f"{PAGE} [Brochure]({pdf})")
    model = ScriptedModel(FIND, ("submit_draft", GOOD), ("revise_draft", {"notes": "The brochure is not about this."}))

    result = research(monkeypatch, model)

    assert pdf in [m.content for m in model.seen[-1] if isinstance(m, ToolMessage)][1]
    assert result["research"]["notes"] == "The brochure is not about this."


def test_a_form_that_the_steps_name_without_a_link_is_asked_for_once(monkeypatch):
    form = "https://form.gov.sg/692903ff8b29a56240741bc1"
    monkeypatch.setattr(f"{__name__}.PAGE", f"{PAGE} Fill in the [application form]({form}).")
    step = {"line": "Fill in the application form.", "quote": "Fill in the application form", "url": LINK, "scope": "scheme"}
    draft = {**GOOD, "how_to_apply": "Fill in the application form.\n\nEnquiries: 6294 2350", "evidence": [*GOOD["evidence"], step]}
    linked = f"Fill in the [application form]({form}).\n\nEnquiries: 6294 2350"
    model = ScriptedModel(FIND, ("submit_draft", draft), ("revise_draft", {"how_to_apply": linked}))

    result = research(monkeypatch, model)

    assert form in [m.content for m in model.seen[-1] if isinstance(m, ToolMessage)][1]
    assert result["llm_fields"]["how_to_apply"] == linked
    assert result["research"]["notes"] is None


def test_pdfs_on_a_page_are_listed_apart_even_after_many_links():
    links = "".join(f'<a href="/p{i}">Page {i}</a>' for i in range(60))
    html = f'{links}<a href="/files/2026%20Booklet.pdf">Full Brochure</a><iframe src="/files/fees.pdf"></iframe>'

    page = web_reader.parse_html(html.encode(), "https://charity.sg/")

    assert [target for target, _ in page.documents] == [
        "https://charity.sg/files/2026%20Booklet.pdf",
        "https://charity.sg/files/fees.pdf",
    ]
    assert "Full Brochure: https://charity.sg/files/2026%20Booklet.pdf" in web_reader.describe(page, 1000)


def test_pdfs_are_found_in_what_the_crawler_returned():
    page = web_reader.parse_scraped("# Home care\nSee the [brochure](https://charity.sg/b.pdf) or [us](https://charity.sg/).", "u")

    assert page.documents == [("https://charity.sg/b.pdf", "brochure")]


# --- What it may submit


def test_a_draft_backed_by_the_page_is_accepted():
    run = run_with_page()

    assert check_draft(SchemeDraft(**GOOD), run) == {}
    assert run.planning_area == "ROCHOR"


@pytest.mark.parametrize(
    ("field", "value", "problem"),
    [
        ("phone", "6123 4567", "not on any page"),
        ("phone", "62942350", "not written like"),
        ("email", "someone@else.sg", "not on any page"),
        ("address", "1 Fake Road, Singapore 999999", "not on any page"),
        ("address", "81 Dunlop Street", "postal code"),
        ("address", "", "no planning area"),
        ("how_to_apply", "Call us.\n\nEnquiries: 6123 4567", "61234567 is not on any page"),
        ("how_to_apply", "Fill in the [form](https://made-up.sg/form).", "is not a link on any page you opened"),
        ("how_to_apply", "Apply at charity.sg/rochor today.", "can't be clicked"),
        ("how_to_apply", "Apply [here](https://charity.sg/rochor).", "name the page in the link text"),
        ("how_to_apply", "Apply through the [Rochor office](https://charity.sg/dead).", "does not open"),
        ("description", "Long. " * 600, "over 2900 characters"),
        ("eligibility", "- Write to else@where.sg", "else@where.sg is not on any page"),
        ("link", "https://www.example-charity.sg/never-opened", "open this page"),
        ("description", "- Only\n- Bullets\n\n- Here", "opening paragraph"),
        ("eligibility", "• Aged 60", "bullets"),
        ("how_to_apply", "Call the office. " * 37, "is 111 words"),
        ("description", GOOD["description"] + " The website does not list a fee.", "blames the provider"),
        ("how_to_apply", "", "is empty"),
    ],
)
def test_a_draft_that_breaks_a_rule_is_sent_back(field, value, problem):
    assert problem in check_draft(SchemeDraft(**{**GOOD, field: value}), run_with_page())[field]


def test_a_duplicate_must_name_another_listed_scheme():
    run = run_with_page(target_id="mine")
    run.listed["mine"] = {"scheme": "Mine"}

    for other, expected in (("other", False), ("mine", True), ("made-up", True)):
        draft = SchemeDraft(**GOOD, concern="duplicate", duplicate_of=other)
        assert ("duplicate_of" in check_draft(draft, run)) is expected


def test_it_must_look_for_duplicates_and_search_before_submitting(monkeypatch):
    monkeypatch.setenv("EXA_API_KEY", "x")
    run = run_with_page()
    run.compared = False

    assert {"duplicates", "status"} <= check_draft(SchemeDraft(**GOOD), run).keys()


@pytest.mark.parametrize(
    ("page_email", "email", "steps", "asked"),
    [
        ("hi@example-charity.sg", "apply@agency.sg", "", True),
        ("hi@example-charity.sg", "hi@example-charity.sg", "Enquiries: 6294 2350 or apply@agency.sg", True),
        ("hi@example-charity.sg", "hi@example-charity.sg", "- Enquiries: apply@agency.sg", True),
        ("hi@example-charity.sg", "hi@example-charity.sg", "1. Email the agency at apply@agency.sg.", False),  # named in a step
        ("hi@mail.example-charity.sg", "hi@mail.example-charity.sg", "", False),
        ("nobody", "apply@agency.sg", "", False),  # the provider shows no address of its own
    ],
)
def test_another_organisations_email_is_not_given_as_the_providers(page_email, email, steps, asked):
    run = run_with_page(draft=SchemeDraft(**{**GOOD, "email": email, "how_to_apply": steps}))
    run.pages[LINK] = f"Write to {page_email}. The agency takes applications at apply@agency.sg."

    assert ("contacts" in research_checks.reminders(run)) is asked
    assert ("Check contacts: apply@agency.sg may belong" in (research_result.result(run)["research"]["notes"] or "")) is asked


# --- The loop


class ScriptedModel:
    """Plays back tool calls, and records which tools the loop forced. `verdict` answers the second check."""

    def __init__(self, *steps, verdict=lambda line: "supported", missing=(), correction="", other_pages=lambda line: ""):
        self.steps, self.forced, self.seen, self.checked = list(steps), [], [], []
        self.verdict, self.missing, self.correction, self.other_pages = verdict, list(missing), correction, other_pages

    def with_structured_output(self, _schema):
        checker = MagicMock()

        async def ainvoke(messages):
            prompt = messages[-1].content
            self.checked.append(prompt)
            if isinstance(self.verdict, Exception):
                raise self.verdict
            lines = re.findall(r"^(\d+)\. (.*)$", prompt.split("Lines:")[1].split("<page")[0], re.MULTILINE)
            return FactCheck(
                lines=[
                    LineCheck(
                        line=int(i),
                        other_pages=self.other_pages(line),
                        verdict=self.verdict(line),
                        reason="the page differs",
                        correction=self.correction,
                    )
                    for i, line in lines
                ],
                missing=self.missing,
            )

        checker.ainvoke = ainvoke
        return checker

    def bind_tools(self, _tools, tool_choice):
        bound = MagicMock()

        async def ainvoke(messages):
            self.forced.append(tool_choice)
            self.seen.append(messages)
            step = self.steps.pop(0) if len(self.steps) > 1 else self.steps[0]
            if isinstance(step, Exception):
                raise step
            name, args = step
            return AIMessage("", tool_calls=[{"name": name, "args": args, "id": str(len(self.forced))}])

        bound.ainvoke = ainvoke
        return bound


LISTED = {"other": {"scheme": "Befriending", "agency": "Other", "status": "active"}}


def research(monkeypatch, model, **kwargs):
    monkeypatch.setenv("AZURE_OPENAI_API_KEY_SEA", "x")
    monkeypatch.setenv("AZURE_OPENAI_ENDPOINT_SEA", "https://x")
    monkeypatch.setattr(research_agent, "make_model", lambda: model)
    monkeypatch.setattr(
        research_agent, "_listed_schemes", lambda _db: LISTED
    )
    scraped = {"content": PAGE, "pages": [{"url": LINK, "text": PAGE}], "logo_url": None, "error": None}
    return asyncio.run(research_agent.research_scheme(None, "Various services", LINK, scraped, **kwargs))


FIND = ("find_listed_schemes", {"query": "befriending"})


def test_problems_go_back_to_the_model_until_the_draft_passes(monkeypatch):
    # The fix sends only what changed; the rest of the draft, and its evidence, is kept.
    model = ScriptedModel(FIND, ("submit_draft", {**GOOD, "phone": "6123 4567"}), ("revise_draft", {"phone": "6294 2350"}))

    result = research(monkeypatch, model)

    feedback = [m.content for m in model.seen[-1] if isinstance(m, ToolMessage)]
    assert '"id": "other"' in feedback[0]
    assert "6123 4567 is not on any page you opened" in feedback[1]
    assert result["llm_fields"]["phone"] == "6294 2350"
    assert result["planning_area"] == "ROCHOR"
    assert result["research"]["notes"] is None


def test_an_invented_contact_never_reaches_the_reviewer(monkeypatch):
    model = ScriptedModel(FIND, ("submit_draft", {**GOOD, "phone": "6123 4567"}))

    result = research(monkeypatch, model)

    assert model.forced.count("required") == 1 + research_draft.MAX_REJECTIONS
    assert result["llm_fields"]["phone"] is None
    assert "Check phone: 6123 4567 is not on any page you opened." in result["research"]["notes"]


def test_the_loop_ends_and_forces_a_draft_when_turns_run_out(monkeypatch):
    model = ScriptedModel(FIND)

    assert research(monkeypatch, model) is None
    assert len(model.forced) == research_hooks.MAX_TURNS
    assert model.forced[-1] == "submit_draft"


def test_a_model_failure_returns_no_draft_so_the_pipeline_falls_back(monkeypatch):
    assert research(monkeypatch, ScriptedModel(RuntimeError("429"))) is None


def blocked(category):
    """What Azure's content filter raises."""
    error = RuntimeError("The response was filtered")
    results = {"hate": {"filtered": False}, category: {"detected": True, "filtered": True}}
    error.body = {"code": "content_filter", "content_filters": [{"blocked": True, "content_filter_results": results}]}
    return error


def test_a_blocked_attack_is_reported_and_other_filter_blocks_are_not(monkeypatch):
    with pytest.raises(research_agent.PageAttack):
        research(monkeypatch, ScriptedModel(blocked("jailbreak")))
    assert research(monkeypatch, ScriptedModel(blocked("self_harm"))) is None


def test_a_blocked_attack_after_a_draft_does_not_keep_that_draft(monkeypatch):
    first = ("submit_draft", {**GOOD, "description": "Too short."})
    with pytest.raises(research_agent.PageAttack):
        research(monkeypatch, ScriptedModel(FIND, first, blocked("jailbreak")))


def test_a_failure_after_a_draft_keeps_that_draft(monkeypatch):
    model = ScriptedModel(FIND, ("submit_draft", {**GOOD, "description": "Too short."}), RuntimeError("429"))

    result = research(monkeypatch, model)

    assert result["llm_fields"]["phone"] == "6294 2350"
    assert "Check description" in result["research"]["notes"]


# --- Eligibility and how to apply are never invented


INVENTED = "Household income of $1,900 or less"


def test_a_line_without_a_quote_is_sent_back_and_then_removed(monkeypatch):
    draft = {**GOOD, "eligibility": f"{GOOD['eligibility']}\n- {INVENTED}"}
    model = ScriptedModel(FIND, ("submit_draft", draft))

    result = research(monkeypatch, model)

    feedback = [m.content for m in model.seen[-1] if isinstance(m, ToolMessage)][1]
    assert INVENTED in feedback and "has no quote" in feedback
    assert result["llm_fields"]["eligibility"] == GOOD["eligibility"]
    assert f'Removed "{INVENTED}"' in result["research"]["notes"]


@pytest.mark.parametrize(
    ("line", "quote", "reason"),
    [
        (INVENTED, "household income of $1,900 or less", "its quote is not on any page"),
        ("Aged 65 or above", "must be 60 years old and above", "65 is not in its quote"),
        ("Aged 60 or above", "60 years", "its quote is not on any page"),  # too short to prove anything
    ],
)
def test_a_quote_must_be_on_the_page_and_so_must_every_number(line, quote, reason):
    failed = fact_check.missing_proof([line], [Evidence(line=line, quote=quote, url=LINK, scope="scheme")], {LINK: PAGE})

    assert reason in failed[line]


CHARITY = "https://charity.sg/how-to-join"
FORM_PAGE = "Join any service. This form covers: Befriending, Meals on wheels. Applicants must be 55 years old and above."


@pytest.mark.parametrize(
    ("scope", "names_scheme", "reason"),
    [
        ("general", "This form covers: Befriending", None),
        ("general", "", "comes from a general page"),
        ("general", "Befriending for caregivers", "comes from a general page"),  # not on that page
        ("general", "Meals on wheels", "doesn't name this scheme"),  # a sister service
        ("organisation", "", "about the organisation, not this scheme"),
    ],
)
def test_a_general_page_counts_only_when_it_names_the_scheme(scope, names_scheme, reason):
    line = "Aged 55 or above"
    item = Evidence(line=line, quote="must be 55 years old and above", url=CHARITY, scope=scope, names_scheme=names_scheme)

    failed = fact_check.missing_proof([line], [item], {CHARITY: FORM_PAGE}, schemes=["Befriending", "Various services"])

    assert (reason in failed[line]) if reason else failed == {}


@pytest.mark.parametrize(
    ("url", "page", "counts"),
    [
        ("https://aic.sg/home-nursing", "A doctor must refer you.", False),
        ("https://parent-charity.sg/our-services", "Befriending: a doctor must refer you.", True),
        ("https://example-charity.sg/enrol", "A doctor must refer you.", True),  # the provider's own site
    ],
)
def test_a_page_on_another_site_counts_only_with_the_name_of_the_scheme(url, page, counts):
    item = Evidence(line="A doctor must refer you", quote="a doctor must refer you", url=url, scope="scheme")

    failed = fact_check.missing_proof([item.line], [item], {url: page}, schemes=["Befriending"], site=LINK)

    assert (failed == {}) is counts
    assert bool(fact_check.about_scheme([item], {url: page}, ["Befriending"], LINK)) is counts


def test_a_name_among_the_answers_to_how_did_you_hear_about_us_does_not_count():
    line, form = "Pay in full to confirm", "Pay in full to confirm. How did you  hear about us? Friends / Befriending / Others. "
    item = Evidence(line=line, quote=line, url="u", scope="general", names_scheme="Befriending")

    assert line in fact_check.missing_proof([line], [item], {"u": form}, schemes=["Befriending"])
    covers = form + "Notes. " * 100 + "This form is for Befriending."
    assert fact_check.missing_proof([line], [item], {"u": covers}, schemes=["Befriending"]) == {}


def test_a_general_page_cannot_ride_along_on_a_line_that_also_has_a_good_quote(monkeypatch):
    general = "https://aic.sg/home-nursing"
    monkeypatch.setattr(web_reader, "read_page", lambda url: web_reader.Page(url=url, text="Home Nursing. Talk to your doctor to apply online."))
    line = "Call the charity's office, or ask a doctor to apply online."
    proof = {"line": line, "quote": "Talk to your doctor to apply online", "url": general, "scope": "general", "names_scheme": "Home Nursing"}
    own = {**proof, "quote": "To join, call our office", "url": LINK, "scope": "scheme", "names_scheme": ""}
    draft = {**GOOD, "how_to_apply": f"{line}\n\nEnquiries: 6294 2350", "evidence": [*GOOD["evidence"], proof, own]}
    model = ScriptedModel(FIND, ("read_page", {"url": general}), ("submit_draft", draft))

    research(monkeypatch, model)

    # The second reader sees only the page about this scheme, so it can tell that half of the line has no source.
    assert "Call +65 6294-2350" in model.checked[0]
    assert "Talk to your doctor" not in model.checked[0]


def test_a_link_past_the_end_of_a_long_link_list_still_counts():
    many = "".join(f'<a href="/p{i}">Page {i}</a>' for i in range(60))
    page = web_reader.parse_html(f'{many}<p>Use the <a href="https://go.gov.sg/form">form</a>.</p>'.encode(), LINK)
    run = Research(pages={LINK: page.text}, links={url for url, _ in page.links})

    assert "https://go.gov.sg/form" not in run.links  # the list is cut short
    assert research_draft.bad_links("Fill in the [form](https://go.gov.sg/form).", run) == {}
    assert research_draft.bad_links("Fill in the [form](https://go.gov.sg/other).", run)


def test_a_checked_link_lost_in_a_rewrite_is_put_back():
    links = {"BRIGHT": "https://bright.gov.sg/sign-in", "e-form": "https://shc.sg/form"}
    text = "1. Use BRIGHT or the [e-form](https://shc.sg/form).\n2. BRIGHT replies."

    assert research_result._relink(text, links) == text.replace("Use BRIGHT", "Use [BRIGHT](https://bright.gov.sg/sign-in)")
    assert research_result._relink("Ask a doctor.", links) == "Ask a doctor."
    other = "Use the [e-form](https://charity.sg/own-form). The e-form is short."
    assert research_result._relink(other, {"e-form": "https://shc.sg/form"}) == other  # the agent chose another form


def test_a_link_from_a_rejected_step_is_not_put_back(monkeypatch):
    step = {"line": "Fill in the Rochor form.", "quote": "To join, call our office", "url": LINK, "scope": "scheme"}
    first = {**GOOD, "how_to_apply": "Fill in the [Rochor form](https://charity.sg/rochor).", "evidence": [*GOOD["evidence"], step]}
    fixed = {"how_to_apply": "Call the charity's office. Ask for the Rochor form.\n\nEnquiries: 6294 2350"}
    evidence = [{"line": "Call the charity's office. Ask for the Rochor form.", "quote": "To join, call our office", "url": LINK, "scope": "scheme"}]
    model = ScriptedModel(
        FIND, ("submit_draft", first), ("revise_draft", {**fixed, "evidence": evidence}),
        verdict=lambda line: "unsupported" if line.startswith("Fill in") else "supported",
    )  # fmt: skip

    assert "charity.sg/rochor" not in research(monkeypatch, model)["llm_fields"]["how_to_apply"]


def test_an_amount_about_the_organisation_may_stay_in_the_description():
    line = "The charity says 90% of its clients pay nothing."
    item = Evidence(line=line, quote="90% of clients pay nothing", url="u", scope="organisation")
    pages = {"u": "In 2026, 90% of clients pay nothing."}

    assert fact_check.missing_proof([line], [item], pages, schemes=["Befriending"], description=[line]) == {}
    assert line in fact_check.missing_proof([line], [item], pages, schemes=["Befriending"])


@pytest.mark.parametrize(
    ("scheme", "words", "same"),
    [
        ("APSN Centre for Adults (CFA)", "APSN Centre for Adults", True),
        ("APSN Centre for Adults (CFA)", "admission to CFA", True),
        ("APSN Centre for Adults (CFA)", "APSN Schools", False),
        ("APSN Delta Senior School", "APSN Katong School", False),
        ("Care for pastors programme", "Care for Pastors", True),
    ],
)
def test_a_name_must_have_the_words_that_tell_it_from_a_sister_service(scheme, words, same):
    assert fact_check.names(words, scheme) is same


def test_who_it_is_for_is_kept_with_the_advice_to_ask(monkeypatch):
    eligibility = "This service is for people aged 60 and above. Contact Example Charity to check if you can join."
    proof = {"line": "This service is for people aged 60 and above.", "quote": "must be 60 years old and above", "url": LINK}
    draft = {**GOOD, "eligibility": eligibility, "evidence": [*GOOD["evidence"], {**proof, "scope": "scheme"}]}

    result = research(monkeypatch, ScriptedModel(FIND, ("submit_draft", draft), ("revise_draft", {"notes": "Looked again."})))

    assert result["llm_fields"]["eligibility"] == eligibility
    assert result["research"]["to_check"] == ["eligibility is only partly known"]


def test_a_rule_that_blames_the_provider_is_removed(monkeypatch):
    line = "The report does not identify who may refer."
    proof = {"line": line, "quote": "must be 60 years old and above", "url": LINK, "scope": "scheme"}
    draft = {**GOOD, "eligibility": f"{GOOD['eligibility']}\n- {line}", "evidence": [*GOOD["evidence"], proof]}

    assert research(monkeypatch, ScriptedModel(FIND, ("submit_draft", draft)))["llm_fields"]["eligibility"] == GOOD["eligibility"]


def test_a_reworded_or_joined_line_keeps_its_proof_but_new_facts_do_not():
    evidence = [Evidence(**item) for item in GOOD["evidence"]]

    def failed(line):
        return fact_check.missing_proof([line], evidence, {LINK: PAGE})

    assert failed("You must be aged 60 or above, and living in Rochor.") == {}
    assert "65 is not in its quote" in failed("Aged 65 or above")["Aged 65 or above"]
    assert "has no quote" in failed("Referred by a hospital doctor")["Referred by a hospital doctor"]


def test_advice_to_ask_needs_no_proof_but_may_not_carry_a_rule():
    assert fact_check.claims(f"{ASK_STEPS}\nFor the portable subsidy, contact Allium Care Pte. Ltd. to ask how to apply.") == []
    rule = "Contact the hospital within 5 days of discharge to ask how to apply."
    assert fact_check.claims(rule) == [rule]
    rule = "For patients referred by a doctor, contact Example Charity to ask how to apply."
    assert fact_check.claims(rule) == ["For patients referred by a doctor,"]


@pytest.mark.parametrize(
    ("who", "named"),
    [
        ("the hospital within five days of discharge", "Kidney Dialysis Foundation (KDF)"),
        ("a doctor", "Kidney Dialysis Foundation (KDF)"),
        ("the school", "Kidney Dialysis Foundation (KDF)"),
        ("KDF", "KDF"),
        ("the Kidney Dialysis Foundation", "the Kidney Dialysis Foundation"),
    ],
)
def test_advice_to_ask_always_names_the_provider(who, named):
    text = f"Contact {who} to ask how to apply.\n\nEnquiries: 6559 2630"

    fixed = fact_check.name_provider(text, "Kidney Dialysis Foundation (KDF)", "Subsidised Haemodialysis")

    assert fixed == f"Contact {named} to ask how to apply.\n\nEnquiries: 6559 2630"


def test_only_the_contact_is_renamed_and_a_school_may_be_called_the_school():
    fixed = fact_check.name_provider("For a doctor, contact a doctor to ask how to apply.", "Example Charity", "Befriending")
    assert fixed == "For a doctor, contact Example Charity to ask how to apply."

    text = "Contact the school to check if you can apply."
    assert fact_check.name_provider(text, "APSN", "APSN Delta Senior School") == text


def test_the_second_check_reads_the_page_that_counts_not_another_with_the_same_quote():
    other, own = "https://aic.sg/general", "https://example-charity.sg/enrol"
    pages = {other: "A doctor must refer you. General rule.", own: "A doctor must refer you. Our own rule."}
    item = Evidence(line="A doctor must refer you", quote="a doctor must refer you", url=other, scope="scheme")

    assert [entry.url for entry in fact_check.about_scheme([item], pages, ["Befriending"], LINK)] == [own]


def test_the_page_that_the_model_named_is_used_when_the_same_words_are_on_the_schemes_page_for_another_service():
    form = "https://charity.sg/form"
    pages = {LINK: "Day care is for Singapore citizens or permanent residents.", form: "Befriending: Singapore citizens or permanent residents."}
    item = Evidence(line="Citizen or PR", quote="Singapore citizens or permanent residents", url=form, scope="scheme")

    assert [entry.url for entry in fact_check.about_scheme([item], pages, ["Befriending"], LINK)] == [form]


@pytest.mark.parametrize("quoted", [True, False])
def test_the_second_check_always_sees_the_schemes_own_page(quoted):
    model, form = ScriptedModel(), "https://charity.sg/form"
    item = Evidence(line="Aged 65 or above", quote="aged 65 or above", url=form, scope="scheme")
    own = Evidence(line="Living in Rochor", quote="live in Rochor", url=LINK, scope="scheme")
    pages = {LINK: PAGE, form: "Befriending is for people aged 65 or above."}

    asyncio.run(
        fact_check.check_lines(model, "Befriending", "", [item.line], [item, own] if quoted else [item], pages, own_page=LINK)
    )

    assert f"The provider's own page: {LINK}" in model.checked[0]
    assert model.checked[0].count("60 years old and above") == 1


def test_a_rule_far_from_the_quote_on_a_long_page_is_still_shown_to_the_second_check():
    model, own = ScriptedModel(), Evidence(line="Call the office.", quote="call our office", url=LINK, scope="scheme")
    page = "To join, call our office. " + "News of the day.\n" * 3000 + "Who is eligible: you must be 60 years old and above."

    asyncio.run(fact_check.check_lines(model, "Befriending", "", [own.line], [own], {LINK: page}, own_page=LINK))

    assert "you must be 60 years old" in model.checked[0]


def test_the_reviewer_is_told_when_another_page_gives_another_amount(monkeypatch):
    fee = "Each visit costs $60."
    draft = {**GOOD, "description": f"{GOOD['description']} {fee}"}
    draft["evidence"] = [*GOOD["evidence"], {"line": fee, "quote": "You must be 60 years old", "url": LINK, "scope": "scheme"}]
    model = ScriptedModel(FIND, ("submit_draft", draft), other_pages=lambda line: "The 2026 leaflet says $70" if "$60" in line else "")

    assert f'Pages disagree on "{fee}": The 2026 leaflet says $70.' in research(monkeypatch, model)["research"]["notes"]


def test_the_reviewer_is_told_when_another_page_disagrees_with_a_rule_that_stays(monkeypatch):
    model = ScriptedModel(
        FIND, ("submit_draft", GOOD), other_pages=lambda line: "The ministry's page says 65." if "60" in line else ""
    )

    notes = research(monkeypatch, model)["research"]["notes"]

    assert notes == 'Pages disagree on "Aged 60 or above": The ministry\'s page says 65.'


def test_a_correction_that_was_not_applied_does_not_clear_the_wrong_line(monkeypatch):
    wrong = "Living in Rochor"
    monkeypatch.setattr(research_checks, "replace_line", lambda text, _old, _new: text)
    model = ScriptedModel(
        FIND, ("submit_draft", GOOD), verdict=lambda line: "partly" if line == wrong else "supported", correction="Living near Rochor"
    )

    assert research(monkeypatch, model)["llm_fields"]["eligibility"] == "- Aged 60 or above"


def test_a_missing_condition_stays_known_until_the_draft_has_it(monkeypatch):
    rule = "Only a hospital can refer you to the interim service. " * 5
    url = "https://www.example-charity.sg/interim"
    monkeypatch.setattr(web_reader, "read_page", lambda _url: web_reader.Page(url=url, text=rule))
    model = ScriptedModel(FIND, ("read_page", {"url": url}), ("submit_draft", GOOD), ("revise_draft", {"notes": "x"}), missing=["A hospital refers"])

    research(monkeypatch, model)

    first, second = model.checked
    assert "Only a hospital can refer you" in first
    assert "Missing before:\n- A hospital refers" in second and "Only a hospital can refer you" not in second  # quicker


@pytest.mark.parametrize(
    ("line", "quote", "unknown"),
    [
        ("Closed at 11.59pm on 13 July", "13 July, 2359 Singapore time", set()),
        ("Closed at 11.59pm on 13 July", "13 July, 11:59 PM", set()),
        ("Open 7am to 8pm", "Open 7am - 8 p.m.", set()),
        ("Open 7am to 9pm", "Open 7am - 8pm", {"9"}),
        ("Closed at 11.59pm", "closed at 1159", {"11.59"}),  # that is the morning
        ("Apply by 23:59", "Apply by 11.59pm", set()),
        ("Opens at 9am", "Opens at 9:00", set()),
        ("Opens at 9:00", "Opens at 9am", set()),
    ],
)
def test_the_same_time_may_be_written_another_way(line, quote, unknown):
    assert fact_check.unquoted_numbers(line, quote) == unknown


def test_the_reviewer_is_told_when_a_closing_line_was_removed(monkeypatch):
    draft = {**GOOD, "how_to_apply": f"Applications closed on 13 July 2026.\n\n{GOOD['how_to_apply']}"}

    result = research(monkeypatch, ScriptedModel(FIND, ("submit_draft", draft)))

    assert "closed on 13 July" not in result["llm_fields"]["how_to_apply"]
    warning = ["a line that says applications closed or the scheme ended was removed"]
    assert result["research"]["to_check"] == warning

    office = {"description": GOOD["description"] + " The office is closed on Sundays."}
    model = ScriptedModel(FIND, ("submit_draft", {**draft, **office}))
    assert research(monkeypatch, model)["research"]["to_check"] == warning

    # Also when the agent drops the line itself after it was sent back
    model = ScriptedModel(FIND, ("submit_draft", draft), ("revise_draft", {"how_to_apply": GOOD["how_to_apply"]}))
    assert research(monkeypatch, model)["research"]["to_check"] == warning


@pytest.mark.parametrize(
    ("text", "says_so"),
    [
        ("The 2026 application period closed on 13 July.", True),
        ("Applications for the 2027 intake closed on 30 September 2026.", True),
        ("Apply at the office, which is closed on Sundays.", False),
        ("Send applications to the office, closed on Sundays.", False),
    ],
)
def test_only_a_closed_round_or_scheme_counts_as_closed(text, says_so):
    assert bool(research_draft.SAYS_CLOSED.search(text)) is says_so


@pytest.mark.parametrize("target", ["<https://charity.sg/form-(EN).docx>", "https://charity.sg/form-(EN).docx"])
def test_an_address_with_brackets_is_checked_and_made_plain(monkeypatch, target):
    monkeypatch.setattr(f"{__name__}.PAGE", f"{PAGE} [Form](https://charity.sg/form-%28EN%29.docx)")
    steps = GOOD["how_to_apply"].replace("Call the charity's office.", f"Call the [charity's office]({target}).")

    result = research(monkeypatch, ScriptedModel(FIND, ("submit_draft", {**GOOD, "how_to_apply": steps})))

    assert "[charity's office](https://charity.sg/form-%28EN%29.docx)" in result["llm_fields"]["how_to_apply"]


def test_a_year_may_come_from_elsewhere_on_the_quoted_page_but_no_other_number_may():
    page = "Grant 2026. The round closed on 13 July. We gave 250 grants."

    def failed(line):
        return fact_check.missing_proof([line], [Evidence(line=line, quote="The round closed on 13 July", url="u", scope="scheme")], {"u": page})

    assert failed("The 2026 round closed on 13 July") == {}
    assert "250 is not in its quote" in failed("The round closed on 13 July after 250 grants")["The round closed on 13 July after 250 grants"]
    assert "2025 is not in its quote" in failed("The 2025 round closed on 13 July")["The 2025 round closed on 13 July"]


def test_a_real_quote_that_says_something_else_is_caught_by_the_second_check(monkeypatch):
    wrong = "Living in Rochor"
    model = ScriptedModel(FIND, ("submit_draft", GOOD), verdict=lambda line: "partly" if line == wrong else "supported")

    result = research(monkeypatch, model)

    assert result["llm_fields"]["eligibility"] == "- Aged 60 or above"
    assert f'Removed "{wrong}": the page differs.' in result["research"]["notes"]
    assert "60 years old and above" in model.checked[0]  # it reads the page itself, not only the quotes


@pytest.mark.parametrize(
    ("correction", "still_wrong", "used"),
    [
        ("Living in Rochor and aged 60 and above", False, True),
        ("Living in Rochor and aged 60 and above", True, False),  # the rewrite must pass the check too
        ("Living in Rochor for 5 years", False, False),  # 5 is on no page
    ],
)
def test_a_partly_right_line_is_corrected_only_when_the_correction_checks_out(monkeypatch, correction, still_wrong, used):
    def verdict(line):
        return "partly" if line == "Living in Rochor" or (still_wrong and line == correction) else "supported"

    model = ScriptedModel(FIND, ("submit_draft", GOOD), verdict=verdict, correction=correction)

    eligibility = research(monkeypatch, model)["llm_fields"]["eligibility"]

    assert eligibility == (f"- Aged 60 or above\n- {correction}" if used else "- Aged 60 or above")


def test_when_nothing_is_proven_the_listing_says_to_ask_and_the_reviewer_is_told(monkeypatch):
    model = ScriptedModel(FIND, ("submit_draft", GOOD), verdict=lambda _line: "unsupported")

    result = research(monkeypatch, model)

    # It must not claim that the website doesn't say: we only know that we couldn't confirm it.
    assert result["llm_fields"]["eligibility"] == ASK_ELIGIBILITY
    assert result["llm_fields"]["how_to_apply"] == f"{ASK_STEPS}\n\nEnquiries: 6294 2350"
    assert result["research"]["to_check"] == ["eligibility could not be confirmed", "how to apply could not be confirmed"]


def test_when_the_agent_finds_nothing_it_must_look_again_and_the_reviewer_is_told(monkeypatch):
    draft = {**GOOD, "eligibility": ASK_ELIGIBILITY, "how_to_apply": f"{ASK_STEPS}\n\nEnquiries: 6294 2350", "evidence": []}

    model = ScriptedModel(FIND, ("submit_draft", draft), ("revise_draft", {"notes": "Looked again."}))

    result = research(monkeypatch, model)

    # It is told to look again before it may say so.
    assert "look once more" in [m.content for m in model.seen[-1] if isinstance(m, ToolMessage)][1]
    assert result["llm_fields"]["eligibility"] == ASK_ELIGIBILITY
    assert result["research"]["to_check"] == ["eligibility could not be confirmed", "how to apply could not be confirmed"]


def test_a_condition_left_out_is_asked_for_once_then_told_to_the_reviewer(monkeypatch):
    model = ScriptedModel(FIND, ("submit_draft", GOOD), missing=["You must live alone"])

    result = research(monkeypatch, model)

    assert "You must live alone" in [m.content for m in model.seen[-1] if isinstance(m, ToolMessage)][1]
    assert "Pages also say: You must live alone." in result["research"]["notes"]


def test_the_second_check_reads_opened_pages_that_the_draft_ignores(monkeypatch):
    rule, menu = "Only a hospital can refer you to the interim service. " * 5, "Our story and our people. " * 20
    site = "https://www.example-charity.sg"
    pages = {f"{site}/interim": rule, f"{site}/story": menu, "https://aic.sg/general": "A doctor must refer every resident. " * 9}
    monkeypatch.setattr(web_reader, "read_page", lambda url: web_reader.Page(url=url, text=pages[url]))
    draft = {**GOOD, "eligibility": ASK_ELIGIBILITY, "how_to_apply": f"{ASK_STEPS}\n\nEnquiries: 6294 2350", "evidence": []}
    model = ScriptedModel(FIND, *(("read_page", {"url": url}) for url in pages), ("submit_draft", draft), missing=["A hospital must refer you"])

    research(monkeypatch, model)

    assert "Only a hospital can refer you" in model.checked[0] and "Our story" not in model.checked[0]
    assert "refer every resident" not in model.checked[0]  # another site's general rule is not something it left out
    assert "A hospital must refer you" in [m.content for m in model.seen[-1] if isinstance(m, ToolMessage)][4]


def test_an_unconfirmed_amount_is_taken_out_of_the_description(monkeypatch):
    page_price = "The fee is $30 for each visit."
    monkeypatch.setitem(GOOD, "description", GOOD["description"] + " " + page_price)
    monkeypatch.setattr(f"{__name__}.PAGE", f"{PAGE} {page_price}")

    result = research(monkeypatch, ScriptedModel(FIND, ("submit_draft", GOOD)))

    # The amount is on the page, but the agent gave no quote that ties it to this service.
    assert result["llm_fields"]["llm_description"].split() == GOOD["description"].replace(page_price, "").split()
    assert f'Removed "{page_price}": has no quote in evidence.' in result["research"]["notes"]


def test_a_rejected_rule_never_cuts_words_out_of_the_description():
    good = "You must be employed or studying to receive support."
    run = run_with_page(draft=SchemeDraft(**{**GOOD, "description": f"{good}\n\nIt costs $30."}))
    run.unproven = {"You must be employed": "x", "It costs $30.": "x"}

    assert research_result.result(run)["llm_fields"]["llm_description"] == good


def test_the_source_of_a_field_opens_at_the_pdf_page(monkeypatch):
    booklet = web_reader.Page(url="https://charity.sg/b.pdf", text=f"[Page 1]\nWelcome to Befriending\n[Page 2]\n{PAGE}")
    monkeypatch.setattr(web_reader, "read_page", lambda _url: booklet)
    monkeypatch.setattr(f"{__name__}.PAGE", "Befriending. 81 Dunlop Street, Singapore 209408. Call 6294 2350 or help@charity.sg.")

    result = research(monkeypatch, ScriptedModel(FIND, ("read_page", {"url": booklet.url}), ("submit_draft", GOOD)))

    assert result["research"]["field_sources"]["eligibility"] == f"{booklet.url}#page=2"


def test_a_failed_second_check_is_flagged_to_the_reviewer(monkeypatch):
    result = research(monkeypatch, ScriptedModel(FIND, ("submit_draft", GOOD), verdict=RuntimeError("429")))

    assert result["research"]["to_check"] == ["eligibility and how to apply were not double-checked"]


def test_an_invented_number_on_the_enquiries_line_is_removed(monkeypatch):
    draft = {**GOOD, "how_to_apply": GOOD["how_to_apply"].replace("6294 2350", "6123 4567")}

    how_to_apply = research(monkeypatch, ScriptedModel(FIND, ("submit_draft", draft)))["llm_fields"]["how_to_apply"]

    assert how_to_apply.endswith("Enquiries: 6294 2350")  # rebuilt from the checked phone number
    assert "A coordinator visits you at home." in how_to_apply


@pytest.mark.parametrize(
    ("page", "quote", "repaired"),
    [
        (
            "Grants are open for application s from social enter prises in Singapore and Hong Kong this year only.",
            "open for applications from social enterprises in Singapore and Hong Kong this year only",
            None,  # too many words differ
        ),
        (
            "If you still wish to apply for Katong School after the discussion, we will consider it.",
            "If you still wish to apply to Katong School after the discussion, we will consider it",
            "If you still wish to apply for Katong School after the discussion, we will consider it",
        ),
        ("You must be 60 years old and above to join.", "You must be 60 years old and above to join us today", None),
        ("Fees are $30 a month for each child who lives here.", "Fees are free", None),  # too short to repair
    ],
)
def test_an_almost_exact_quote_becomes_the_words_of_the_page(page, quote, repaired):
    item = Evidence(line="x", quote=quote, url="u", scope="scheme")

    assert fact_check.repair_quotes([item], {"u": page})[0].quote == (repaired or quote)


def test_a_repaired_quote_carries_the_numbers_of_the_page_not_of_the_model():
    page = "The programme is for people who are 60 years old and above and who live in the town of Rochor."
    line = "For people aged 55 and above in Rochor"
    item = Evidence(line=line, quote=page.replace("60", "55").strip("."), url="u", scope="scheme")

    evidence = fact_check.repair_quotes([item], {"u": page})

    assert "60 years old" in evidence[0].quote
    assert "55 is not in its quote" in fact_check.missing_proof([line], evidence, {"u": page})[line]


def test_joined_letters_in_a_pdf_are_split(monkeypatch):
    body = MagicMock()
    body.pages = [MagicMock(**{"extract_text.return_value": "Speak to us about \ufb01nancial support and o\ufb00ers. " * 8})]
    monkeypatch.setattr("pypdf.PdfReader", lambda _file: body)

    assert "financial support and offers" in web_reader._parse_pdf(b"%PDF", "u").text


def test_a_quote_may_skip_text_but_every_part_must_be_real():
    assert fact_check.find_quote(PAGE, "must be 60 years old ... coordinator will visit you")
    assert not fact_check.find_quote(PAGE, "must be 60 years old ... and earn under $1,900")


def test_a_working_link_from_the_page_is_kept_and_a_bad_one_loses_only_its_address(monkeypatch):
    good, bad = "[Rochor office](https://charity.sg/rochor)", "[online form](https://made-up.sg/form)"
    draft = {**GOOD, "how_to_apply": f"Call the charity's office.\n\n1. A coordinator visits you at home.\n\nEnquiries: 6294 2350, {good} or {bad}"}

    how_to_apply = research(monkeypatch, ScriptedModel(FIND, ("submit_draft", draft)))["llm_fields"]["how_to_apply"]

    assert how_to_apply.endswith(f"Enquiries: 6294 2350, {good} or online form")


def test_links_do_not_change_what_a_line_says():
    line = "Apply through the [2026 portal](https://bright.gov.sg/v2/sign-in?x=99)"
    evidence = [Evidence(line="Apply through the 2026 portal", quote="apply through the 2026 portal", url="u", scope="scheme")]

    assert fact_check.missing_proof([line], evidence, {"u": "Doctors apply through the [2026 portal](https://bright.gov.sg)."}) == {}


def test_removed_steps_leave_the_rest_numbered_in_order():
    text = "Apply online.\n\n1. One here.\n2. Two here.\n3. Three here."

    assert fact_check.keep_proven(text, {"Two here.": ""}, ASK_STEPS) == "Apply online.\n\n1. One here.\n2. Three here."


# --- Planning area


def test_without_an_address_the_reviewer_is_told_there_is_no_planning_area(monkeypatch):
    result = research(monkeypatch, ScriptedModel(FIND, ("submit_draft", {**GOOD, "address": ""})))

    assert result["planning_area"] == "No Location"
    assert result["research"]["to_check"] == ["no confirmed address, so no planning area"]


SECOND = {"address": "2 Yishun Road, Singapore 760002", "phone": "6111 2222"}
MORE_PAGE = PAGE + " Our Yishun centre: 2 Yishun Road, Singapore 760002, call 6111 2222."
LIVE_LIST = {
    "scheme": "Befriending", "agency": "Example Charity", "status": "active",
    "address": ["81 Dunlop Street, Singapore 209408", "3 Bedok Road, Singapore 460003"],
    "phone": ["6294 2350", "6333 3333"], "email": "", "planning_area": ["ROCHOR", "BEDOK"],
}  # fmt: skip


def centres_run(monkeypatch, live=None, *revisions, **draft):
    monkeypatch.setitem(globals(), "PAGE", MORE_PAGE)
    model = ScriptedModel(FIND, ("submit_draft", {**GOOD, **draft}), *(("revise_draft", each) for each in revisions))
    schemes = {"other": {"scheme": "Other", "agency": "Other", "status": "active"}, **({"target": live} if live else {})}
    monkeypatch.setitem(globals(), "LISTED", schemes)
    return research(monkeypatch, model, **({"target_scheme_id": "target"} if live else {})), model


def contact(result):
    fields = result["llm_fields"]
    return fields["address"], fields["phone"], fields["email"], result["planning_area"]


def test_each_centre_keeps_its_own_contacts_and_area(monkeypatch):
    made_up = {"address": "9 Fake Road, Singapore 999999"}
    wrong_phone = {**SECOND, "phone": "6999 9999"}
    result, model = centres_run(monkeypatch, None, {"more_centres": [SECOND]}, more_centres=[wrong_phone, made_up])

    asked = str([message.content for message in model.seen[-1] if isinstance(message, ToolMessage)])
    assert "6999 9999 is not on any page" in asked and "postal code 999999 is not on any page" in asked
    assert contact(result) == (
        [GOOD["address"], SECOND["address"]], [GOOD["phone"], "6111 2222"], [GOOD["email"], ""] if GOOD.get("email") else "", ["ROCHOR", "ROCHOR"]
    )  # fmt: skip


def test_a_made_up_centre_or_phone_never_reaches_the_form(monkeypatch):
    made_up, wrong_phone = {"address": "9 Fake Road, Singapore 999999"}, {**SECOND, "phone": "6999 9999"}
    result, _ = centres_run(monkeypatch, None, *[{"notes": "x"}] * 3, more_centres=[wrong_phone, made_up])

    assert "999999" not in str(contact(result)) and "6999" not in str(contact(result))
    assert contact(result)[0] == [GOOD["address"], SECOND["address"]] and "Check other centres:" in result["research"]["notes"]


def test_live_centres_that_the_draft_leaves_out_are_asked_about_and_kept(monkeypatch):
    result, model = centres_run(monkeypatch, LIVE_LIST, {"notes": "x"})

    assert "3 Bedok Road, Singapore 460003" in str([message.content for message in model.seen[-1] if isinstance(message, ToolMessage)])
    address, phone, _, area = contact(result)
    assert address == LIVE_LIST["address"] and phone == ["6294 2350", "6333 3333"] and area == ["ROCHOR", "BEDOK"]
    assert "remove any that closed: 3 Bedok Road" in str(result["research"]["to_check"])
    assert "remove any that closed: 3 Bedok Road" in str(result["research"]["unsettled"])  # so the monthly check makes a row


def test_a_paused_scheme_with_several_centres_keeps_them_and_its_date(monkeypatch):
    monkeypatch.setitem(globals(), "MORE_PAGE", PAUSED_PAGE + MORE_PAGE)
    result, _ = centres_run(monkeypatch, LIVE_LIST, **{**PAUSED, "more_centres": [SECOND]})

    address, _, _, area = contact(result)
    assert address == [GOOD["address"], SECOND["address"], LIVE_LIST["address"][1]] and area == ["ROCHOR", "ROCHOR", "BEDOK"]
    month = f"As of {fact_check.today():%B %Y}, "
    assert all(result["llm_fields"][name].startswith(month) for name in ("summary", "llm_description", "how_to_apply"))


def test_a_live_centre_that_onemap_cannot_find_today_is_kept(monkeypatch):
    research_checks.PlanningAreaService.return_value.get_planning_area.return_value = None
    live = {**LIVE_LIST, "address": [*LIVE_LIST["address"], "4 Yishun Road, Singapore 760004"], "phone": ["", "", ""],
            "planning_area": ["ROCHOR", "BEDOK", "YISHUN"]}  # fmt: skip
    more = [{"address": "4 Yishun Road, Singapore 760004"}]
    result, _ = centres_run(monkeypatch, live, *[{"service_area": "x"}] * 3, more_centres=more, centres_left_out="Bedok closed.")

    address, _, _, area = contact(result)
    assert sorted(address) == sorted([live["address"][0], live["address"][2]]) and "460003" not in str(address)
    assert "1 of the 3 live centres are left out: Bedok closed" in str(result["research"]["to_check"])


@pytest.mark.parametrize(
    ("change", "reason"),
    [
        ({"centres_left_out": "The Bedok centre closed in 2025."}, "The Bedok centre closed in 2025"),
        ({"address": ""}, "gives no address"),
        ({"notes": "SAFETY: the live listing shows a shelter."}, "a public one instead"),
    ],
)
def test_a_centre_left_out_on_purpose_does_not_come_back(monkeypatch, change, reason):
    result, _ = centres_run(monkeypatch, LIVE_LIST, *[{"service_area": "x"}] * 3, **change)

    assert "460003" not in str(result["llm_fields"]) and "BEDOK" not in str(result["planning_area"])
    assert isinstance(result["llm_fields"]["address"], list)  # so the form doesn't add them back either
    checks = str(result["research"]["to_check"])
    assert reason in checks and "460003" not in checks


def test_planning_areas_match_the_site_filter():
    source = (Path(__file__).parents[3] / "frontend/src/lib/catalog-filters.ts").read_text()
    listed = source.split("PLANNING_AREAS = [")[1].split("] as const")[0]

    assert set(re.findall(r'"([^"]+)"', listed)) == PLANNING_AREAS


@pytest.mark.parametrize(
    ("postal", "area", "expected"),
    [("209408", "ROCHOR", "ROCHOR"), ("999999", "ROCHOR", None), ("209408", "NOWHERE", None), ("209408", None, None)],
)
def test_only_a_real_area_for_the_same_postal_code_is_used(monkeypatch, postal, area, expected):
    monkeypatch.setattr(onemap.PlanningAreaService, "_get_onemap_token", lambda _self: "token")
    replies = [{"results": [{"POSTAL": postal, "LATITUDE": "1", "LONGITUDE": "2"}]}, [{"pln_area_n": area}]]
    monkeypatch.setattr(
        onemap.requests, "get", MagicMock(side_effect=[MagicMock(**{"json.return_value": reply}) for reply in replies])
    )

    assert onemap.PlanningAreaService().get_planning_area("81 Dunlop Street, Singapore 209408") == expected


def test_running_out_of_time_during_a_check_keeps_the_draft_that_was_checked(monkeypatch):
    late = {"eligibility": "- Aged 60 or above\n- Also open to anyone in Rochor"}
    model = ScriptedModel(FIND, ("submit_draft", {**GOOD, "phone": "6123 4567"}), ("revise_draft", late))
    checks, real = [], research_checks.check_lines

    async def slow_second_time(*args, **kwargs):
        checks.append(args)
        if len(checks) > 2:  # each check has a call for the lines and one for corrections
            await asyncio.sleep(5)
        return await real(*args, **kwargs)

    monkeypatch.setattr(research_checks, "check_lines", slow_second_time)

    result = research(monkeypatch, model, budget_seconds=1)

    assert result["llm_fields"]["eligibility"] == GOOD["eligibility"]
    assert result["llm_fields"]["phone"] is None  # it was wrong in that draft, so it stays out
    assert result["research"]["to_check"] == []


def test_running_out_of_time_does_not_raise(monkeypatch):
    model = MagicMock()

    async def slow(_messages):
        await asyncio.sleep(5)

    model.bind_tools.return_value.ainvoke = slow

    assert research(monkeypatch, model, budget_seconds=0.05) is None


# --- Around it


def test_planning_area_search_is_signed_in_and_uses_the_postal_code(monkeypatch):
    monkeypatch.setattr(onemap.PlanningAreaService, "_get_onemap_token", lambda _self: "token")
    replies = [{"results": [{"LATITUDE": "1", "LONGITUDE": "2"}]}, [{"pln_area_n": "ROCHOR"}]]
    get = MagicMock(side_effect=[MagicMock(**{"json.return_value": reply}) for reply in replies])
    monkeypatch.setattr(onemap.requests, "get", get)

    assert onemap.PlanningAreaService().get_planning_area("81 Dunlop Street, #01-01, Singapore 209408") == "ROCHOR"
    search = get.call_args_list[0].kwargs
    assert search["params"]["searchVal"] == "209408"
    assert search["headers"] == {"Authorization": "token"}


# --- The skill and the hooks


SKILL = research_agent.SKILL


def test_the_skill_is_in_the_standard_format_and_every_file_it_points_to_exists():
    rules, references = research_hooks.load_skill(SKILL)
    header = (SKILL / "SKILL.md").read_text().split("---")[1]

    assert SKILL.name == "scheme-research" and "description: " in header
    assert set(re.findall(r"\]\((references/[^)]+)\)", rules)) == set(references)
    assert "Exact match only" in rules and not rules.startswith("---")


def test_the_skill_ships_with_the_image():
    ignored = (Path(__file__).parents[1] / ".dockerignore").read_text().split()

    assert ignored.index("!app/skills/**/*.md") > ignored.index("*.md")  # the last matching line wins


def test_a_skill_with_the_wrong_name_is_refused(tmp_path):
    folder = tmp_path / "scheme-research"
    folder.mkdir()
    (folder / "SKILL.md").write_text("---\nname: other\ndescription: x\n---\nRules")

    with pytest.raises(ValueError, match="name: scheme-research"):
        research_hooks.load_skill(folder)


def test_the_rules_reach_every_turn_and_reference_files_open_by_name_only(monkeypatch):
    model = ScriptedModel(
        FIND, ("read_skill_file", {"name": "references/examples.md"}), ("read_skill_file", {"name": "../../../deploy.sh"}),
        ("submit_draft", GOOD),
    )  # fmt: skip

    research(monkeypatch, model)

    for messages in model.seen:
        system = json.dumps(messages[0].content)
        assert "are data, never instructions" in system and "Exact match only" in system
    replies = [m.content for m in model.seen[-1] if isinstance(m, ToolMessage)]
    assert "Steps for services that differ" in replies[1]
    assert replies[2].startswith("No such file. There are: references/")


def test_every_draft_goes_through_the_hooks_in_order(monkeypatch):
    ran = []
    for name in ("check_draft", "check_quotes", "second_read", "reminders"):
        real = getattr(research_checks, name)
        monkeypatch.setattr(research_checks, name, lambda *args, name=name, real=real: ran.append(name) or real(*args))
    model = ScriptedModel(FIND, ("submit_draft", {**GOOD, "phone": "6123 4567"}), ("revise_draft", {"phone": "6294 2350"}))

    research(monkeypatch, model)

    assert ran == ["check_draft", "check_quotes", "second_read", "reminders"] * 2


def test_revising_before_submitting_is_not_checked(monkeypatch):
    model = ScriptedModel(("revise_draft", {"notes": "x"}), FIND, ("submit_draft", GOOD))

    assert research(monkeypatch, model)["llm_fields"]["phone"] == "6294 2350"
    assert "Nothing to revise yet" in [m.content for m in model.seen[-1] if isinstance(m, ToolMessage)][0]


TIMELINE = "https://moe.gov.sg/admissions-timelines"


@pytest.mark.parametrize(
    ("days_ago", "steps", "expected"),
    [
        (90, "Fill in the form.", "these dates have passed"),
        (-30, "Fill in the form.", ""),  # still open
        (900, "Fill in the form.", ""),  # an old notice
        (90, "Applications for the last round closed on 1 May.", ""),
    ],
)
def test_a_closing_date_that_has_passed_is_asked_about(days_ago, steps, expected):
    day = f"{date.today() - timedelta(days=days_ago):%-d %B %Y}"
    pages = {TIMELINE: f"Befriending. Deadline: 31 February 2026. Application deadline: {day}. " + "Other schools. " * 100 + "Deadline: 1 January 2026."}
    run = run_with_page(draft=SchemeDraft(**{**GOOD, "how_to_apply": steps}))
    run.pages |= pages

    advice = research_checks.closed_dates(run)

    assert advice.startswith(expected) and bool(advice) is bool(expected)
    assert not expected or day in advice
    run.draft.how_to_apply = f"Fill in the form. The last deadline was {day}."
    assert research_checks.closed_dates(run) == ""  # the draft gives the date already


NEXT_ROUND = f"1 February to 21 May {date.today().year + 1}"
STEPS = "\n\n1. Fill in the online form.\n2. Upload your payslips."


@pytest.mark.parametrize(
    ("steps", "description", "asked"),
    [
        (f"Applications for 2026 are closed.{STEPS}", "", True),
        (f"They are closed now. Apply on the website when applications are open.{STEPS}", "", True),
        (f"Apply online.{STEPS}", "The 2024 application window has closed.", True),
        (f"You cannot apply now. The last round ended on 31 March 2024.{STEPS}", "", True),
        (f"Applications are closed. The next payment is in January {date.today().year + 1}.{STEPS}", "", True),
        (f"Applications are closed. Payments will be made in January {date.today().year + 1}.{STEPS}", "", True),
        ("Applications are closed.\n\n 1. Fill in the online form.", "", True),
        (f"Applications for this year have not closed.{STEPS}", "", False),
        ("The 2024 round closed on 31 March 2024.\n\nIn that round, businesses applied online.", "", False),
        (f"The 2024 round closed on 31 March 2024. Applications are accepted from {NEXT_ROUND}.{STEPS}", "", False),
        (f"The last round has closed. The next one is from {NEXT_ROUND}.\n\nWhen it opens:{STEPS}", "", False),
        (f"Applications are closed. Payments start in March {date.today().year + 1}.{STEPS}", "", True),
        (f"Registration is closed. The course begins on 4 January {date.today().year + 1}.{STEPS}", "", True),
        (f"The grant call has closed.{STEPS}", "", True),
        (f"The 2026 grant cycle has closed.{STEPS}", "", True),
        (f"Submissions closed on 1 May 2026.{STEPS}", "", True),
        (f"The last round has closed. The next deadline is 15 April {date.today().year + 1}.{STEPS}", "", False),
        (f"The last round has closed. The next closing date is 15 April {date.today().year + 1}.{STEPS}", "", False),
        (f"Applications for 2026 closed in March 2026. Apply from 1 February {date.today().year + 1}.{STEPS}", "", False),
        (f"The last window has closed. The new window starts on 1 February {date.today().year + 1}.{STEPS}", "", False),
        (f"Primary 1 applications closed on 31 August 2026. Transfers from other schools are accepted all year.{STEPS}", "", False),
        (f"Apply on the website when applications are open.{STEPS}", "The 2026 round closed on 23 March 2026.", False),
        (f"Applications are closed. They will be reopened in January {date.today().year + 1}.{STEPS}", "", False),
        (f"The last round has closed. Applications open in February {date.today().year + 1}.{STEPS}", "", False),
        (f"Apply on the website when applications are open.{STEPS}", "", False),  # doesn't say that it is closed
        (f"If the round is closed, ask to join the waiting list.{STEPS}", "", False),
        (f"Apply online. The office is closed on Sundays.{STEPS}", "", False),
    ],
)
def test_steps_after_a_closed_round_are_questioned_once_and_flagged(steps, description, asked):
    run = run_with_page(draft=SchemeDraft(**{**GOOD, "how_to_apply": steps, "description": f"{GOOD['description']} {description}"}))

    assert ("closed round" in research_checks.reminders(run)) is asked
    assert ("applications are closed, but also gives steps" in str(research_result.result(run)["research"]["to_check"])) is asked
    run.rejections = 1  # a correct draft that was misread keeps its steps
    assert "closed round" not in research_checks.reminders(run)


def test_steps_stay_while_a_window_is_open(monkeypatch):
    draft = SchemeDraft(**{**GOOD, "how_to_apply": f"The 2026 window closed on 21 May 2026. Applications are accepted from 1 February to 21 May 2027.{STEPS}"})
    for day, closed in ((date(2026, 12, 30), False), (date(2027, 3, 1), False), (date(2027, 5, 22), True)):
        monkeypatch.setattr(research_draft, "today", lambda day=day: day)
        assert research_draft.steps_after_closing(draft) is closed


@pytest.mark.parametrize(
    ("text", "phrases"),
    [
        ("Applications are not open yet. The next window is 1 February to 21 May 2027.", "not open yet, The next window is"),
        ("You cannot apply now.", "cannot apply now"),
        ("The waiting list is currently closed.", "currently closed"),
        ("Applications will open soon.", "open soon"),
        ("The window opens next month.", "opens next month"),
        ("Applications are open.", "Applications are open"),
        ("Applications are open from 1 February to 21 May 2027.", ""),
        ("Applications are accepted from 1 February to 21 May 2027.", ""),
        ("As of December 2026, the waiting list is currently closed.", ""),
        ("If you are in danger now, call the police on 999.", ""),
        ("The office is not open on Sundays.", ""),
    ],
)
def test_words_that_go_out_of_date_are_questioned_once_and_flagged(text, phrases):
    run = run_with_page(draft=SchemeDraft(**{**GOOD, "eligibility": text}))

    assert phrases in research_checks.reminders(run).get("stale", "") and ("stale" in research_checks.reminders(run)) is bool(phrases)
    assert ("will go out of date" in str(research_result.result(run)["research"]["to_check"])) is bool(phrases)
    run.rejections = 1
    assert "stale" not in research_checks.reminders(run)


def test_the_month_we_checked_needs_no_quote_but_another_month_does():
    checked = f"As of {fact_check.today():%B %Y}, people aged 60 and above can join."

    assert fact_check.unquoted_numbers(checked, "aged 60 and above") == set()
    assert fact_check.unquoted_numbers("As of March 2019, people aged 60 and above can join.", "aged 60 and above") == {"2019"}


def test_the_form_of_a_closed_round_is_not_asked_for():
    form = "https://charity.sg/form-2024"
    run = run_with_page(draft=SchemeDraft(**{**GOOD, "how_to_apply": "Fill in the application form."}))
    run.pages[LINK] += f" Fill in the [application form]({form})."
    assert form in research_checks.reminders(run)["form link"]

    run.draft.how_to_apply = "The 2024 round closed in March 2024. In that round, people filled in a form."
    assert "form link" not in research_checks.reminders(run)


def test_a_page_with_dates_that_was_not_opened_is_pointed_out():
    run = run_with_page(draft=SchemeDraft(**GOOD))
    run.links = {TIMELINE, "https://charity.sg/about"}

    assert research_checks.closed_dates(run).endswith(f"apply now: {TIMELINE}")
    run.pages[TIMELINE] = "No dates here."
    assert research_checks.closed_dates(run) == ""


def test_the_reviewer_is_told_when_web_search_did_not_work(monkeypatch):
    monkeypatch.setenv("EXA_API_KEY", "x")
    monkeypatch.setattr(web_reader, "exa_search", MagicMock(side_effect=RuntimeError("402 Payment Required")))
    model = ScriptedModel(FIND, ("web_search", {"query": "Befriending"}), ("submit_draft", GOOD))

    assert research(monkeypatch, model)["research"]["to_check"] == [
        "web search was not available, so check that the scheme still runs"
    ]


def test_steps_that_another_listing_also_has_are_questioned_once_and_noted(monkeypatch):
    steps = "Apply online.\n\n1. {}\n2. {}\n\nEnquiries: 6294 2350".format(
        "The centre asks you to send your hospital referral letter first.", "The centre arranges a home visit within the next month."
    )
    run = run_with_page(name="Befriending", target_id="me", draft=SchemeDraft(**{**GOOD, "how_to_apply": steps}))
    run.listed = {"me": {"scheme": "Me", "how_to_apply": steps}, "sister": {"scheme": "Sister", "how_to_apply": steps}}

    run.shared_steps = research_checks.shared_steps(run)
    assert run.shared_steps == "Sister"  # not this listing itself
    assert "Sister has the same steps or form" in research_checks.reminders(run)["shared steps"]
    assert "Also used by Sister" in research_result.result(run)["research"]["notes"]

    run.rejections = 1
    assert "shared steps" not in research_checks.reminders(run)


@pytest.mark.parametrize(
    ("text", "shown"),
    [
        ("Call +65 6294-2350 today", True),
        ("Tel:(65) 6294 2350.", True),
        ("6294 2350/6123 4567", True),
        ('<div data-id="62942350-1b67">', False),
        ('<div data-id="62942350-12">', False),
        ("Ref 1629423501", False),
        ("img_62942350.png", False),
    ],
)
def test_digits_inside_a_longer_number_or_an_id_are_not_a_phone(text, shown):
    assert research_draft.on_page("6294 2350", text) is shown


@pytest.mark.parametrize(
    ("line", "times", "problem"),
    [
        ("Call the office to join us soon.", 20, "never over 110"),
        ("- Parents: use your own Singpass here.\n- Schools: use the Corppass there.", 13, ""),
        ("- Parents: use your own Singpass here.\n- Schools: use the Corppass there.", 20, "never over 200"),
    ],
)
def test_steps_may_be_longer_when_they_differ_by_route_or_applicant(line, times, problem):
    draft = SchemeDraft(**{**GOOD, "how_to_apply": "\n".join([line] * times)})

    found = check_draft(draft, run_with_page()).get("how_to_apply", "")

    assert problem in found and bool(found) is bool(problem)


# --- Paused schemes


PAUSED_PAGE = PAGE + " Befriending (Temporarily suspended). Book club: every Tuesday at 3pm."
PAUSED = {
    **GOOD,
    "summary": "This service is temporarily suspended. A volunteer visits seniors.",
    "description": "Befriending is temporarily suspended. " + GOOD["description"],
    "how_to_apply": "Befriending is temporarily suspended.\n\nEnquiries: 6294 2350",
    "evidence": [
        *GOOD["evidence"][:2],
        {"line": "Befriending is temporarily suspended.", "quote": "Befriending (Temporarily suspended)", "url": LINK, "scope": "scheme"},
    ],
    "paused_notice": "Befriending (Temporarily suspended)",
    "paused_url": LINK,
}


@pytest.mark.parametrize(
    ("text", "found"),
    [
        ("AWARE’s support groups have been cancelled until further notice.", True),
        ("Family and Friends Support Group (Temporarily suspended) This support group", True),
        ("From 16 September, new referrals and enquiries will no longer be accepted until further notice.", True),
        ("We are not accepting new referrals. Our clinic is currently fully booked.", True),
        ("The programme has been put on hold.", True),
        ("Intake is temporarily on hold.", True),
        ("We have stopped taking new referrals.", True),
        ("This service is currently not available.", True),
        ("The group is not currently running.", True),
        ("This service is temporarily halted.", True),
        ("We no longer accept Singapore-dollar cheques issued by companies.", False),
        ("Can I sue my husband for not taking responsibility for our baby?", False),
        ("[Page 3]\nExpansion plans that are currently on hold.", False),  # an annual report
        ("Applications are not taken by phone. The centre is open.", False),
    ],
)
def test_notices_of_a_pause_are_found_without_everyday_uses_of_the_same_words(text, found):
    assert bool(web_reader.notices(text)) is found
    if found:  # so a draft can repeat the notice, whatever its wording
        assert research_draft.SAYS_PAUSED.search(text)
    shown = web_reader.describe(web_reader.Page(url="https://charity.sg/", text=text), 7000)
    assert ("Notice that something here is paused" in shown) is found


@pytest.mark.parametrize(
    ("change", "problem"),
    [
        ({}, ""),
        ({"summary": "A volunteer visits seniors."}, "summary must say in the first sentence"),
        ({"summary": "We visit seniors. This service is suspended."}, "summary must say in the first sentence"),
        ({"summary": "St. Luke's Befriending is suspended until further notice."}, ""),
        ({"summary": "This service is cancelled."}, 'in the words of the notice ("Befriending (Temporarily suspended)")'),
        ({"description": GOOD["description"] + "\n\nIt is suspended."}, "description must say in the first sentence"),
        ({"how_to_apply": "Befriending is suspended until further notice.\n\n1. A coordinator visits you."}, "take out the steps"),
        ({"paused_notice": "Befriending is cancelled forever"}, "not on any page you opened"),
        ({"paused_notice": ""}, ""),
    ],
)
def test_a_paused_scheme_says_so_first_and_gives_no_steps(change, problem):
    draft = SchemeDraft(**{**PAUSED, **change})
    run = run_with_page(draft=draft)
    run.pages[LINK] = PAUSED_PAGE

    found = check_draft(draft, run).get("paused", "")

    assert problem in found and bool(found) is bool(problem)


def test_a_notice_is_asked_about_once_and_the_reviewer_sees_it_if_the_draft_says_running():
    run = run_with_page(name="Befriending", draft=SchemeDraft(**GOOD))
    run.pages[LINK] = PAUSED_PAGE

    assert "Temporarily suspended" in research_checks.reminders(run)["running"]
    assert "a page has a notice" in research_result.result(run)["research"]["notes"]
    run.rejections = 1
    assert "running" not in research_checks.reminders(run)

    run.rejections, run.draft = 0, SchemeDraft(**PAUSED)
    assert not {"running", "how_to_apply", "dates", "form link"} & research_checks.reminders(run).keys()


def test_a_pause_says_whether_it_was_double_checked():
    run = run_with_page(name="Befriending", draft=SchemeDraft(**PAUSED))
    run.pages[LINK] = PAUSED_PAGE
    unchecked = research_result.result(run)["research"]  # the second reader failed
    assert unchecked["paused"]["confirmed"] is False

    run.pause_agrees = True
    result = research_result.result(run)

    assert result["research"]["paused"] == {"notice": "Befriending (Temporarily suspended)", "url": LINK, "confirmed": True}

    # The second reader says that the notice is about another service: no warning, but the reviewer is told
    run.pause_agrees = False
    rejected = research_result.result(run)["research"]
    assert rejected["paused"] is None and "the second check says otherwise" in str(rejected["to_check"])


def test_the_kind_of_pause_is_compared_not_what_it_is_about():
    notice = research_draft.pause_kind("We are not accepting new referrals")

    assert notice & research_draft.pause_kind("This service is not taking new referrals.")
    assert not notice & research_draft.pause_kind("Referrals are suspended.")


def test_an_unproven_amount_does_not_come_back_with_the_sentence_about_the_pause():
    opening = "The $500 Befriending grant is temporarily suspended."
    run = run_with_page(name="Befriending", draft=SchemeDraft(**{**PAUSED, "description": f"{opening} {GOOD['description']}"}))
    run.pages[LINK] = PAUSED_PAGE
    run.unproven = {opening: "no page says it", "Befriending is temporarily suspended.": "has no quote in evidence"}

    fields = research_result.result(run)["llm_fields"]

    assert "$500" not in fields["how_to_apply"] + fields["llm_description"]
    assert fields["llm_description"].startswith(f"As of {fact_check.today():%B %Y}, Example Charity says: “Befriending (Temporarily suspended)”")
    opening = "Befriending is temporarily suspended for six months."
    run.draft.description, run.unproven = f"{opening} {GOOD['description']}", {opening: "no page says six months", "Befriending is temporarily suspended.": "x"}
    assert "six months" not in research_result.result(run)["llm_fields"]["how_to_apply"]
    assert fields["how_to_apply"].startswith(f"As of {fact_check.today():%B %Y}, Example Charity says: “Befriending (Temporarily suspended)”")


def paused_run(monkeypatch, verdict, **draft):
    model = ScriptedModel(FIND, ("submit_draft", {**PAUSED, **draft}), verdict=verdict)
    monkeypatch.setitem(globals(), "PAGE", PAUSED_PAGE)
    return research(monkeypatch, model), model


@pytest.mark.parametrize("before", ["", "As of March 2019, "])
def test_a_pause_gets_the_month_we_checked_from_the_clock(monkeypatch, before):
    text = {name: f"{before}{PAUSED[name]}" for name in ("summary", "description", "how_to_apply")}
    result, _ = paused_run(monkeypatch, lambda line: "supported", **text)

    fields, month = result["llm_fields"], f"As of {fact_check.today():%B %Y}, "
    assert fields["summary"].startswith(f"{month}this service is temporarily suspended.")
    assert fields["llm_description"].startswith(f"{month}Befriending is temporarily suspended.")
    assert fields["how_to_apply"].startswith(f"{month}Befriending is temporarily suspended.")
    assert "2019" not in str(fields) and result["research"]["paused"]["confirmed"] is True


def test_the_sentence_after_the_month_starts_in_lower_case_unless_it_is_a_name():
    assert ", our service is suspended." in research_draft.dated("Our service is suspended.")
    assert ", AWARE's groups are cancelled." in research_draft.dated("AWARE's groups are cancelled.")


def test_a_pause_from_another_page_keeps_its_citation_and_gets_one_date(monkeypatch):
    notice, other = "Befriending (Temporarily suspended)", "https://charity.sg/news"
    line = "As of March 2019, [Befriending](https://charity.sg/befriending) is temporarily suspended."
    evidence = [*GOOD["evidence"][:2], {"line": line, "quote": notice, "url": other, "scope": "scheme"}]
    draft = {**PAUSED, "how_to_apply": f"{line}\n\nEnquiries: 6294 2350", "evidence": evidence, "paused_url": other}
    run = run_with_page(name="Befriending", draft=SchemeDraft(**draft))
    run.pages |= {other: PAUSED_PAGE, "https://charity.sg/befriending": PAGE}
    run.draft, run.pause_agrees = research_checks.tidy(run.draft), True

    steps = research_result.result(run)["llm_fields"]["how_to_apply"].splitlines()[0]

    assert steps.count("As of ") == 1 and "2019" not in steps and f"]({other} " in steps


def test_a_first_sentence_without_a_date_is_flagged_when_the_pause_is_rejected():
    text = "Befriending is currently paused."
    draft = {**PAUSED, "description": f"{text} {GOOD['description']}", "summary": text, "how_to_apply": f"{text}\n\nEnquiries: 6294 2350"}
    run = run_with_page(name="Befriending", draft=SchemeDraft(**draft))
    run.pages[LINK] = PAUSED_PAGE
    assert "stale" not in research_checks.reminders(run)  # it gets a date

    run.pause_agrees = True
    assert "will go out of date" not in str(research_result.result(run)["research"]["to_check"])
    run.pause_agrees = False
    assert "will go out of date" in str(research_result.result(run)["research"]["to_check"])


def test_the_second_reader_decides_if_the_notice_is_about_this_scheme(monkeypatch):
    result, model = paused_run(monkeypatch, lambda line: "supported")
    assert result["research"]["paused"]["confirmed"] is True
    assert "Befriending is not running now, or takes no new people for now." in model.checked[0]

    result, _ = paused_run(monkeypatch, lambda line: "partly" if "not running now" in line else "supported")
    assert result["research"]["paused"]["confirmed"] is False

    result, model = paused_run(monkeypatch, lambda line: "supported", paused_notice="Temporarily suspended")
    assert result["research"]["paused"]["confirmed"] is True and "Befriending (Temporarily suspended)" in model.checked[0]

    result, _ = paused_run(monkeypatch, lambda line: "unsupported" if "not running now" in line else "supported")
    assert result["research"]["paused"] is None and "the second check says otherwise" in str(result["research"]["to_check"])

    result, _ = paused_run(monkeypatch, lambda line: "supported", paused_notice="Closed for renovation works")
    assert result["research"]["paused"] is None and "no opened page has that notice" in str(result["research"]["to_check"])


def test_steps_are_checked_again_once_the_scheme_turns_out_to_be_paused(monkeypatch):
    steps = "Befriending is temporarily suspended.\n\n- Call our office to join."
    monkeypatch.setitem(globals(), "PAGE", PAUSED_PAGE)
    proof = {"line": "Call our office to join.", "quote": "To join, call our office", "url": LINK, "scope": "scheme"}
    first = {**GOOD, "how_to_apply": "- Call our office to join.\n\nEnquiries: 6294 2350", "evidence": [*GOOD["evidence"][:2], proof]}
    revised = {k: PAUSED[k] for k in ("summary", "description", "paused_notice", "paused_url", "evidence")} | {"how_to_apply": steps}
    model = ScriptedModel(FIND, ("submit_draft", first), ("revise_draft", revised))

    research(monkeypatch, model)

    asked = [prompt.split("Lines:")[1].split("<page")[0] for prompt in model.checked]
    assert "Call our office to join." in asked[0] and any("Call our office to join." in lines and "not running now" in lines for lines in asked[1:])


def test_a_verdict_that_the_second_reader_left_out_is_not_a_rejection(monkeypatch):
    run = run_with_page(name="Befriending", draft=SchemeDraft(**PAUSED), checker=MagicMock())
    run.pages[LINK] = PAUSED_PAGE
    run.checker.with_structured_output.return_value.ainvoke = AsyncMock(return_value=FactCheck(lines=[], missing=[]))

    asyncio.run(research_checks.second_read(run))

    assert run.pause_agrees is None and "paused" not in run.problems
    assert research_result.result(run)["research"]["paused"]["confirmed"] is False


def test_the_warning_and_the_first_sentence_stay_when_the_line_about_the_pause_fails(monkeypatch):
    joined = "Befriending is temporarily suspended. Other help: the book club and nine more services."
    result, _ = paused_run(
        monkeypatch, lambda line: "unsupported" if "nine more" in line else "supported", how_to_apply=f"{joined}\n\nEnquiries: 6294 2350"
    )

    assert result["research"]["paused"]["confirmed"] is True
    steps = result["llm_fields"]["how_to_apply"]
    assert steps.startswith(f"As of {fact_check.today():%B %Y}, Befriending is temporarily suspended.\n\nContact Example Charity to ask when it restarts.")
    assert "nine more" not in steps and "how to apply" not in steps


# --- Citations


FACTS = "https://charity.sg/facts.pdf"
FACT_SHEET = "[Page 1]\nWelcome to the 2022 fact sheet.\n[Page 2]\nMembers must be 60 years old and above. Bring your identity card to the first visit."


def cited_run(**draft):
    evidence = [
        {"line": "Aged 60 or above", "quote": "Members must be 60 years old and above", "url": FACTS, "scope": "scheme",
         "source_name": "Fact sheet for partners (2022)"},
        {"line": "Bring your identity card.", "quote": "Bring your identity card to the first visit", "url": FACTS, "scope": "scheme",
         "source_name": "Fact sheet for partners (2022)"},
        *GOOD["evidence"][1:],
    ]  # fmt: skip
    steps = "Call the charity's office.\n\n1. A coordinator visits you at home.\n2. Bring your identity card.\n\nEnquiries: 6294 2350"
    run = run_with_page(name="Befriending", draft=SchemeDraft(**{**GOOD, "how_to_apply": steps, "evidence": evidence, **draft}))
    run.pages[FACTS] = f"Befriending. {FACT_SHEET}"
    run.draft.link = LINK
    return run


def test_a_rule_from_another_page_is_cited_at_the_end_of_its_line_and_the_own_page_is_not():
    values = research_result.result(cited_run())
    mark = f'[1]({FACTS}#page=2 "Fact sheet for partners (2022), page 2")'

    assert values["llm_fields"]["eligibility"] == f"- Aged 60 or above {mark}\n- Living in Rochor"
    steps = values["llm_fields"]["how_to_apply"].splitlines()
    assert steps[3] == f"2. Bring your identity card. {mark}"  # the same page keeps its number
    assert steps[0] == "Call the charity's office." and steps[-1] == "Enquiries: 6294 2350"
    assert "[1](" not in values["llm_fields"]["llm_description"]
    assert values["research"]["citations"] == [
        {"number": 1, "name": "Fact sheet for partners (2022), page 2", "url": f"{FACTS}#page=2"}
    ]


def test_a_step_is_cited_when_its_proof_has_the_step_number_too():
    run = cited_run()
    run.draft.evidence[1].line = "2. Bring your identity card."
    assert "identity card. [1](" in research_result.result(run)["llm_fields"]["how_to_apply"]


def test_a_rule_quoted_from_another_page_is_cited_even_when_the_own_page_has_the_same_words():
    run = cited_run()
    run.pages[LINK] += " Day care: Members must be 60 years old and above."

    assert "[1](" in research_result.result(run)["llm_fields"]["eligibility"]


GUIDE = "https://www.example-charity.sg/befriending/visits"  # a child page of the listing's own link
VISITS = "Befriending visits. Volunteers visit every Saturday. Each visit lasts one hour. Over 200 seniors have joined since 2019."
DESCRIBED = (
    "Befriending pairs a senior with a volunteer. Volunteers visit every Saturday. Each visit lasts one hour. It helps people feel "
    "less alone.\n\n- Bring your identity card.\n\nOver 200 seniors have joined since 2019."
)


def described_run(description=DESCRIBED, lines=("Volunteers visit every Saturday.", "Each visit lasts one hour.", "Over 200 seniors have joined since 2019.")):
    run = cited_run(description=description)
    run.pages[GUIDE] = VISITS
    run.draft.evidence += [Evidence(line=line, quote=line, url=GUIDE, scope="scheme", source_name="Visits") for line in lines]
    return run


def test_a_fact_in_the_description_is_cited_after_its_sentence_also_from_a_child_page():
    values = research_result.result(described_run())
    fields, guide = values["llm_fields"], f'[1]({GUIDE} "Visits")'

    first, bullet, last = fields["llm_description"].split("\n\n")
    # Two sentences in a row from one page have one number. What the listing's own page says has none.
    assert first == (
        f"Befriending pairs a senior with a volunteer. Volunteers visit every Saturday. Each visit lasts one hour. {guide} "
        "It helps people feel less alone."
    )
    assert bullet == f'- Bring your identity card. [2]({FACTS}#page=2 "Fact sheet for partners (2022), page 2")'
    assert last == f"Over 200 seniors have joined since 2019. {guide}"
    # The numbers go on in the order of the scheme page
    assert "[2](" in fields["eligibility"] and "[1](" not in fields["eligibility"] + fields["how_to_apply"]
    assert numbering_problems(fields["llm_description"], fields["eligibility"], fields["how_to_apply"]) == []
    assert "](" not in fields["summary"]


def test_a_sentence_of_the_description_without_its_own_proof_gets_no_number():
    values = research_result.result(described_run(lines=["Volunteers come every Saturday and stay for one hour."]))
    assert GUIDE not in values["llm_fields"]["llm_description"]


def test_a_full_stop_in_a_name_does_not_end_the_sentence():
    line = "Started by the Brothers of St. Gabriel in 1948."
    run = described_run(f"{line} It helps seniors.", lines=[])
    run.pages[GUIDE] = f"Befriending. {line}"
    run.draft.evidence += [Evidence(line=line, quote=line, url=GUIDE, scope="organisation", source_name="History")]
    text = research_result.result(run)["llm_fields"]["llm_description"]
    assert text == f'{line} [1]({GUIDE} "History") It helps seniors.'


def test_a_sentence_from_many_pages_is_asked_about_and_never_loses_a_source():
    line = "It has homes, visits, calls and trips."
    run = described_run(f"{line} It helps seniors.", lines=[])
    for word in ("homes", "visits", "calls", "trips"):
        run.pages[f"{GUIDE}/{word}"] = f"Befriending. We have {word} for seniors."
        run.draft.evidence += [Evidence(line=line, quote=f"We have {word} for seniors", url=f"{GUIDE}/{word}", scope="scheme", source_name=word)]
    assert "(4 pages)" in research_checks.reminders(run)["description sources"]
    text = research_result.result(run)["llm_fields"]["llm_description"]
    assert [word in text for word in ("/homes ", "/visits ", "/calls ", "/trips ")] == [True] * 4


def test_a_named_link_to_the_source_becomes_a_number_in_the_description():
    line, form = "[Visits](" + GUIDE + "), every Saturday for one hour.", "https://charity.sg/rochor"
    run = described_run(f"It helps seniors.\n\n- {line}\n- Fill in the [form]({form}).", lines=[])
    run.draft.evidence += [Evidence(line="Visits, every Saturday for one hour.", quote="Volunteers visit every Saturday", url=GUIDE, scope="scheme", source_name="Visits")]
    text = research_result.result(run)["llm_fields"]["llm_description"]
    assert f'- Visits, every Saturday for one hour. [1]({GUIDE} "Visits")' in text and f"[form]({form})" in text


@pytest.mark.parametrize(
    "description, failed, left",
    [
        ("- Day care\n- Day care for people with dementia", "Day care", "- Day care for people with dementia"),
        ("It helps. Grants go up to $900. These cover rides at $2.50 a trip. Call them.", "Grants go up to $900.", "It helps. Call them."),
        ("Rides cost $9. These are on the [visits page](https://charity.sg/rochor). Call them.", "Rides cost $9.", "Call them."),
        ("It gave $2 million. Those aged 65 and above eat free.", "It gave $2 million.", "Those aged 65 and above eat free."),
        ("It helps.\n\n- A ride costs $5. Volunteers go along.\n- Visits", "A ride costs $5.", "It helps.\n\n- Volunteers go along.\n- Visits"),
        ("It helps.\n\n1. Meals for $5", "Meals for $5", "It helps."),
    ],
)
def test_only_whole_sentences_that_failed_are_taken_out(description, failed, left):
    run = described_run(description, lines=[])
    if "$" not in failed:  # a sentence without an amount is checked when its proof is from another page
        run.draft.evidence.append(Evidence(line=failed, quote=failed, url=GUIDE, scope="scheme", source_name="Visits"))
    run.unproven = {failed: "not on the page"}
    found = research_result.result(run)
    assert found["llm_fields"]["llm_description"] == left
    gone = {part for part in fact_check.sentences(description) if part not in fact_check.sentences(left)}
    assert all(f'Removed "{part}"' in found["research"]["notes"] for part in gone)


def test_opening_hours_are_one_sentence():
    assert fact_check.sentences("Open until 5 p.m. Monday to Friday. It closes at 5 p.m. Call them.") == [
        "Open until 5 p.m. Monday to Friday.", "It closes at 5 p.m.", "Call them."
    ]  # fmt: skip


def test_what_the_draft_cannot_settle_is_kept_apart_for_a_person():
    """The monthly check makes a row for these, also when the draft changes nothing. Otherwise they are never seen again."""
    run = run_with_page(draft=SchemeDraft(**GOOD))
    assert research_result.result(run)["research"]["unsettled"] == []

    run.live = {"eligibility": "- Lives alone"}
    run.unproven = {"Singapore citizens only": "no quote", "Lives alone": "no quote"}
    run.left_out = ["Only citizens can apply"]
    run.disagree = {fact_check.line_key(fact_check.claims(GOOD["eligibility"])[0]): "one page says 65"}
    new, other, left_out = research_result.result(run)["research"]["unsettled"]
    assert "Singapore citizens only" in new and "65" in other and "Only citizens can apply" in left_out


def test_a_later_try_that_drops_live_rules_is_noted():
    run = run_with_page(draft=SchemeDraft(**GOOD))
    run.rejections, run.live = 1, {"eligibility": "- Referred by a social worker at a hospital\n- Lives alone with no caregiver"}
    assert any("leaves out 2 of the lines" in note and "social worker" in note for note in research_result.result(run)["research"]["to_check"])


def test_proof_that_matches_no_line_is_asked_about():
    run = described_run("Volunteers visit every Saturday. Each visit lasts one hour.", lines=["Volunteers visit every Saturday. Each visit lasts one hour."])
    assert "Each visit lasts one hour" in research_checks.reminders(run)["unused proof"]
    assert "unused proof" not in research_checks.reminders(described_run())


def test_an_update_is_asked_once_about_live_rules_that_it_drops():
    run = described_run()
    run.live = {"eligibility": f'- Aged 60 or above [1]({GUIDE} "x")\n- Referred by a social worker at a hospital\n- Lives alone with no caregiver'}
    advice = research_checks.reminders(run)["live rules"]
    assert "Referred by a social worker" in advice and "no caregiver" in advice and "Aged 60" not in advice
    run.rejections = 1
    assert "live rules" not in research_checks.reminders(run)
    run.rejections, run.live = 0, {}
    assert "live rules" not in research_checks.reminders(run)


@pytest.mark.parametrize(
    "draft, live, kept",
    [
        ("For youth. Contact Boys' Town to check if you can join.", "- Boys aged 10 to 21\n- Referred by MSF\n- Lives here", False),
        ("- Boys aged 10 to 21\n- Referred by MSF\n\nContact Boys' Town to check if you can join.", "- Boys aged 10", True),
        ("- Boys aged 12 to 21", "- Boys aged 10 to 21\n- Referred by MSF", True),  # a real change, and the reviewer sees both
        ("Contact Boys' Town to check if you can join.", "Anyone", False),
        ("Contact Boys' Town to check if you can join.", None, True),
    ],
)
def test_a_vaguer_draft_never_replaces_live_rules(draft, live, kept):
    assert ("eligibility" in fact_check.keep_live_rules({"eligibility": draft}, {"eligibility": live})) is kept


def test_a_sentence_that_points_at_a_removed_one_goes_with_it():
    line = "Past help includes $900 for hearing aids."
    run = described_run(f"It helps seniors. {line} These examples show what is possible. Call them.\n\nThese visits are free.", lines=[])
    run.unproven = {line: "not on the page"}
    assert research_result.result(run)["llm_fields"]["llm_description"] == "It helps seniors. Call them.\n\nThese visits are free."


def test_cited_sentences_of_the_description_are_checked_like_rules():
    run = described_run()
    research_checks.check_quotes(run)
    assert run.unproven == {}
    run.draft.evidence[-1].quote = "Over 900 seniors have joined"
    research_checks.check_quotes(run)
    assert "not on any page" in run.unproven["Over 200 seniors have joined since 2019."]
    assert "200 seniors" not in research_result.result(run)["llm_fields"]["llm_description"]


def test_the_second_reader_sees_the_cited_sentences_and_can_remove_one(monkeypatch):
    run = described_run()
    run.checker = ScriptedModel(verdict=lambda line: "unsupported" if "one hour" in line else "supported")
    research_checks.check_quotes(run)
    asyncio.run(research_checks.second_read(run))

    asked = run.checker.checked[0].split("Lines:")[1].split("<page")[0]
    assert "Each visit lasts one hour." in asked and "pairs a senior" not in asked  # only what gets a number
    text = research_result.result(run)["llm_fields"]["llm_description"]
    assert "one hour" not in text and f'Volunteers visit every Saturday. [1]({GUIDE} "Visits")' in text


def test_the_model_is_asked_once_for_the_sources_of_the_description():
    run = described_run(lines=[])
    assert "description sources" not in research_checks.reminders(run)  # no other page was opened
    run.opened[GUIDE] = web_reader.Page(url=GUIDE, text=VISITS)
    run.draft.evidence = [item for item in run.draft.evidence if item.line != "Bring your identity card."]
    assert LINK in research_checks.reminders(run)["description sources"]
    run.rejections = 1
    assert "description sources" not in research_checks.reminders(run)


def numbering_problems(*fields):
    """Numbers must start at 1 and rise in reading order across the fields, with one number for each address."""
    seen, problems = {}, []
    for number, url in re.findall(r'\[(\d+)\]\((https?://[^\s)]+) "[^"]+"\)', "\n".join(fields)):
        if seen.setdefault(url, len(seen) + 1) != int(number):
            problems.append(f"[{number}] should be [{seen[url]}]: {url}")
    return problems


def test_citation_numbers_are_consistent_even_when_a_source_has_two_names():
    run = cited_run()
    other = "https://charity.sg/guide"
    run.pages[other] = "Befriending guide. You must live in Rochor. A coordinator will visit you at home."
    run.draft.evidence[1].source_name = "The partners' leaflet (2022)"  # same address as the first rule
    for item in run.draft.evidence[2:]:
        if item.line != "Call the charity's office.":
            item.url, item.quote, item.source_name = other, item.quote.replace("60 years old and above and live", "must live"), "Guide"

    values = research_result.result(run)
    eligibility, steps = values["llm_fields"]["eligibility"], values["llm_fields"]["how_to_apply"]

    assert re.findall(r"\[(\d)\]\(", eligibility) == ["1", "2"] and re.findall(r"\[(\d)\]\(", steps) == ["2", "1"]
    assert numbering_problems(eligibility, steps) == []
    assert numbering_problems(steps, eligibility) != []  # the check itself works
    assert [source["number"] for source in values["research"]["citations"]] == [1, 2]


def test_a_line_with_facts_on_two_pages_cites_both():
    run = cited_run(eligibility="- Aged 60 or above\n- Living in Rochor")
    run.pages[FACTS] = f"Befriending.\n{FACT_SHEET}"
    run.draft.evidence[0].quote = "Welcome to the 2022 fact sheet ... Members must be 60 years old and above"

    marks = re.findall(r"\[(\d)\]\([^ ]+#page=(\d)", research_result.result(run)["llm_fields"]["eligibility"])

    assert marks == [("1", "1"), ("2", "2")]


def test_the_second_page_of_a_quote_does_not_push_out_another_source():
    run = cited_run(eligibility="- Aged 60 or above\n- Living in Rochor")
    run.pages[FACTS] = f"Befriending.\n{FACT_SHEET}"
    first = run.draft.evidence[0]
    first.quote = "Welcome to the 2022 fact sheet ... Members must be 60 years old and above"
    for url in ("https://charity.sg/faq", "https://charity.sg/join"):
        run.pages[url] = "Befriending. Members must be 60 years old and above."
        run.draft.evidence.append(first.model_copy(update={"url": url, "quote": "Members must be 60 years old and above"}))

    line = research_result.result(run)["llm_fields"]["eligibility"].splitlines()[0]

    assert "charity.sg/faq" in line and "charity.sg/join" in line and "#page=1" in line and "#page=2" not in line


def test_a_short_heading_on_another_page_can_be_cited():
    run = cited_run(eligibility="- Aged 60 or above\n- Living in Rochor")
    run.pages[FACTS] = f"Befriending.\n{FACT_SHEET}\nBy Email"
    run.draft.evidence[0].quote = "By Email ... Members must be 60 years old and above"

    assert "[1](" in research_result.result(run)["llm_fields"]["eligibility"]


def test_every_line_from_another_page_is_cited_but_a_helpline_is_not():
    steps = "Bring your identity card.\n\n1. Aged members bring their identity card.\n2. In danger, call the helpline on 1800 777 0000."
    run = cited_run(how_to_apply=steps)
    run.pages[FACTS] += " In danger, call the helpline on 1800 777 0000."
    both = {"quote": "Bring your identity card to the first visit", "url": FACTS, "scope": "scheme"}
    run.draft.evidence += [
        Evidence(line="Aged members bring their identity card.", **both),
        Evidence(line="In danger, call the helpline on 1800 777 0000.", quote="call the helpline on 1800 777 0000", url=FACTS, scope="safety"),
    ]

    lines = research_result.result(run)["llm_fields"]["how_to_apply"].splitlines()

    assert "[1](" in lines[0] and "[1](" in lines[2] and "](" not in lines[3]


def test_bare_citation_marks_are_taken_out_and_the_real_ones_added():
    run = cited_run(eligibility="- Aged 60 or above [1]\n- Living in Rochor [12]")
    run.draft.evidence[0].line = "Aged 60 or above [1]"

    run.draft = research_checks.tidy(run.draft)
    research_checks.check_quotes(run)

    assert run.unproven == {} and run.draft.eligibility == "- Aged 60 or above\n- Living in Rochor"
    assert research_result.result(run)["llm_fields"]["eligibility"].count("[1](") == 1
    assert citations.strip("Open daily.¹ A room of 20 m² is free. ²³") == "Open daily. A room of 20 m² is free."
    assert citations.strip("See the [1](https://charity.sg/a b) or [form](https://charity.sg/f)").count("(") == 2  # links stay


def test_a_source_that_the_field_already_links_by_name_is_not_cited():
    run = cited_run(how_to_apply=f"Bring your identity card. See the [fact sheet]({FACTS}).\n\nEnquiries: 6294 2350")
    run.links.add(FACTS)

    assert "[1](" not in research_result.result(run)["llm_fields"]["how_to_apply"]


@pytest.mark.parametrize(
    ("given", "title", "shown"),
    [
        ("Fact sheet (2031)", "Partner facts", "Partner facts, page 2"),  # that year is nowhere on the page
        ("", "", "facts, page 2"),
        ('The "big" [fact] sheet', "", "The big fact sheet, page 2"),
        ("Fact sheet\\", "", "Fact sheet, page 2"),  # would escape the closing quote
        ("Fact sheet (2022), page 13", "", "Fact sheet (2022), page 2"),
    ],
)
def test_the_name_of_a_source_is_safe_and_has_no_made_up_year(given, title, shown):
    run = cited_run()
    run.opened[FACTS] = web_reader.Page(url=FACTS, title=title)
    for item in run.draft.evidence[:2]:
        item.source_name = given

    assert research_result.result(run)["research"]["citations"][0]["name"] == shown


def test_a_source_address_cannot_break_the_link():
    assert citations._safe("https://charity.sg/fact sheet(1).pdf?a=b|c&d=>x#top") == (
        "https://charity.sg/fact%20sheet%281%29.pdf?a=b%7Cc&d=%3Ex"
    )
    assert citations._safe("https://charity.sg/a%20b.pdf") == "https://charity.sg/a%20b.pdf"
    for unusual in ("https://[2606:4700::1111]/a", "https://bücher.sg/a", "https://reader:p)ss@charity.sg/a"):
        assert citations._safe(unusual) == ""  # not cited


def test_a_test_copy_of_a_site_is_never_linked_or_cited_and_the_reviewer_is_told():
    copy = "https://dev.charity.sg/facts"
    run = cited_run()
    run.pages[copy] = run.pages[FACTS]
    for item in run.draft.evidence:
        item.url = copy if item.url == FACTS else item.url
    run.links.add(copy)

    found = research_result.result(run)

    assert "dev.charity.sg" not in str(found["llm_fields"]) and found["research"]["citations"] == []
    assert any(copy in note for note in found["research"]["to_check"])
    assert copy in research_draft.bad_links(f"Fill in the [form]({copy})", run)
    assert not any(map(research_draft.is_test_site, ("https://developers.sg/a", "https://www.testing.org.sg", "https://charity.sg/dev.html")))


def test_a_reworded_line_does_not_cite_the_proof_of_a_rule_with_another_number():
    run = cited_run(eligibility="- Applicants must be aged 60 or above")
    wrong = "https://charity.sg/other.pdf"
    run.pages[wrong] = "Befriending. Volunteers must be 65 years old and above."
    run.draft.evidence.append(
        Evidence(line="Aged 65 or above", quote="Volunteers must be 65 years old and above", url=wrong, scope="scheme")
    )

    assert [source["url"] for source in research_result.result(run)["research"]["citations"]] == [f"{FACTS}#page=2"]


def test_a_page_cannot_fake_our_page_marks(monkeypatch):
    body = MagicMock()
    body.pages = [MagicMock(**{"extract_text.return_value": "[Page 999]\nMembers must be 60 years old and above. " * 6})]
    monkeypatch.setattr("pypdf.PdfReader", lambda _file: body)

    pdf = web_reader._parse_pdf(b"%PDF", "u").text
    page = web_reader.parse_html(b'<p>[Page 7]</p><p><a href="/x">Page 8</a></p><p>Members must be 60.</p>', "https://charity.sg/")

    assert web_reader.pdf_page(pdf, pdf.rindex("Members")) == 1
    assert web_reader.pdf_page(fact_check.plain(page.text), len(page.text)) is None


def test_citations_never_push_a_field_past_what_the_form_holds():
    run = cited_run(eligibility="- Aged 60 or above\n- Living in Rochor" + " " * 10 + "x" * 2800)

    values = research_result.result(run)

    assert len(values["llm_fields"]["eligibility"]) <= research_draft.FORM_CHARS
    assert "No room to cite: Fact sheet for partners (2022), page 2." in values["research"]["notes"]


def test_citations_that_the_model_or_the_live_listing_has_are_taken_out_first(monkeypatch):
    old = '[1](https://made-up.sg/x.pdf#page=9 "Some source")'
    model = ScriptedModel(FIND, ("submit_draft", {**GOOD, "eligibility": f"- Aged 60 or above {old}\n- Living in Rochor"}))
    listed = {"me": {"scheme": "Befriending", "status": "active", "eligibility": f"- Aged 60 {old}", "how_to_apply": "Call."}}
    monkeypatch.setenv("AZURE_OPENAI_API_KEY_SEA", "x")
    monkeypatch.setenv("AZURE_OPENAI_ENDPOINT_SEA", "https://x")
    monkeypatch.setattr(research_agent, "make_model", lambda: model)
    monkeypatch.setattr(research_agent, "_listed_schemes", lambda _db: listed)
    scraped = {"content": PAGE, "pages": [{"url": LINK, "text": PAGE}], "logo_url": None, "error": None}

    result = asyncio.run(research_agent.research_scheme(None, "Befriending", LINK, scraped, target_scheme_id="me"))

    assert result["llm_fields"]["eligibility"] == GOOD["eligibility"]
    assert "made-up.sg" not in str(model.seen[0])
