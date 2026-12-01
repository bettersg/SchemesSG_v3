import importlib.util
import sys
from pathlib import Path

import pytest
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


def test_crisis_support_lists_every_crisis_line():
    payload = load_skill._build_skills_payload("crisis_support")

    assert set(payload["skills"]) == {"crisis_support"}
    for line in load_skill.CRISIS_LINES:
        assert f"{line['name']}: {line['phone']}" in payload["skills"]["crisis_support"]


def test_all_bundle_leaves_out_crisis_support():
    # "all" must not pin the crisis lines on ordinary chats.
    assert "crisis_support" not in load_skill._build_skills_payload("all")["skills"]


@pytest.mark.parametrize("skill", ["crisis_support", "draft_email", "all"])
def test_only_crisis_support_pins_the_crisis_lines(monkeypatch, skill):
    events = []
    monkeypatch.setattr(load_skill, "get_stream_writer", lambda: events.append)

    load_skill._load_skills_sync(skill)

    expected = [{"type": "crisis_support", "data": {"lines": list(load_skill.CRISIS_LINES)}}]
    assert events == (expected if skill == "crisis_support" else [])


def test_crisis_support_still_loads_without_a_stream_writer(monkeypatch):
    def no_writer():
        raise RuntimeError("Called get_config outside of a runnable context")

    monkeypatch.setattr(load_skill, "get_stream_writer", no_writer)

    assert "crisis_support" in load_skill._load_skills_sync("crisis_support")["skills"]
