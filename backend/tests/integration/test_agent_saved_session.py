"""A chat session saved by FirestoreChatSaver loads again after a turn cut off mid-way (#528).

The follow-up step is a subgraph that writes its own checkpoints. A turn cut right after it
used to leave the session's latest pointer on the subgraph's checkpoint, and every later
message then failed with KeyError 'checkpoint_ns'. Runs the real router graph over the fake
Firestore; only the models are stubs.
"""

from unittest import mock
from uuid import uuid4

import agent.engine as engine
from agent.firestore_saver import FirestoreChatSaver
from langchain_core.messages import AIMessage
from langgraph.checkpoint.base import empty_checkpoint

from tests.fakes import FakeFirestore


# Checkpoint ids are UUIDs: LangGraph derives task ids from them.
MAIN, FOLLOWUPS = str(uuid4()), str(uuid4())


class _AnswerLLM:
    def bind_tools(self, *_args, **_kwargs):
        return self

    def invoke(self, *_args, **_kwargs):
        return AIMessage(content="Here is help with rent.")


class _NoFollowupsLLM:
    def invoke(self, *_args, **_kwargs):
        return AIMessage(content="{}")


def _manager(llm):
    class Manager:
        def __init__(self, *_args, **_kwargs):
            pass

        def modify_llm(self, **_kwargs):
            pass

        def get_llm(self):
            return llm()

    return Manager


def _checkpoint(checkpoint_id):
    checkpoint = empty_checkpoint()
    checkpoint["id"] = checkpoint_id
    return checkpoint


def test_a_followup_subgraph_checkpoint_does_not_become_the_sessions_latest():
    saver = FirestoreChatSaver(client=FakeFirestore())
    saver.put({"configurable": {"thread_id": "s1", "checkpoint_ns": ""}}, _checkpoint(MAIN), {"source": "loop", "step": 1, "parents": {}}, {})
    saver.put(
        {"configurable": {"thread_id": "s1", "checkpoint_ns": "followup_subgraph:task-1"}},
        _checkpoint(FOLLOWUPS),
        {"source": "loop", "step": 1, "parents": {"": MAIN}},
        {},
    )

    saved = saver.get_tuple({"configurable": {"thread_id": "s1"}})

    assert saved.checkpoint["id"] == MAIN
    # The full config, as LangGraph expects back from a saver.
    assert saved.config["configurable"] == {"thread_id": "s1", "checkpoint_ns": "", "checkpoint_id": MAIN}


def test_a_session_left_on_a_followup_checkpoint_still_answers(mocker):
    firestore = FakeFirestore()
    saver = FirestoreChatSaver(client=firestore)
    # A session stuck before this fix: its latest pointer names a follow-up subgraph checkpoint.
    saver.put(
        {"configurable": {"thread_id": "stuck", "checkpoint_ns": "followup_subgraph:task-1"}},
        _checkpoint(FOLLOWUPS),
        {"source": "loop", "step": 1, "parents": {"": MAIN}},
        {},
    )
    firestore.collection("chatHistory").document("stuck").set({"latest_checkpoint_id": FOLLOWUPS}, merge=True)
    mocker.patch.object(engine, "FirebaseManager", return_value=mocker.Mock(firestore_client=firestore))

    with (
        mock.patch("agent.router.LLMManager", _manager(_AnswerLLM)),
        mock.patch("agent.followup.LLMManager", _manager(_NoFollowupsLLM)),
    ):
        events = list(engine.stream_chat_events("Help me pay rent this month", "stuck"))

    assert "Here is help with rent." in "".join(e["data"]["text"] for e in events if e.get("type") == "text")
    assert events[-1]["type"] == "done"
