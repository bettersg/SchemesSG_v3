"""The research agent: what it may open, what it may submit, and what happens when it fails. No network or model."""

import asyncio
import json
import socket
from unittest.mock import MagicMock

import pytest
from app.clients import onemap
from app.clients.slack_blocks import build_scheme_review_message
from app.services import research_agent, web_reader
from app.services.research_agent import Research, SchemeDraft, check_draft
from langchain_core.messages import AIMessage, ToolMessage


LINK = "https://www.example-charity.sg/befriending"
PAGE = "Befriending for seniors. Call +65 6294-2350 or write to help@charity.sg. 81 Dunlop Street, Singapore 209408."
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
    "eligibility": "- Aged 60 or above",
    "how_to_apply": "Call the charity.\n\nEnquiries: 6294 2350",
}


@pytest.fixture(autouse=True)
def boundaries(monkeypatch):
    monkeypatch.delenv("EXA_API_KEY", raising=False)
    monkeypatch.setattr(web_reader, "image_problem", lambda _url: None)
    area = MagicMock()
    area.return_value.get_planning_area.return_value = "ROCHOR"
    monkeypatch.setattr(research_agent, "PlanningAreaService", area)


def run_with_page(**kwargs):
    return Research(listed={"other": {"scheme": "Other", "status": "active"}}, pages={LINK: PAGE}, compared=True, **kwargs)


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
        ("link", "https://www.example-charity.sg/never-opened", "open this page"),
        ("description", "- Only\n- Bullets\n\n- Here", "opening paragraph"),
        ("eligibility", "• Aged 60", "bullets"),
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


# --- The loop


class ScriptedModel:
    """Plays back tool calls, and records which tools the loop forced."""

    def __init__(self, *steps):
        self.steps, self.forced, self.seen = list(steps), [], []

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


def research(monkeypatch, model, **kwargs):
    monkeypatch.setenv("AZURE_OPENAI_API_KEY_SEA", "x")
    monkeypatch.setenv("AZURE_OPENAI_ENDPOINT_SEA", "https://x")
    monkeypatch.setattr(research_agent, "make_model", lambda: model)
    monkeypatch.setattr(
        research_agent, "_listed_schemes", lambda _db: {"other": {"scheme": "Befriending", "agency": "Other", "status": "active"}}
    )
    scraped = {"content": PAGE, "pages": [{"url": LINK, "text": PAGE}], "logo_url": None, "error": None}
    return asyncio.run(research_agent.research_scheme(None, "Various services", LINK, scraped, **kwargs))


FIND = ("find_listed_schemes", {"query": "befriending"})


def test_problems_go_back_to_the_model_until_the_draft_passes(monkeypatch):
    model = ScriptedModel(FIND, ("submit_draft", {**GOOD, "phone": "6123 4567"}), ("submit_draft", GOOD))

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

    assert model.forced.count("required") == 1 + research_agent.MAX_REJECTIONS
    assert result["llm_fields"]["phone"] is None
    assert "Check phone: 6123 4567 is not on any page you opened." in result["research"]["notes"]


def test_the_loop_ends_and_forces_a_draft_when_turns_run_out(monkeypatch):
    model = ScriptedModel(FIND)

    assert research(monkeypatch, model) is None
    assert len(model.forced) == research_agent.MAX_TURNS
    assert model.forced[-1] == "submit_draft"


def test_a_model_failure_returns_no_draft_so_the_pipeline_falls_back(monkeypatch):
    assert research(monkeypatch, ScriptedModel(RuntimeError("429"))) is None


def test_a_blocked_attack_is_reported_and_other_filter_blocks_are_not(monkeypatch):
    def blocked(category):
        error = RuntimeError("The response was filtered")
        results = {"hate": {"filtered": False}, category: {"detected": True, "filtered": True}}
        error.body = {"code": "content_filter", "content_filters": [{"blocked": True, "content_filter_results": results}]}
        return ScriptedModel(error)

    with pytest.raises(research_agent.PageAttack):
        research(monkeypatch, blocked("jailbreak"))
    assert research(monkeypatch, blocked("self_harm")) is None


def test_a_failure_after_a_draft_keeps_that_draft(monkeypatch):
    model = ScriptedModel(FIND, ("submit_draft", {**GOOD, "eligibility": "• Aged 60"}), RuntimeError("429"))

    result = research(monkeypatch, model)

    assert result["llm_fields"]["phone"] == "6294 2350"
    assert "Check eligibility" in result["research"]["notes"]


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


def test_the_card_shows_the_concern_and_what_was_submitted():
    data = {
        "scheme_name": "Careers & Skills Advisory",
        "scheme_url": "https://www.swda.gov.sg/advisory",
        "scraped_text": "raw page text",
        "processing_status": "completed",
        "research": {
            "concern": "duplicate",
            "duplicate_of": "abc123",
            "duplicate_name": "Connect by SWDA",
            "notes": "WSG joined SWDA.",
            "submitted_name": "Career Matching Services",
            "submitted_link": "https://www.wsg.gov.sg/career",
        },
    }

    card = json.dumps(build_scheme_review_message("doc", data))

    for text in ("Looks like a duplicate", "Connect by SWDA", "abc123", "WSG joined SWDA.", "Career Matching Services", "wsg.gov.sg"):
        assert text in card
    assert "raw page text" not in card  # the notes replace the raw preview
    assert "raw page text" in json.dumps(build_scheme_review_message("doc", {**data, "research": None}))
