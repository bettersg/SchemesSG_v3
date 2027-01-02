from agent.prompts.router import ROUTER_AGENT_SYSTEM_TEMPLATE


ORIGINAL_ISSUE_EMAIL_REQUEST = "Draft an email asking about respite care for a dementia caregiver."


def test_router_prompt_routes_email_drafting_to_draft_email_skill():
    assert "draft, rewrite, or polish an email" in ROUTER_AGENT_SYSTEM_TEMPLATE
    assert 'load_skills with skill="draft_email"' in ROUTER_AGENT_SYSTEM_TEMPLATE
    assert "before composing the email" in ROUTER_AGENT_SYSTEM_TEMPLATE


def test_router_prompt_includes_stray_tamil_regression_rule_for_email_drafts():
    assert ORIGINAL_ISSUE_EMAIL_REQUEST.startswith("Draft an email")
    assert "stray Tamil characters in an English reply" in ROUTER_AGENT_SYSTEM_TEMPLATE
    assert "out-of-place characters from unrelated writing systems" in ROUTER_AGENT_SYSTEM_TEMPLATE


def test_router_prompt_preserves_cards_for_fresh_searches():
    assert "Do not use it for new searches, in the same turn as search_schemes" in ROUTER_AGENT_SYSTEM_TEMPLATE
    assert "mention a few notable schemes" in ROUTER_AGENT_SYSTEM_TEMPLATE
    assert "without replacing the full search result cards" in ROUTER_AGENT_SYSTEM_TEMPLATE


def test_router_prompt_searches_every_need_in_one_call():
    # The cards keep only the last search, so a second one hid the first need's schemes (#501).
    assert "Call search_schemes once per message, with one query for each" in ROUTER_AGENT_SYSTEM_TEMPLATE
    assert "multiple times (for example twice)" not in ROUTER_AGENT_SYSTEM_TEMPLATE
    assert "the right centre depends on their address and ask for their town" in ROUTER_AGENT_SYSTEM_TEMPLATE


def test_router_prompt_keeps_cards_in_sync_for_user_requested_refinements():
    assert "current message asks you to narrow, shortlist, rank" in ROUTER_AGENT_SYSTEM_TEMPLATE
    assert "you MUST call filter_rerank_by_directive in the same turn" in ROUTER_AGENT_SYSTEM_TEMPLATE
    assert 'even if the user does not use the word "filter"' in ROUTER_AGENT_SYSTEM_TEMPLATE


def test_router_prompt_updates_cards_when_a_shortlist_is_narrowed_again():
    # Outside English, chat often re-ranked a shortlist without the cards, or changed its mind after them (#560).
    assert "when they narrow or re-rank a shortlist again, in any language" in ROUTER_AGENT_SYSTEM_TEMPLATE
    assert "call filter_rerank_by_directive last" in ROUTER_AGENT_SYSTEM_TEMPLATE
    assert "recommend only the schemes it returned, in that order" in ROUTER_AGENT_SYSTEM_TEMPLATE


def test_router_prompt_loads_crisis_skill_for_risk_signals():
    assert 'load_skills with skill="crisis_support"' in ROUTER_AGENT_SYSTEM_TEMPLATE
    assert "before or alongside your first search_schemes call" in ROUTER_AGENT_SYSTEM_TEMPLATE
    for signal in ("suicide", "self-harm", "abuse", "family violence", "immediate danger"):
        assert signal in ROUTER_AGENT_SYSTEM_TEMPLATE
    assert "in any language" in ROUTER_AGENT_SYSTEM_TEMPLATE


def test_router_prompt_keeps_hardship_and_figures_of_speech_out_of_crisis_mode():
    # A worn-out caregiver asking for respite care got crisis lines on dev.
    assert "Hardship alone is not a crisis" in ROUTER_AGENT_SYSTEM_TEMPLATE
    for ordinary in ("worn out from caregiving", "grieving", "in debt", "pregnant as an adult"):
        assert ordinary in ROUTER_AGENT_SYSTEM_TEMPLATE
    assert "this rent is killing me" in ROUTER_AGENT_SYSTEM_TEMPLATE


def test_router_prompt_gives_both_emergency_numbers_in_any_reply():
    # A routine hotline question got only 999, or only 995 (#574).
    assert "In any reply, crisis or not" in ROUTER_AGENT_SYSTEM_TEMPLATE
    assert "Police 999 when someone is threatened or unsafe" in ROUTER_AGENT_SYSTEM_TEMPLATE
    assert "SCDF 995 for an ambulance or fire" in ROUTER_AGENT_SYSTEM_TEMPLATE


def test_router_prompt_explains_messages_sent_from_a_schemes_page():
    # The key agent/scheme_page.py marks the record with.
    assert '"opened_from_scheme_page"' in ROUTER_AGENT_SYSTEM_TEMPLATE
    assert "never ask which scheme they mean" in ROUTER_AGENT_SYSTEM_TEMPLATE
    assert "similar to this but higher subsidies" in ROUTER_AGENT_SYSTEM_TEMPLATE


def test_router_prompt_gives_the_address_of_a_website_it_sends_people_to():
    # Replies said to apply through a website and left out its address (#565).
    assert "says they can apply online, include the web address" in ROUTER_AGENT_SYSTEM_TEMPLATE
    # Without this, chat read more web pages to find one, and took a wrong helpline number from them.
    assert "The link in the scheme's record is enough for this" in ROUTER_AGENT_SYSTEM_TEMPLATE


def test_router_prompt_uses_onemaps_town_and_never_calls_a_place_the_nearest():
    assert "a note after it says which town that postal code is in" in ROUTER_AGENT_SYSTEM_TEMPLATE
    assert "never call a place the nearest or closest" in ROUTER_AGENT_SYSTEM_TEMPLATE
    assert "https://www.aic.sg/care-services/active-ageing-centres" in ROUTER_AGENT_SYSTEM_TEMPLATE


def test_router_prompt_does_not_hold_help_back_when_no_location_is_given():
    assert (
        "no location, assume they can travel: name the best matches wherever they are" in ROUTER_AGENT_SYSTEM_TEMPLATE
    )
    assert "ask which town they live in" in ROUTER_AGENT_SYSTEM_TEMPLATE
