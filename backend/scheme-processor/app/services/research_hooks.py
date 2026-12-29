"""Hooks of the research agent, as LangChain middleware. They run on every turn, so the model can't skip them.

    each turn     Limits        stop when the draft is done, or turns run out; near the end, only submitting is allowed
                  Skill         give the model the research rules
    each draft    CodeChecks    fields, contacts, links, planning area, and a real quote for every rule and step
                  SecondReader  another model call compares each line with its page
                  Verdict       "Accepted", or the problems to fix; ends the loop after three tries
"""

import re
import time
from dataclasses import replace
from pathlib import Path
from typing import Any, Dict, Tuple

from app.services import research_checks as checks
from app.services.research_draft import MAX_REJECTIONS, Research
from langchain.agents.middleware import AgentMiddleware, hook_config
from langchain.tools import tool
from langchain_core.messages import AIMessage, SystemMessage
from loguru import logger


MAX_TURNS = 14
DRAFT_TOOLS = ("submit_draft", "revise_draft")


def turns(messages: list) -> int:
    return sum(isinstance(message, AIMessage) for message in messages)


def load_skill(folder: Path) -> Tuple[str, Dict[str, str]]:
    """The rules in SKILL.md, and its reference files by the path that SKILL.md links to."""
    text = (folder / "SKILL.md").read_text()
    header = re.match(r"---\n(.*?)\n---\n", text, re.DOTALL)
    if not header or not re.search(rf"^name: {re.escape(folder.name)}$", header[1], re.MULTILINE):
        raise ValueError(f"{folder}/SKILL.md needs a header with name: {folder.name}")
    references = {str(path.relative_to(folder)): path.read_text() for path in sorted(folder.glob("references/*.md"))}
    return text[header.end() :].strip(), references


class Skill(AgentMiddleware):
    """Gives the model a skill. Every run needs these rules, so SKILL.md is always loaded; the model opens a reference file
    when the rules point to it."""

    def __init__(self, folder: Path):
        super().__init__()
        self.rules, references = load_skill(folder)

        @tool
        def read_skill_file(name: str) -> str:
            """Read a reference file of the research rules, such as "references/documents.md"."""
            return references.get(name) or f"No such file. There are: {', '.join(references)}"

        self.tools = [read_skill_file]

    async def awrap_model_call(self, request, handler):
        content = [*request.system_message.content_blocks, {"type": "text", "text": self.rules}]
        return await handler(request.override(system_message=SystemMessage(content=content)))


class Limits(AgentMiddleware):
    """Ends the loop, and keeps enough turns and time to hand in a draft."""

    @hook_config(can_jump_to=["end"])
    async def abefore_model(self, state, runtime):
        return {"jump_to": "end"} if runtime.context.done or turns(state["messages"]) >= MAX_TURNS else None

    async def awrap_model_call(self, request, handler):
        run: Research = request.runtime.context
        short = turns(request.messages) >= MAX_TURNS - MAX_REJECTIONS or time.monotonic() >= run.wrap_up_at
        submit = "revise_draft" if run.draft else "submit_draft"
        started = time.monotonic()
        response = await handler(request.override(tool_choice=submit if short else "required"))
        calls = [call["name"] for message in response.result for call in getattr(message, "tool_calls", [])]
        written = sum((getattr(message, "usage_metadata", None) or {}).get("output_tokens", 0) for message in response.result)
        logger.info(
            f"Research turn {turns(request.messages) + 1}: {time.monotonic() - started:.0f}s, {written} tokens written, {', '.join(calls)}"
        )
        return response


class DraftHook(AgentMiddleware):
    """Runs after submit_draft and revise_draft. The last hook in the agent's list runs first, right after the tool."""

    async def awrap_tool_call(self, request, handler):
        message = await handler(request)
        run: Research = request.runtime.context
        if request.tool_call["name"] not in DRAFT_TOOLS or message.status == "error" or run.draft is None:
            return message
        reply = await self.after_draft(run)
        return message.model_copy(update={"content": reply}) if reply else message

    async def after_draft(self, run: Research) -> Any:
        raise NotImplementedError


class CodeChecks(DraftHook):
    async def after_draft(self, run: Research) -> None:
        run.draft = checks.tidy(run.draft)
        run.problems = checks.check_draft(run.draft, run)
        checks.check_quotes(run)
        run.shared_steps = checks.shared_steps(run)


class SecondReader(DraftHook):
    async def after_draft(self, run: Research) -> None:
        started = time.monotonic()
        await checks.second_read(run)
        logger.info(f"Research second reader: {time.monotonic() - started:.0f}s, {len(run.unproven)} lines not proven")
        if run.double_checked:  # used if time runs out in the middle of a later check
            run.last_checked = replace(run, problems=dict(run.problems), last_checked=None)


class Verdict(DraftHook):
    async def after_draft(self, run: Research) -> str:
        for name, advice in checks.reminders(run).items():
            run.problems.setdefault(name, advice)
        if not run.problems:
            run.done = True
            return "Accepted"
        run.rejections += 1
        run.done = run.rejections >= MAX_REJECTIONS
        return "Fix these with revise_draft:\n" + "\n".join(f"- {name}: {text}" for name, text in run.problems.items())
