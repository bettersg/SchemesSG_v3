"""Public mode: hide counts from 1 to 9, and the figures they could be worked out from.

Zeros stay: they describe nobody. Hidden cells become blank (NaN).
"""

from __future__ import annotations

import re

import pandas as pd

K = 10
DATE_COLUMNS = ("date", "year month", "month of year", "month")
DENOMINATORS = ("Sessions", "Total users", "Users", "Active users")
AVERAGE = re.compile(r"\bper\b|average|\bavg\b", re.I)
RATE = re.compile(r"%|percent|\brate\b", re.I)


def _hidden(counts: pd.Series, k: int) -> pd.Series:
    """Cells to hide in one group whose total may be known.

    If the hidden cells add up to less than k, total minus the visible cells would still
    give a small count, so the next smallest cells are hidden too.
    """
    hide = (counts.abs() > 0) & (counts.abs() < k)
    if hide.any():
        for i in counts[~hide & (counts.abs() >= k)].abs().sort_values(kind="stable").index:
            if counts[hide].abs().sum() >= k:
                break
            hide[i] = True
    return hide


def suppress(
    df: pd.DataFrame, col: str, by: str | list[str] | None = None, derived: tuple[str, ...] = (), k: int = K
) -> pd.DataFrame:
    """Blank small counts in `col` and, on the same rows, the `derived` columns (shares of them).

    `by`: columns whose groups add up to a total shown elsewhere.
    """
    out = df.reset_index(drop=True)
    counts = pd.to_numeric(out[col], errors="coerce").fillna(0)
    groups = counts.groupby([out[c] for c in ([by] if isinstance(by, str) else by)]) if by else [(None, counts)]
    hide = pd.Series(False, index=out.index)
    for _, g in groups:
        hide.loc[g.index] = _hidden(g, k)
    for c in (col, *derived):
        out[c] = out[c].where(~hide)
    return out


def suppress_share(df: pd.DataFrame, n: str = "n", percent: str = "percent", k: int = K) -> pd.DataFrame:
    """Blank a percentage when its base, its numerator or the remainder is a small count; blank small bases."""
    out = df.copy()
    base = out[n]
    part = base * out[percent] / 100
    small = pd.Series(False, index=out.index)
    for x in (base, part, base - part):
        small |= x.round().between(1, k - 1)
    out[percent] = out[percent].where(~small)
    out[n] = out[n].where(~base.between(1, k - 1))
    return out


def suppress_funnel(funnel: pd.DataFrame, k: int = K) -> pd.DataFrame:
    """Funnel rows add up, so hide small steps together with whatever would give them back."""
    out = funnel.copy()
    out["count"] = out["count"].astype(float)
    step = funnel.step.str.strip()
    for _, idx in funnel.groupby("year").groups.items():
        value = {step[i]: funnel.loc[i, "count"] for i in idx}
        row = {step[i]: i for i in idx}
        hide = {s for s, v in value.items() if 0 < abs(v) < k}
        for total, parts in (
            ("Search docs (userQuery)", [s for s in value if s.startswith("minus ")]),
            ("Chat docs (chatHistory)", ["legacy schema", "v4 checkpoint schema"]),
        ):
            counts = pd.Series({s: value[s] for s in parts})
            hidden = _hidden(counts, k)
            hide |= set(counts.index[hidden])
            if hidden.any() and counts[hidden].abs().sum() < k:
                hide.add(total)
        asked = "with at least one user question"
        if 0 < value["Chat docs (chatHistory)"] - value[asked] < k:
            hide.add(asked)
        out.loc[[row[s] for s in hide], "count"] = float("nan")
    return out


def suppress_ga(df: pd.DataFrame, k: int = K) -> pd.DataFrame:
    """Any GA4 table: blank small counts per period, and rates or averages that rest on them.

    Columns are told apart by name; an unrecognised numeric column is treated as a count.
    """
    out = df.reset_index(drop=True)
    period = next((c for c in out.columns if c.lower() in DATE_COLUMNS), None)
    numeric = [c for c in out.columns if pd.api.types.is_numeric_dtype(out[c]) and c.lower() not in DATE_COLUMNS]
    rates = [c for c in numeric if RATE.search(c)]
    averages = [c for c in numeric if c not in rates and AVERAGE.search(c)]
    counts = [c for c in numeric if c not in rates and c not in averages]
    base = next((c for c in DENOMINATORS if c in counts), None)
    for c in rates:
        if base is None:
            out[c] = float("nan")
            continue
        # GA rates come as 12.3 (%) or as a 0 to 1 fraction.
        scale = 100 if "%" in c or "percent" in c.lower() or out[c].max() > 1 else 1
        shown = pd.DataFrame({"n": df[base].to_numpy(), "percent": out[c] * 100 / scale})
        out[c] = suppress_share(shown, k=k).percent
    small_row = df[base].reset_index(drop=True).between(1, k - 1) if base else pd.Series(True, index=out.index)
    for c in averages:
        out[c] = out[c].where(~small_row)
    for c in counts:
        out[c] = suppress(out, c, by=period, k=k)[c]
    return out


def count_text(n: int, public: bool, k: int = K) -> str:
    return f"under {k}" if public and 0 < n < k else f"{n:,}"


def note_text(note: str, public: bool, k: int = K) -> str:
    """Pipeline notes start with a count."""
    return re.sub(r"^\d+", lambda m: count_text(int(m[0]), public, k).capitalize(), note)
