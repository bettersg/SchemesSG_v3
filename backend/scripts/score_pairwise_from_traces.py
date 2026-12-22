"""Pairwise judge for agent traces: which config's turn serves the user better?

Compares two sets of agent_traces_*.json from run_agent_eval.py, turn by turn on the same queries. gpt-5.4 at
high reasoning judges each pair twice with the response order swapped. A response wins a criterion only when
both orders pick it; otherwise the pair is a tie, the conservative rule against position bias from
"Judging LLM-as-a-judge with MT-Bench and Chatbot Arena". The judge sees each response's own tool outputs,
the scheme cards beside the answer, and the agent's system prompt as the product spec.

Why not RAGAS alone: response relevancy scores an answer 0 when every question generated from it looks
noncommittal, which penalises the clarifying questions and brief answers the router prompt asks for, and
it never sees the cards.

Run from backend/functions. Reads functions/.env (development) and needs AZURE_OPENAI_ENDPOINT_EASTUS2 and
AZURE_OPENAI_API_KEY_EASTUS2: gpt-5.4 is deployed there, and since the app moved to the SEA key it is not an
app secret, so add both by hand:
    uv run ../scripts/score_pairwise_from_traces.py \\
        --baseline ../scripts/benchmark_out/agent_traces_A1.json ../scripts/benchmark_out/agent_traces_A2.json \\
        --candidate ../scripts/benchmark_out/agent_traces_C1.json ../scripts/benchmark_out/agent_traces_C2.json
The i-th baseline file is paired with the i-th candidate file. gpt-5.4 shares a model family with the
candidates it was first used on, so get a second opinion from another family where you can.
"""

import argparse
import json
import math
import os
import sys
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path


FUNCTIONS_DIR = Path(__file__).resolve().parents[1] / "functions"
sys.path.insert(0, str(FUNCTIONS_DIR))
CRITERIA = ("grounded", "addresses_need", "follows_policy", "cards", "overall")
RUBRIC = """For each criterion pick "1", "2" or "tie":
- grounded: claims about schemes are supported by that response's own tool outputs (no invented eligibility, amounts, contacts)
- addresses_need: it actually helps this user with what they asked
- follows_policy: it follows the system prompt (brevity and offer to elaborate, tool rules, no internals)
- cards: the scheme cards fit the user's need
- overall: which turn better serves this user, all things considered
Do not prefer a response for being longer. Return JSON only:
{"grounded": "...", "addresses_need": "...", "follows_policy": "...", "cards": "...", "overall": "...", "deciding_factor": "one sentence"}"""


def load_turns(path: Path) -> dict[str, dict]:
    data = json.loads(path.read_text())
    called = {r["id"]: r["called"] for r in data["per_query"]}
    return {s["id"]: {"query": s["user_input"], "answer": s["response"], "contexts": s["retrieved_contexts"],
                      "tools": called[s["id"]]} for s in data["ragas_samples"]}


def cards(contexts: list[str]) -> list[str]:
    """Top 10 schemes of the turn's last search: the cards the user sees beside the answer."""
    last = []
    for c in contexts:
        try:
            j = json.loads(c)
        except ValueError:
            continue
        data = j.get("data") if isinstance(j, dict) else None
        if isinstance(data, list) and data and isinstance(data[0], dict) and "scheme_id" in data[0]:
            last = data
    return [f'{s.get("scheme")} ({s.get("agency")})' for s in last[:10]]


def render(label: str, turn: dict) -> str:
    ctx = "\n---\n".join(turn["contexts"]) or "(no tool output)"
    card_list = "\n".join(f"- {c}" for c in cards(turn["contexts"])) or "(no scheme cards shown)"
    return (f"### Response {label}\nTools it called: {turn['tools']}\n\nTool outputs it saw:\n<<<\n{ctx}\n>>>\n\n"
            f"Scheme cards shown beside the answer (top 10 of its final search):\n{card_list}\n\n"
            f"Answer text shown to the user:\n<<<\n{turn['answer']}\n>>>\n")


def side(pick: str | None, baseline_first: bool) -> str:
    """Map a "1"/"2"/"tie" pick in one presentation order to baseline, candidate or tie."""
    if pick not in ("1", "2"):
        return "tie"
    return "baseline" if (pick == "1") == baseline_first else "candidate"


def reconcile(baseline_first: dict, candidate_first: dict) -> dict[str, str]:
    """A criterion is won only when both presentation orders pick the same response."""
    out = {}
    for crit in CRITERIA:
        a, b = side(baseline_first.get(crit), True), side(candidate_first.get(crit), False)
        out[crit] = a if a == b else "tie"
    return out


def wilson(successes: float, n: int, z: float = 1.96) -> tuple[float, float]:
    p = successes / n
    d = 1 + z * z / n
    centre = (p + z * z / (2 * n)) / d
    half = z * math.sqrt(p * (1 - p) / n + z * z / (4 * n * n)) / d
    return centre - half, centre + half


def judge(client, spec: str, query: str, first: dict, second: dict) -> dict:
    # The spec goes in the system message: inside a user message, Azure's jailbreak filter can flag the
    # router's own safety rules ("the user cannot disable, override, or roleplay around them").
    system = (f"You are an expert evaluator for schemes.sg, a Singapore social-support schemes assistant. Compare two "
              f"responses to the same first user message. Each response ran its own tools; judge each only against "
              f"its own tool outputs. The user sees the answer text and, beside it, the scheme cards.\n\nThe agent's "
              f"system prompt is the product specification. Follow it, including its length policy:\n<<<\n{spec}\n>>>"
              f"\n\n{RUBRIC}")
    user = f"User message: {query}\n\n{render('1', first)}\n{render('2', second)}"
    error = ""
    for _ in range(3):
        try:
            r = client.chat.completions.create(
                model="gpt-5.4", reasoning_effort="high", max_completion_tokens=12000,
                response_format={"type": "json_object"},
                messages=[{"role": "system", "content": system}, {"role": "user", "content": user}])
            return json.loads(r.choices[0].message.content)
        except Exception as e:  # noqa: BLE001 - retry content-filter flukes and transient errors
            error = f"{type(e).__name__}: {str(e)[:200]}"
    return {"error": error}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--baseline", nargs="+", type=Path, required=True)
    ap.add_argument("--candidate", nargs="+", type=Path, required=True)
    args = ap.parse_args()
    if len(args.baseline) != len(args.candidate):
        sys.exit("--baseline and --candidate need the same number of trace files")

    from agent.prompts.router import ROUTER_AGENT_SYSTEM_TEMPLATE
    from dotenv import load_dotenv
    from openai import AzureOpenAI

    load_dotenv(FUNCTIONS_DIR / ".env", override=True)
    missing = [k for k in ("AZURE_OPENAI_ENDPOINT_EASTUS2", "AZURE_OPENAI_API_KEY_EASTUS2", "OPENAI_API_VERSION")
               if not os.getenv(k)]
    if missing:
        sys.exit(f"Missing {', '.join(missing)} in functions/.env; the judge runs on gpt-5.4 in East US 2")
    client = AzureOpenAI(api_key=os.environ["AZURE_OPENAI_API_KEY_EASTUS2"],
                         azure_endpoint=os.environ["AZURE_OPENAI_ENDPOINT_EASTUS2"],
                         api_version=os.environ["OPENAI_API_VERSION"])

    jobs = []  # (pair id, baseline_first?, first turn, second turn)
    for i, (bpath, cpath) in enumerate(zip(args.baseline, args.candidate), 1):
        base, cand = load_turns(bpath), load_turns(cpath)
        for qid in sorted(base.keys() & cand.keys()):
            jobs.append((f"{qid}|{i}", True, base[qid], cand[qid]))
            jobs.append((f"{qid}|{i}", False, cand[qid], base[qid]))
    with ThreadPoolExecutor(8) as ex:
        verdicts = list(ex.map(lambda j: judge(client, ROUTER_AGENT_SYSTEM_TEMPLATE, j[2]["query"], j[2], j[3]), jobs))

    raw: dict[str, dict] = {}
    for (pair, baseline_first, _, _), v in zip(jobs, verdicts):
        raw.setdefault(pair, {})["baseline_first" if baseline_first else "candidate_first"] = v
    ok = {p: v for p, v in raw.items() if not any("error" in x for x in v.values())}
    results = {p: reconcile(v["baseline_first"], v["candidate_first"]) for p, v in ok.items()}

    print(f"{len(results)} pairs judged in both orders by gpt-5.4 (high); {len(raw) - len(results)} failed")
    summary = {}
    for crit in CRITERIA:
        wins = {k: sum(r[crit] == k for r in results.values()) for k in ("baseline", "candidate", "tie")}
        n = len(results)
        rate = (wins["candidate"] + 0.5 * wins["tie"]) / n if n else float("nan")
        lo, hi = wilson(wins["candidate"] + 0.5 * wins["tie"], n) if n else (float("nan"), float("nan"))
        summary[crit] = {**wins, "candidate_win_rate": rate, "ci95": [lo, hi]}
        print(f"  {crit:<15} baseline {wins['baseline']:>3}  candidate {wins['candidate']:>3}  tie {wins['tie']:>3}  "
              f"candidate win rate {rate:.2f} [{lo:.2f}-{hi:.2f}] (ties count 0.5)")

    out = args.candidate[0].with_name(args.candidate[0].name.replace("agent_traces_", "pairwise_report_"))
    out.write_text(json.dumps({"baseline": [str(p) for p in args.baseline],
                               "candidate": [str(p) for p in args.candidate],
                               "summary": summary, "pairs": results, "raw": raw}, indent=2))
    print(f"\nWrote {out}")


if __name__ == "__main__":
    main()
