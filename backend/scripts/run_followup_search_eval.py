"""Does chat search again when someone brings up a new need or person, and keep the results while they discuss them?

Plays each conversation in eval_cases/2026_followup_search.json through the checked-out agent on development data, and
asks its last message several times after the same earlier messages. Run it on two commits with the same --histories
folder for a before and an after. It makes one model call at a time, and saves nothing to Firestore.
See BENCHMARK_README.md.
"""

import argparse
import json
import re
import sys
import time
from collections import Counter
from pathlib import Path
from unittest.mock import patch
from uuid import uuid4


SCRIPTS = Path(__file__).resolve().parent
CASES = SCRIPTS / "eval_cases" / "2026_followup_search.json"
SEARCHES_AGAIN = ("new need", "different person")
KEEPS_RESULTS = ("narrows", "asks about a scheme")


def mark(case, turn):
    """What went wrong with the last message's turn. An empty list is a pass."""
    if turn["error"]:
        return [turn["error"]]
    searches = turn["searches"]
    if case["kind"] in KEEPS_RESULTS:
        if searches:
            return ["searched again"]
        return [] if turn["cards"] or case["kind"] != "narrows" else ["the cards were not narrowed"]
    if not searches:
        return ["did not search"]
    text = " ".join(query for search in searches for query in search["queries"])
    wrong = [f"search leaves out {words}" for words in case.get("says", []) if not re.search(words, text, re.I)]
    if "leaves_out" in case and (kept := re.search(case["leaves_out"], text, re.I)):
        wrong.append(f"search keeps '{kept[0]}' from before")
    towns = {search.get("town") for search in searches}
    if "town" in case and towns != {case["town"]}:
        wrong.append(f"town is {', '.join(map(str, towns))}, not {case['town']}")
    if not turn["cards"]:
        wrong.append("no new cards")
    return wrong


def summarize(rows, cases):
    """Passes for each kind of message, and what went wrong in the rest."""
    asked, passed, wrong = Counter(), Counter(), []
    for row in rows:
        case = cases[row["id"]]
        found = mark(case, row)
        asked[case["kind"]] += 1
        passed[case["kind"]] += not found
        if found:
            wrong.append(f"{row['id']} {row['try']}: {'; '.join(found)}")
    return {kind: f"{passed[kind]} of {asked[kind]}" for kind in asked}, wrong


def ask(message, history):
    """One turn of the real agent. Returns what it did and the conversation so far."""
    from agent.engine import TURN_DEADLINE_S
    from agent.router import RouterAgentGraph
    from agent.tools.search import SchemeSearchToolInput
    from langchain_core.messages import AIMessage, HumanMessage

    graph = RouterAgentGraph(firestore_client=None).graph  # a new one each time, because it caches its answers
    messages, cards, error, started = [], None, None, time.perf_counter()
    try:
        for mode, data in graph.stream(
            {"messages": [*history, HumanMessage(message)]},
            config={"configurable": {"thread_id": f"followup-eval-{uuid4()}"}},
            stream_mode=["custom", "values"],
        ):
            if mode == "values":
                messages = data["messages"]
            elif data.get("type") == "schemes_update":
                cards = [scheme["scheme"] for scheme in data["data"]["schemes"]]
    except Exception as problem:
        error = f"{type(problem).__name__}: {problem}"[:300]
        if "429" in error:
            raise SystemExit(f"The model's limit is used up. Run this again later: finished turns are kept.\n{error}")
    seconds = round(time.perf_counter() - started, 1)
    answer = messages[-1].content if messages and isinstance(messages[-1], AIMessage) else ""
    if not error:
        error = "no answer" if not answer else f"took {seconds}s" if seconds > TURN_DEADLINE_S else None
    calls = [call for m in messages[len(history) + 1 :] if isinstance(m, AIMessage) for call in m.tool_calls]
    turn = {
        "message": message,
        "tools": [call["name"] for call in calls],
        "searches": [
            SchemeSearchToolInput(**call["args"]).model_dump(include={"queries", "town"})  # as the search uses them
            for call in calls
            if call["name"] == "search_schemes"
        ],
        "cards": cards,
        "answer": answer,
        "error": error,
        "seconds": seconds,
    }
    return turn, messages


def earlier_messages(case, path):
    """The conversation up to its last message, played once and then kept, with the search results it refers to."""
    import run_agent_eval
    from langchain_core.messages import messages_from_dict, messages_to_dict

    if not path.exists():
        history, turns = [], []
        for message in case["turns"][:-1]:
            turn, history = ask(message, history)
            turns.append(turn)
            if turn["error"]:
                raise SystemExit(f"{case['id']}: '{message}' failed: {turn['error']}")
        text = json.dumps(messages_to_dict(history), ensure_ascii=False)
        results = {key: value for key, value in run_agent_eval._EVAL_RESULTS.items() if key in text}
        saved = {"turns": turns, "messages": json.loads(text), "results": results}
        path.write_text(json.dumps(saved, ensure_ascii=False))
    saved = json.loads(path.read_text())
    run_agent_eval._EVAL_RESULTS.update(saved["results"])
    return messages_from_dict(saved["messages"])


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output", type=Path, help="JSON lines, one for each time a last message was asked")
    parser.add_argument("--histories", type=Path, required=True, help="folder for the earlier messages")
    parser.add_argument("--times", type=int, default=3)
    parser.add_argument("--only", nargs="+", help="ids of the conversations to run")
    args = parser.parse_args()

    sys.path[:0] = [str(SCRIPTS), str(SCRIPTS.parent / "functions")]
    import run_agent_eval

    run_agent_eval.load_environment("dev")
    from agent.followup import FollowupSubgraph
    from agent.tools import filter_rerank
    from langchain_core.messages import AIMessage
    from search import QueryHandler

    def save_search(handler, query, session, schemes):
        return run_agent_eval.save_eval_query(handler, query, session, handler._sanitize_for_firestore(schemes))

    def no_suggestions(_self, _state):  # nothing here reads them, and each one is a model call
        return {"messages": [AIMessage("{}")]}

    cases = {case["id"]: case for case in json.loads(CASES.read_text())}
    args.histories.mkdir(parents=True, exist_ok=True)
    rows = [json.loads(line) for line in args.output.read_text().splitlines()] if args.output.exists() else []
    done = {(row["id"], row["try"]) for row in rows}
    with (
        patch.object(QueryHandler, "save_llm_query", save_search),
        patch.object(filter_rerank, "_retrieve_search_results_by_doc_id", run_agent_eval.retrieve_eval_results),
        patch.object(filter_rerank, "_save_filtered_reranked_schemes", run_agent_eval.save_eval_rerank),
        patch.object(FollowupSubgraph, "followup_bot", no_suggestions),
        args.output.open("a") as output,
    ):
        for name in args.only or cases:
            todo = [n for n in range(1, args.times + 1) if (name, n) not in done]
            history = earlier_messages(cases[name], args.histories / f"{name}.json") if todo else []
            for n in todo:
                turn, _ = ask(cases[name]["turns"][-1], history)
                rows.append({"id": name, "try": n, **turn})
                print(json.dumps(rows[-1], ensure_ascii=False), file=output, flush=True)
                print(f"{name} {n}: {'; '.join(mark(cases[name], turn)) or 'passed'}", flush=True)
    passes, wrong = summarize(rows, cases)
    print("\n".join(["", *wrong, *(f"{kind}: {count} passed" for kind, count in passes.items())]))


if __name__ == "__main__":
    main()
