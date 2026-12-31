"""Does naming a town put the right schemes first? Real agent, development data, answers written down beforehand.

`ask` sends each question to the checked-out agent and records its first search: the text and the town. Run it on two
commits for a before and an after. `score` ranks those searches with the checked-out search code and marks the first
five schemes against the answer key. It saves nothing to Firestore. See BENCHMARK_README.md.
"""

import argparse
import json
import os
import subprocess
import sys
import time
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from unittest.mock import patch
from uuid import uuid4


# Schemes that share no word with a question tie, and NumPy orders ties by processor. This is the order on Cloud Run.
os.environ.setdefault("NPY_DISABLE_CPU_FEATURES", "AVX512F AVX512CD AVX512_SKX AVX512_CLX AVX512_CNL AVX512_ICL")

SCRIPTS = Path(__file__).resolve().parent
CASES = SCRIPTS / "eval_cases" / "2026_town_search.json"
ANSWERS = SCRIPTS / "eval_cases" / "2026_town_search_answers.json"
GRID = [(boost, drop) for boost in (0, 0.05, 0.1, 0.15) for drop in (0, 0.1, 0.12, 0.15, 0.2, 0.3)]
MARKS = ("right", "partly", "elsewhere", "wrong need")
KINDS_WITH_TOWN = ("town", "language", "neighbourhood")


def load_development():
    from dotenv import load_dotenv

    functions = SCRIPTS.parent / "functions"
    load_dotenv(functions / ".env", override=True)
    if os.getenv("FB_PROJECT_ID") != "schemessg-v3-dev":
        raise SystemExit("Load the development config before running the eval.")
    sys.path.insert(0, str(functions))


def mark(card_id, answers, town):
    """What a scheme is worth to someone in `town`: the right help, some help, help too far away, or the wrong kind."""
    answer = answers.get(card_id)
    if not answer:
        return "wrong need"
    if town and answer["reach"] in ("travel", "local") and town not in answer["towns"]:
        return "elsewhere"
    if town and answer["reach"] == "unknown":
        return "partly"
    return "right" if answer["fit"] == 2 else "partly"


def summarize(rows):
    """`rows` are (question, its answer key, its first five scheme ids)."""
    total, marks = len(rows), Counter()
    right = near = near_possible = national = national_possible = far = 0
    for case, answers, cards in rows:
        kinds = [mark(card, answers, case["town"]) for card in cards]
        marks.update(kinds)
        right += "right" in kinds
        far += "elsewhere" in kinds
        best = {card for card, answer in answers.items() if answer["fit"] == 2}
        everywhere = {card for card in best if answers[card]["reach"] == "everyone"}
        nearby = {card for card in best if case["town"] in answers[card]["towns"]}
        national_possible += bool(everywhere)
        national += bool(everywhere & set(cards))
        near_possible += bool(nearby)
        near += bool(nearby & set(cards))
    return {
        "questions": total,
        "a right scheme in the first five": right,
        "a right scheme nearby, where one exists": f"{near} of {near_possible}",
        "a right scheme open to everyone, where one exists": f"{national} of {national_possible}",
        "a scheme too far away in the first five": far,
        "average five": {kind: round(marks[kind] / total, 2) for kind in MARKS} if total else {},
    }


def ask(path, cases):
    load_development()
    from agent import engine
    from langchain_core.messages import AIMessage, HumanMessage, ToolMessage
    from search import QueryHandler

    searches, histories = {}, {}

    def record(_handler, params):
        searches[params.session_id] = {"queries": params.queries, "town": getattr(params, "town", None)}
        return {
            "session_id": params.session_id,
            "docID": "eval",
            "data": [],
            "requested_target": None,
            "shortfall": False,
        }

    def first_search(message, history):
        for wait in (5, 15, 30, 60, None):
            session = f"town-eval-{uuid4()}"
            histories[session] = history
            stream = engine.stream_chat_events(message, session)
            try:
                for _event in stream:
                    if session in searches:
                        break
                return searches.get(session) or {"queries": [], "town": None}
            except Exception as error:
                if wait is None:
                    return {"queries": [], "town": None, "error": f"{type(error).__name__}: {error}"[:300]}
                time.sleep(wait)
            finally:
                stream.close()

    def run(case):
        history = []
        for message in case.get("history", []):
            args = {key: value for key, value in first_search(message, history).items() if value}
            call = {"name": "search_schemes", "args": args, "id": uuid4().hex}
            history = [
                *history,
                HumanMessage(message),
                AIMessage("", tool_calls=[call]),
                ToolMessage("12 schemes found.", tool_call_id=call["id"]),
                AIMessage("Here are some places that can help. Would you like more details on any of them?"),
            ]
        return {"id": case["id"], **first_search(case["question"], history)}

    graph = engine.RouterAgentGraph()
    with (
        patch.object(engine, "RouterAgentGraph", return_value=graph),
        patch.object(engine, "restore_messages_state", lambda _graph, session: {"messages": [*histories[session]]}),
        patch.object(QueryHandler, "predict_for_agent", record),
        ThreadPoolExecutor(6) as pool,
    ):
        rows = list(pool.map(run, cases))
    commit = os.getenv("EVAL_COMMIT") or subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=SCRIPTS, text=True)
    path.write_text(json.dumps({"commit": commit.strip(), "rows": rows}, indent=1, ensure_ascii=False) + "\n")
    print(f"{len(rows)} asked, {sum(bool(row.get('error')) for row in rows)} failed, {path}")


def ranker(queries):
    """The live search code with each question's schemes read once, so that settings can be compared quickly."""
    from integrations import FirebaseManager
    from search import PredictParams, QueryHandler, SearchModel, scorers

    handler = QueryHandler(FirebaseManager())
    model, catalogue = handler.search_model, {}
    fetch = SearchModel.fetch_schemes_batch

    def fetch_once(self, ids, trace_id=None):
        if missing := [scheme_id for scheme_id in ids if scheme_id not in catalogue]:
            catalogue.update({scheme["scheme_id"]: scheme for scheme in fetch(self, missing)})
        return [catalogue[scheme_id] for scheme_id in ids if scheme_id in catalogue]

    with patch.object(SearchModel, "fetch_schemes_batch", fetch_once), ThreadPoolExecutor(16) as pool:
        model.search(queries[0])
        ranked = dict(zip(queries, pool.map(lambda query: model.rank(query, model.search(query)), queries)))

    def first_five(search, setting=None):
        boost, drop = setting or (scorers.TOWN_BOOST, scorers.OTHER_TOWN_DROP)
        with (
            patch.object(scorers, "TOWN_BOOST", boost),
            patch.object(scorers, "OTHER_TOWN_DROP", drop),
            patch.object(SearchModel, "search", lambda _self, query, **_options: ranked[query]),
            patch.object(SearchModel, "rank", lambda _self, _query, results: results),
            patch.object(QueryHandler, "save_llm_query", return_value="eval"),
        ):
            params = PredictParams(queries=search["queries"], town=search["town"])
            return [scheme["scheme_id"] for scheme in handler.predict_for_agent(params)["data"][:5]]

    return first_five


def score(paths, cases, answers):
    load_development()
    runs = {}  # runs of one commit count together
    for path in paths:
        run = json.loads(path.read_text())
        runs.setdefault(run["commit"][:8], []).extend(run["rows"])
    # Every other question of each kind picks the setting. The rest only test it.
    picks = {case["id"] for kind in KINDS_WITH_TOWN for case in [c for c in cases if c["kind"] == kind][::2]}
    cases = {case["id"]: case for case in cases}
    texts = [query for rows in runs.values() for row in rows if cases[row["id"]]["need"] for query in row["queries"]]
    first_five = ranker(list(dict.fromkeys(texts)))

    shown = {commit: Counter() for commit in runs}  # how often each best scheme makes the first five
    for commit, rows in runs.items():
        judged = [(cases[row["id"]], row) for row in rows if cases[row["id"]]["need"] and row["queries"]]
        groups = {
            "all with a town": [(case, row) for case, row in judged if case["town"]],
            "half that picks the setting": [(case, row) for case, row in judged if case["id"] in picks],
            "half that tests it": [(case, row) for case, row in judged if case["town"] and case["id"] not in picks],
            **{
                kind: [(case, row) for case, row in judged if case["kind"] == kind]
                for kind in (*KINDS_WITH_TOWN, "no town")
            },
        }

        def show(label, group, setting=None):
            result = summarize([(case, answers[case["need"]], first_five(row, setting)) for case, row in group])
            print(f"{label}: " + " | ".join(f"{name} {value}" for name, value in result.items()))

        for case, row in judged:
            key, town = answers[case["need"]], case["town"]
            best = [card for card in first_five(row) if town and mark(card, key, town) == "right"]
            shown[commit].update((case["need"], key[card]["name"]) for card in best)
        print(f"\n# {commit}")
        if any(row["town"] for row in rows):
            understood = sum(row["town"] == cases[row["id"]]["town"] for row in rows)
            print(f"town understood: {understood} of {len(rows)}")
        for label, group in groups.items():
            show(label, group)
        if any(row["town"] for row in rows):
            for setting in GRID:
                show(f"up {setting[0]}, down {setting[1]}", groups["half that picks the setting"], setting)

    if len(shown) > 1:
        before, after = list(shown.values())[0], list(shown.values())[-1]
        print("\n# best schemes that lost a place in the first five most often, first commit to last")
        for scheme in sorted(before | after, key=lambda scheme: after[scheme] - before[scheme])[:15]:
            print(f"{' | '.join(scheme)}: {before[scheme]} to {after[scheme]}")


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("action", choices=["ask", "score"])
    parser.add_argument("paths", nargs="+", type=Path, help="where `ask` writes, or what `score` reads")
    args = parser.parse_args()
    cases = json.loads(CASES.read_text())
    if args.action == "ask":
        ask(args.paths[0], cases)
    else:
        score(args.paths, cases, json.loads(ANSWERS.read_text()))


if __name__ == "__main__":
    main()
