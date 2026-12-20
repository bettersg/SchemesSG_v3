"""Agent labelling: export unlabelled texts in batches, read labels back.

Labels are produced by a Claude Code agent in-session using prompts/labels.md.
They are cached by text hash in <data>/labels/<task>.csv (outside the repo), so
the January re-run only labels new texts.

    python -m schemes_analytics.labels todo --task needs --data ~/schemes-analytics-data
    # agent writes <data>/labels/needs.csv with columns: hash,label
"""

from __future__ import annotations

import argparse
from pathlib import Path

import pandas as pd

from .pipeline import build, load_raw, text_hash

TASKS = {
    # First text of every session: what the person asked for.
    "needs": "first_text",
    # The first follow-up question (legacy: first chat message; v4: second user message).
    "chat_intent": "followup_text",
    # Low-scoring first texts: what the catalogue may be missing.
    "unmet": "first_text",
    # First text in the portal taxonomy (scheme type and profile), for demand vs supply.
    "portal": "first_text",
    # Each agency once: government or not.
    "agency_type": "agency",
}


def followups(tables) -> pd.DataFrame:
    """One row per session that asked a follow-up, with that follow-up's text."""
    rows = []
    for r in tables.sessions[tables.sessions.has_followup].itertuples():
        text = r.followup_texts[0] if len(r.followup_texts) else ""
        if text:
            rows.append({"id": r.id, "era": r.era, "ts": r.ts, "followup_text": text})
    out = pd.DataFrame(rows)
    if not out.empty:
        out["hash"] = out.followup_text.map(text_hash)
    return out


def candidates(tables, task: str) -> pd.DataFrame:
    if task in ("needs", "portal"):
        df = tables.sessions[["hash", "first_text"]].rename(columns={"first_text": "text"})
    elif task == "chat_intent":
        f = followups(tables)
        df = f[["hash", "followup_text"]].rename(columns={"followup_text": "text"}) if not f.empty else f
    elif task == "unmet":
        low = low_score_sessions(tables)
        df = low[["hash", "first_text"]].rename(columns={"first_text": "text"})
    elif task == "agency_type":
        names = pd.concat([tables.recs.agency, tables.schemes.agency]).str.strip()
        names = names[names != ""].drop_duplicates()
        df = pd.DataFrame({"hash": names.map(text_hash), "text": names})
    else:
        raise ValueError(task)
    return df.drop_duplicates("hash")


def low_score_sessions(tables, quantile: float = 0.1) -> pd.DataFrame:
    """Legacy sessions whose top result scored in the bottom decile of its year (scores are not comparable across eras)."""
    s = tables.searches[tables.searches.valid & (tables.searches.source == "userQuery")].copy()
    s["year"] = s.ts.dt.year
    cut = s.groupby("year").top1_score.transform(lambda x: x.quantile(quantile))
    low_ids = set(s.loc[s.top1_score <= cut, "id"])
    return tables.sessions[tables.sessions.id.isin(low_ids)]


def load_labels(data_dir: Path, task: str) -> pd.DataFrame:
    """Read <task>.csv and any <task>.<part>.csv files (parallel labellers), skipping gold files."""
    folder = Path(data_dir).expanduser() / "labels"
    parts = [p for p in folder.glob(f"{task}*.csv") if p.stem.split(".")[0] == task and ".gold" not in p.stem]
    if not parts:
        return pd.DataFrame(columns=["hash", "label"])
    df = pd.concat([pd.read_csv(p, dtype=str, keep_default_na=False)[["hash", "label"]] for p in parts])
    return df.drop_duplicates("hash", keep="last")


def agreement(data_dir: Path, task: str) -> str:
    """Share of gold rows where the agent's main label matches the hand label."""
    gold_path = Path(data_dir).expanduser() / "labels" / f"{task}.gold.csv"
    if not gold_path.exists():
        return f"no gold file at {gold_path}"
    gold = pd.read_csv(gold_path, dtype=str, keep_default_na=False)[["hash", "label"]]
    gold = gold[gold.label != ""]
    x = gold.merge(load_labels(data_dir, task), on="hash", suffixes=("_gold", "_agent"))
    main = x.label_agent.str.split("|").str[0] == x.label_gold.str.split("|").str[0]
    return f"{task}: {main.mean() * 100:.0f}% agreement on main label (n={len(x)})"


def main() -> None:
    p = argparse.ArgumentParser()
    p.add_argument("cmd", choices=["todo", "status", "sample", "agree"])
    p.add_argument("--task", choices=list(TASKS), required=True)
    p.add_argument("--data", default=str(Path.home() / "schemes-analytics-data"))
    p.add_argument("--batch", type=int, default=400)
    a = p.parse_args()
    data = Path(a.data).expanduser()
    tables = build(load_raw(data / "raw"))
    cand = candidates(tables, a.task)
    done = set(load_labels(data, a.task).hash)
    todo = cand[~cand.hash.isin(done)]
    print(f"{a.task}: {len(cand)} unique texts, {len(done)} labelled, {len(todo)} to do")
    if a.cmd == "sample":
        out = data / "labels" / f"{a.task}.gold.todo.csv"
        cand.sample(min(200, len(cand)), random_state=2026).assign(label="").to_csv(out, index=False)
        print("hand-label the `label` column, then save as", data / "labels" / f"{a.task}.gold.csv", "<-", out)
    if a.cmd == "agree":
        print(agreement(data, a.task))
    if a.cmd == "todo" and len(todo):
        out = data / "labels" / "todo"
        out.mkdir(parents=True, exist_ok=True)
        for i in range(0, len(todo), a.batch):
            path = out / f"{a.task}_{i // a.batch:03d}.csv"
            todo.iloc[i : i + a.batch].to_csv(path, index=False)
            print("batch", path)


if __name__ == "__main__":
    main()
