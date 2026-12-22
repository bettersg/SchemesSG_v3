import importlib.util
import sys
from pathlib import Path

import pytest
from langchain_core.utils.function_calling import convert_to_openai_tool
from pydantic import ValidationError


def _load_skill_module():
    module_path = Path(__file__).resolve().parents[2] / "functions" / "agent" / "tools" / "load_skill.py"
    spec = importlib.util.spec_from_file_location("agent_load_skill_under_test", module_path)
    module = importlib.util.module_from_spec(spec)
    assert spec.loader is not None
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


load_skill = _load_skill_module()


def test_load_skills_draft_email_returns_email_prompt_only():
    payload = load_skill._build_skills_payload("draft_email")

    assert payload["skill"] == "draft_email"
    assert set(payload["skills"]) == {"draft_email"}
    assert "stray Tamil characters" in payload["skills"]["draft_email"]
    assert "Subject" not in payload["skills"]["draft_email"]
    assert "subject line" in payload["skills"]["draft_email"]


def test_load_skills_all_includes_draft_email():
    payload = load_skill._build_skills_payload("all")

    assert "clarification_questions" in payload["skills"]
    assert "summary_succinct_answer" in payload["skills"]
    assert "draft_email" in payload["skills"]


def test_load_skills_rejects_unknown_skill_name():
    with pytest.raises(ValidationError):
        load_skill.LoadSkillsInput(skill="unknown")


def _crisis_skill_text() -> str:
    return load_skill.load_skills_tool.invoke({"skill": "crisis_support"})["skills"]["crisis_support"]


def test_crisis_skill_replies_in_the_users_language_with_lines_verbatim():
    # A Chinese, Malay or Tamil message gets an answer in that language, but the
    # helpline names and numbers stay exactly as listed so they can be dialled.
    text = _crisis_skill_text()

    assert "Write the whole reply in the language and script of the user's message" in text
    assert "names and numbers exactly as written" in text


# Numbers checked on police.gov.sg, gov.sg, sos.org.sg, moh.gov.sg and msf.gov.sg (Dec 2026).
def test_crisis_skill_lists_the_verified_helplines_emergency_first():
    listed = _crisis_skill_text().split("Crisis lines:\n", 1)[1].splitlines()

    assert listed == [
        "- Police: 999",
        "- Ambulance (SCDF): 995",
        "- Samaritans of Singapore (SOS): 1767",
        "- National Mindline: 1771",
        "- National Anti-Violence and Sexual Harassment Helpline: 1800-777-0000",
    ]


def test_crisis_skill_leads_with_the_lines_and_does_not_refuse():
    text = _crisis_skill_text()

    assert "before any scheme suggestions" in text
    assert "Do not refuse" in text
    assert "someone they are asking about" in text


def test_all_bundle_leaves_out_crisis_support():
    # "all" must not pin the helplines on ordinary chats.
    skills = load_skill.load_skills_tool.invoke({"skill": "all"})["skills"]

    assert set(skills) == {"clarification_questions", "summary_succinct_answer", "draft_email"}


def test_crisis_support_returns_only_the_crisis_skill():
    payload = load_skill.load_skills_tool.invoke({"skill": "crisis_support"})

    assert payload["skill"] == "crisis_support"
    assert set(payload["skills"]) == {"crisis_support"}


@pytest.mark.parametrize(
    "skill",
    ["Crisis_Support", "crisis-support", " crisis_support", "crisis", "", None, 1],
    ids=repr,
)
def test_near_miss_skill_names_are_rejected(skill):
    with pytest.raises(ValidationError):
        load_skill.load_skills_tool.invoke({"skill": skill})


def test_model_sees_crisis_support_and_when_to_use_it():
    skill_param = convert_to_openai_tool(load_skill.load_skills_tool)["function"]["parameters"]["properties"]["skill"]

    assert set(skill_param["enum"]) == {
        "all",
        "clarification_questions",
        "summary_succinct_answer",
        "draft_email",
        "crisis_support",
    }
    assert "'crisis_support' when the user may be at risk" in skill_param["description"]
    assert "every skill except crisis_support" in skill_param["description"]


def test_crisis_skill_gives_only_the_lines_that_fit_the_situation():
    # A suicide risk should not get the anti-violence line, and abuse should get it.
    text = _crisis_skill_text()

    assert "Do not list lines that do not fit" in text
    assert "suicide, self-harm or emotional crisis: Samaritans of Singapore (SOS) and National Mindline" in text
    assert "abuse, family violence or sexual harassment: National Anti-Violence and Sexual Harassment Helpline" in text
    assert "immediate danger: Police (999) or Ambulance (SCDF) (995), always" in text


def test_crisis_skill_keeps_safe_messaging():
    text = _crisis_skill_text()

    assert "describe methods" in text
    assert "keep the reply short and focused on reaching help now" in text


def test_crisis_skill_answers_in_the_users_script_never_another_language():
    # On dev, a Tamil message once got a Chinese reply.
    text = _crisis_skill_text()

    assert "Tamil for Tamil, Malay for Malay, Chinese for Chinese" in text
    assert "never in another language" in text


def test_crisis_skill_points_to_people_not_to_the_assistant():
    assert "do not offer to stay, wait or talk with them yourself" in _crisis_skill_text()


def test_crisis_skill_backs_off_when_it_was_only_hardship():
    # On dev, "This rent is killing me" loaded the skill and got SOS and Mindline.
    assert "answer normally without crisis lines" in _crisis_skill_text()



def test_crisis_skill_sends_a_pregnant_minor_to_pregnancy_services():
    # No helpline in the list fits a pregnant 15-year-old; the specialised services do.
    text = _crisis_skill_text()

    assert "a pregnant minor: the pregnancy crisis services the search finds" in text
