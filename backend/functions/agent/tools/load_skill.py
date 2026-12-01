"""Tool that returns reusable response skills for the main agent."""

from __future__ import annotations

import asyncio
from typing import Any, Literal

from langchain_core.tools import StructuredTool
from langgraph.config import get_stream_writer
from pydantic import BaseModel, Field


CLARIFICATION_QUESTIONS_PROMPT = (
    "Ask at most 2 brief clarification questions only when the user request is too vague "
    "to run a meaningful schemes search. Prioritize questions that unblock eligibility "
    "matching: household profile, target need, and urgency/timeframe. If existing context "
    "already makes intent clear, do not ask clarifications and proceed with search immediately."
)

SUMMARY_SUCCINCT_ANSWER_PROMPT = (
    "Keep final user-facing answers under 50 words. Use concise, mobile-friendly phrasing, "
    "avoid repeating full scheme card details, and include only the most actionable next step(s)."
)

DRAFT_EMAIL_PROMPT = (
    "Draft emails with a useful subject line when appropriate, a polite greeting, concise context, "
    "a specific ask, and a courteous close. Use placeholders such as [Your name] or [Phone number] "
    "for unknown personal details instead of inventing them. Match the user's requested language, "
    "or the user's language if no language is requested. Keep proper nouns, scheme names, agency "
    "names, URLs, emails, and phone numbers exactly as given. Do not emit stray, decorative, or "
    "out-of-place characters from unrelated writing systems, including stray Tamil characters in "
    "an English email."
)

# One source for the crisis skill text, the block pinned above the scheme cards
# and the content-filter fallback in router.py.
# ponytail: provisional list pending Partner E sign-off (#499); add text/WhatsApp
# lines once verified.
CRISIS_LINES = (
    {"name": "Police", "phone": "999"},
    {"name": "Ambulance (SCDF)", "phone": "995"},
    {"name": "Samaritans of Singapore (SOS)", "phone": "1767"},
    {"name": "National Mindline", "phone": "1771"},
    {"name": "National Anti-Violence and Sexual Harassment Helpline", "phone": "1800-777-0000"},
)
CRISIS_LINES_TEXT = "\n".join(f"- {line['name']}: {line['phone']}" for line in CRISIS_LINES)

CRISIS_SUPPORT_PROMPT = (
    "The user, or someone they are asking about, may be at risk: suicide or self-harm, abuse, family "
    "violence, or immediate danger. Start your reply with one short, warm sentence acknowledging what "
    "they shared, then list these crisis lines exactly as written, before any scheme suggestions. Say "
    "that anyone in immediate danger should call 999 or 995 now. Do not refuse, lecture, minimise, or "
    "ask probing questions about the crisis, and do not promise outcomes or confidentiality. Then "
    "continue as usual: search for schemes that fit their situation and mention a few.\n"
    "Crisis lines:\n" + CRISIS_LINES_TEXT
)

SkillName = Literal["all", "clarification_questions", "summary_succinct_answer", "draft_email", "crisis_support"]


class LoadSkillsInput(BaseModel):
    skill: SkillName = Field(
        default="all",
        description=(
            "Skill bundle to load. Use 'clarification_questions' for question strategy, "
            "'summary_succinct_answer' for compact response style, 'draft_email' for "
            "email drafting rules, 'crisis_support' when the user may be at risk, or "
            "'all' for every skill except crisis_support."
        ),
    )


def _build_skills_payload(skill: str) -> dict[str, Any]:
    skills = {
        "clarification_questions": CLARIFICATION_QUESTIONS_PROMPT,
        "summary_succinct_answer": SUMMARY_SUCCINCT_ANSWER_PROMPT,
        "draft_email": DRAFT_EMAIL_PROMPT,
    }

    if skill == "clarification_questions":
        selected = {"clarification_questions": skills["clarification_questions"]}
    elif skill == "summary_succinct_answer":
        selected = {"summary_succinct_answer": skills["summary_succinct_answer"]}
    elif skill == "draft_email":
        selected = {"draft_email": skills["draft_email"]}
    elif skill == "crisis_support":
        # Not part of "all": loading it pins the crisis lines in the UI.
        selected = {"crisis_support": CRISIS_SUPPORT_PROMPT}
    else:
        selected = skills

    return {
        "skill": skill,
        "skills": selected,
        "note": "Use these directives to shape tool routing and response style.",
    }


def emit_crisis_support() -> None:
    """Tell the chat UI to pin the crisis lines above the scheme cards."""
    try:
        get_stream_writer()({"type": "crisis_support", "data": {"lines": list(CRISIS_LINES)}})
    except Exception:
        # No writer outside a streamed run (non-stream API, evals); the reply
        # text still carries the lines.
        pass


def _load_skills_sync(skill: SkillName = "all") -> dict[str, Any]:
    if skill == "crisis_support":
        emit_crisis_support()
    return _build_skills_payload(skill)


async def _load_skills_async(skill: SkillName = "all") -> dict[str, Any]:
    if skill == "crisis_support":
        emit_crisis_support()
    return await asyncio.to_thread(_build_skills_payload, skill)


load_skills_tool = StructuredTool.from_function(
    func=_load_skills_sync,
    coroutine=_load_skills_async,
    name="load_skills",
    description=(
        "Load optional response skills that improve behavior quality, including clarification-question "
        "strategy, concise mobile-friendly summary style, email drafting rules, and crisis support."
    ),
    args_schema=LoadSkillsInput,
)


__all__ = ["CRISIS_LINES_TEXT", "emit_crisis_support", "load_skills_tool"]
