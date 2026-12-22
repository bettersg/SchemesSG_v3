"""Turn the raw export into analysis tables.

Every number in the dashboard comes from `build()`; the funnel table is the
single place where row counts are reconciled.

Unit of analysis: a *session* = one person's visit to the tool.
- Legacy era (to Jun 2026): one valid `userQuery` search starts a session; a
  legacy chat with the same id counts as its follow-up questions.
- v4 era (from Jun 2026): one chat session (checkpoint schema) with at least one
  user message; the agent's own searches (`llmQuery`) are not sessions.
"""

from __future__ import annotations

import hashlib
import json
import re
from dataclasses import dataclass, field
from pathlib import Path

import pandas as pd

TZ = "Asia/Singapore"
CONFIG = Path(__file__).resolve().parents[1] / "config"
DEDUP_WINDOW = pd.Timedelta(minutes=10)
BURST_FACTOR = 10
BURST_MIN = 50
STOPLIST = {"hi", "hello", "test", "testing", "help", "help me", "hey", "asdf", "abc", "ok", "yes", "no", "care corner"}
STRUCTURED = re.compile(r"^\s*i am .{0,120}looking for", re.I)
POSTAL = re.compile(r"\b(?:singapore\s*)?\d{6}\b", re.I)
CJK = re.compile(r"[一-鿿]")
TAMIL = re.compile(r"[஀-௿]")


def text_hash(text: str) -> str:
    return hashlib.sha1(" ".join(str(text).lower().split()).encode()).hexdigest()[:16]


def _to_sgt(series: pd.Series) -> pd.Series:
    return pd.to_datetime(series, utc=True, errors="coerce", format="mixed").dt.tz_convert(TZ)


def is_noise(text: str) -> bool:
    t = " ".join(str(text).lower().split())
    if len(t) < 3 or t in STOPLIST:
        return True
    return not re.search(r"[a-z一-鿿஀-௿]{2,}", t)


def language(text: str) -> str:
    t = str(text)
    if CJK.search(t):
        return "Chinese"
    if TAMIL.search(t):
        return "Tamil"
    if any(ord(c) > 127 for c in t if c.isalpha()):
        return "Other non-English"
    return "English or Malay"


def burst_days(ts: pd.Series) -> set:
    """Days whose volume is > BURST_FACTOR x the trailing 28-day median (and > BURST_MIN)."""
    daily = ts.dt.date.value_counts().sort_index()
    if daily.empty:
        return set()
    full = daily.reindex(pd.date_range(daily.index.min(), daily.index.max()).date, fill_value=0)
    baseline = full.shift(1).rolling(28, min_periods=7).median().fillna(full.median())
    flagged = full[(full > BURST_FACTOR * baseline.clip(lower=1)) & (full > BURST_MIN)]
    return set(flagged.index)


def _excluded_ranges(source: str) -> list[tuple]:
    path = CONFIG / "exclusions.csv"
    if not path.exists():
        return []
    ex = pd.read_csv(path)
    ex = ex[ex.source == source]
    return [(pd.Timestamp(r.start).date(), pd.Timestamp(r.end).date()) for r in ex.itertuples()]


def _dedup(df: pd.DataFrame, text_col: str) -> pd.Series:
    """True for rows that repeat the same text within DEDUP_WINDOW of the previous copy."""
    key = df[text_col].map(text_hash)
    order = df.assign(_k=key).sort_values("ts")
    gap = order.groupby("_k").ts.diff()
    return (gap <= DEDUP_WINDOW).reindex(df.index).fillna(False)


def place_kind(text: str, terms: pd.DataFrame) -> str:
    t = " " + " ".join(str(text).lower().split()) + " "
    if POSTAL.search(t):
        return "postal code"
    for kind in ("proximity", "town"):
        for term in terms.loc[terms.kind == kind, "term"]:
            if f" {term} " in t or f" {term}," in t or f" {term}." in t:
                return "near me" if kind == "proximity" else "town or estate"
    return ""


@dataclass
class Tables:
    funnel: pd.DataFrame
    sessions: pd.DataFrame
    searches: pd.DataFrame
    recs: pd.DataFrame
    chats: pd.DataFrame
    schemes: pd.DataFrame
    events: pd.DataFrame
    notes: list[str] = field(default_factory=list)


def load_raw(data_dir: Path) -> dict[str, pd.DataFrame]:
    data_dir = Path(data_dir).expanduser()
    names = {"searches": "searches.csv", "recs": "recommendations.csv", "chats": "chats.csv", "schemes": "schemes.csv"}
    return {k: pd.read_csv(data_dir / v, dtype=str, keep_default_na=False) for k, v in names.items()}


def build(raw: dict[str, pd.DataFrame]) -> Tables:
    notes: list[str] = []
    s = raw["searches"].copy()
    s["ts"] = _to_sgt(s.ts)
    s = s.dropna(subset=["ts"])
    s["top1_score"] = pd.to_numeric(s.top1_score, errors="coerce")

    s["burst"] = False
    for source in s.source.unique():
        m = s.source == source
        days = burst_days(s.loc[m, "ts"])
        ranges = _excluded_ranges(source)
        in_range = s.loc[m, "ts"].dt.date.map(lambda d: any(a <= d <= b for a, b in ranges))
        if ranges:  # with a listed range, drop only burst days inside it
            s.loc[m, "burst"] = s.loc[m, "ts"].dt.date.isin(days) & in_range
        else:
            s.loc[m, "burst"] = s.loc[m, "ts"].dt.date.isin(days)
    s["dup"] = False
    keep = ~s.burst
    s.loc[keep, "dup"] = _dedup(s[keep], "query_text")
    s["noise"] = s.query_text.map(is_noise)
    s["valid"] = ~s.burst & ~s.dup & ~s.noise

    c = raw["chats"].copy()
    c["ts"] = _to_sgt(c.ts)
    c = c.dropna(subset=["ts"])
    for col in ("n_user", "n_assistant"):
        c[col] = pd.to_numeric(c[col], errors="coerce").fillna(0).astype(int)
    c["has_question"] = c.n_user >= 1
    c["dup"] = False
    qmask = c.has_question & (c.schema == "checkpoint")
    c.loc[qmask, "dup"] = _dedup(c[qmask], "first_user_text")
    c["noise"] = c.first_user_text.map(is_noise) & (c.schema == "checkpoint")

    # Sessions: legacy from valid userQuery, v4 from checkpoint chats.
    legacy = s[(s.source == "userQuery") & s.valid].copy()
    lchat = c[c.schema == "legacy"].set_index("id")
    # From Jul 2025 the legacy UI often copied the search text into chat as the first user
    # message. Those copies are not follow-ups: drop leading messages equal to the query.
    ltexts = legacy.id.map(user_texts(lchat.reset_index()).set_axis(lchat.index)).map(
        lambda v: v if isinstance(v, list) else []
    )
    legacy["followup_texts"] = [
        _strip_copied(texts, query) for texts, query in zip(ltexts, legacy.query_text, strict=True)
    ]
    legacy["n_followups"] = legacy.followup_texts.str.len().astype(int)
    notes.append(
        f"{int((ltexts.str.len() > legacy.n_followups).sum())} legacy chats began with an automatic copy of "
        "the search text; the copy is not counted as a follow-up."
    )
    legacy_sessions = pd.DataFrame(
        {
            "id": legacy.id,
            "ts": legacy.ts,
            "era": "legacy search + chat",
            "first_text": legacy.query_text,
            "n_followups": legacy.n_followups,
            "followup_texts": legacy.followup_texts,
        }
    )
    v4 = c[(c.schema == "checkpoint") & c.has_question & ~c.dup & ~c.noise]
    v4_sessions = pd.DataFrame(
        {
            "id": v4.id,
            "ts": v4.ts,
            "era": "v4 agentic chat",
            "first_text": v4.first_user_text,
            "n_followups": (v4.n_user - 1).clip(lower=0),
            "followup_texts": user_texts(v4).str[1:],
            "tools": v4.tools,
        }
    )
    sessions = pd.concat([legacy_sessions, v4_sessions], ignore_index=True)
    terms = pd.read_csv(CONFIG / "place_terms.csv")
    sessions["hash"] = sessions.first_text.map(text_hash)
    sessions["place"] = sessions.first_text.map(lambda t: place_kind(t, terms))
    sessions["language"] = sessions.first_text.map(language)
    sessions["words"] = sessions.first_text.str.split().str.len()
    sessions["structured"] = sessions.first_text.str.match(STRUCTURED)
    sessions["has_followup"] = sessions.n_followups >= 1
    sessions["month"] = sessions.ts.dt.strftime("%Y-%m")
    sessions["year"] = sessions.ts.dt.year
    sessions["hour"] = sessions.ts.dt.hour
    sessions["weekday"] = sessions.ts.dt.day_name()

    orphan = c[(c.schema == "legacy") & c.has_question & ~c.id.isin(s.id)]
    if len(orphan):
        notes.append(f"{len(orphan)} legacy chats have no matching search id; left out of sessions.")

    funnel = _funnel(s, c, sessions)
    recs = raw["recs"].copy()
    recs["rank"] = pd.to_numeric(recs["rank"], errors="coerce")
    # Some responses omit the agency; take it from the catalogue by scheme_id.
    catalogue_agency = raw["schemes"].set_index("id").agency
    missing = recs.agency.str.strip() == ""
    recs.loc[missing, "agency"] = recs.loc[missing, "scheme_id"].map(catalogue_agency).fillna("")
    recs = recs.merge(s[["id", "ts", "valid"]], left_on="search_id", right_on="id", how="left").drop(columns="id")
    events = pd.read_csv(CONFIG / "events.csv", parse_dates=["date"])
    return Tables(funnel, sessions, s, recs, c, raw["schemes"].copy(), events, notes)


def _funnel(s: pd.DataFrame, c: pd.DataFrame, sessions: pd.DataFrame) -> pd.DataFrame:
    rows = []
    for year in sorted(set(s.ts.dt.year) | set(c.ts.dt.year)):
        sy, cy = s[s.ts.dt.year == year], c[c.ts.dt.year == year]
        uq, lq = sy[sy.source == "userQuery"], sy[sy.source == "llmQuery"]
        rows += [
            (year, "Search docs (userQuery)", len(uq)),
            (year, "  minus synthetic burst days", -int(uq.burst.sum())),
            (year, "  minus repeats within 10 min", -int(uq.dup.sum())),
            (year, "  minus noise (hi, test, digits)", -int((uq.noise & ~uq.burst & ~uq.dup).sum())),
            (year, "= Valid searches", int(uq.valid.sum())),
            (year, "Chat docs (chatHistory)", len(cy)),
            (year, "  legacy schema", int((cy.schema == "legacy").sum())),
            (year, "  v4 checkpoint schema", int((cy.schema == "checkpoint").sum())),
            (year, "  with at least one user question", int(cy.has_question.sum())),
            (year, "Agent searches (llmQuery)", len(lq)),
            (year, "= Sessions (analysis unit)", int((sessions.year == year).sum())),
        ]
    return pd.DataFrame(rows, columns=["year", "step", "count"])


def tool_calls(tools: pd.Series) -> pd.Series:
    """Total calls per tool from the exporter's `name:count|name:count` strings."""
    calls = tools.fillna("").str.split("|").explode()
    calls = calls[calls != ""].str.rsplit(":", n=1, expand=True)
    if calls.empty:
        return pd.Series(dtype=int)
    return calls[1].astype(int).groupby(calls[0]).sum().sort_values(ascending=False)


def _strip_copied(texts: list, query: str) -> list:
    """Drop leading chat messages that repeat the search text."""
    q = text_hash(query)
    i = 0
    while i < len(texts) and text_hash(texts[i]) == q:
        i += 1
    return texts[i:]


def user_texts(chats: pd.DataFrame) -> pd.Series:
    return chats.user_texts_json.map(lambda s: json.loads(s) if s else [])
