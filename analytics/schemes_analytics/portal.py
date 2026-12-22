"""Demand vs supply in the portal's own taxonomy (repeats the 2025 Notion method).

Demand: each session's first text, agent-labelled as `type=..;who=..` with groups
from config/portal_taxonomy.csv. Supply: active catalogue schemes, their
`scheme_type` / `who_is_it_for` values mapped to the same groups.

Shares are tag shares: a text or scheme with two groups adds one tag to each, and
each side's tags sum to 100%. Gap = demand share minus supply share, in points.
"""

from __future__ import annotations

import pandas as pd

from .pipeline import CONFIG


# Same as NON_SEARCHABLE_STATUSES in backend/functions/utils/scheme_lifecycle.py.
NON_SEARCHABLE_STATUSES = ("inactive", "retired")


def active_schemes(schemes: pd.DataFrame) -> pd.DataFrame:
    return schemes[~schemes.status.str.strip().str.lower().isin(NON_SEARCHABLE_STATUSES)]


def taxonomy() -> pd.DataFrame:
    return pd.read_csv(CONFIG / "portal_taxonomy.csv")


def parse(label: str) -> tuple[list[str], list[str]]:
    """'type=A|B;who=C' -> (['A', 'B'], ['C'])."""
    parts = dict(p.split("=", 1) for p in str(label).split(";") if "=" in p)
    split = lambda s: [x.strip() for x in s.split("|") if x.strip()]  # noqa: E731
    return split(parts.get("type", "")), split(parts.get("who", ""))


def demand(sessions: pd.DataFrame, labels: pd.DataFrame) -> pd.DataFrame:
    """One row per (session, field, group) for labelled sessions."""
    lab = sessions[["id", "year", "hash"]].merge(labels, on="hash", how="inner")
    rows = []
    for r in lab.itertuples():
        types, who = parse(r.label)
        rows += [(r.id, r.year, "type", g) for g in types] + [(r.id, r.year, "who", g) for g in who]
        if not types and not who:
            rows.append((r.id, r.year, "none", ""))
    return pd.DataFrame(rows, columns=["id", "year", "field", "group"])


def supply(schemes: pd.DataFrame) -> pd.DataFrame:
    """One row per (scheme, field, group) for active schemes; groups deduplicated per scheme."""
    tax = taxonomy()
    active = active_schemes(schemes)
    out = []
    for field, col in (("type", "scheme_type"), ("who", "who_is_it_for")):
        m = tax[tax.field == field].set_index("portal_value").group
        v = active[["id", col]].assign(value=active[col].str.split("|")).explode("value")
        v["group"] = v.value.str.strip().map(m)
        v = v.dropna(subset=["group"]).drop_duplicates(["id", "group"])
        out.append(v[["id", "group"]].assign(field=field))
    return pd.concat(out, ignore_index=True)


def tag_share(df: pd.DataFrame, by: list[str]) -> pd.DataFrame:
    g = df.groupby(by + ["group"]).size().rename("tags").reset_index()
    total = g.groupby(by).tags.transform("sum") if by else g.tags.sum()
    g["share"] = g.tags / total * 100
    return g


def gap(dem: pd.DataFrame, sup: pd.DataFrame, field: str = "type") -> pd.DataFrame:
    """Demand share minus supply share per group and year (percentage points)."""
    d = tag_share(dem[dem.field == field], ["year"]).rename(columns={"share": "demand", "tags": "demand_tags"})
    s = tag_share(sup[sup.field == field], []).rename(columns={"share": "supply", "tags": "schemes"})
    groups = sorted(set(d.group) | set(s.group))
    grid = pd.MultiIndex.from_product([sorted(d.year.unique()), groups], names=["year", "group"]).to_frame(index=False)
    out = grid.merge(d, on=["year", "group"], how="left").merge(s, on="group", how="left").fillna(0)
    out["gap"] = out.demand - out.supply
    return out


def cooccurrence(dem: pd.DataFrame, year: int) -> pd.DataFrame:
    """Profile x scheme type counts: sessions tagged with both."""
    d = dem[dem.year == year]
    t, w = d[d.field == "type"][["id", "group"]], d[d.field == "who"][["id", "group"]]
    pairs = w.merge(t, on="id", suffixes=("_who", "_type"))
    return pairs.groupby(["group_who", "group_type"]).size().rename("sessions").reset_index()
