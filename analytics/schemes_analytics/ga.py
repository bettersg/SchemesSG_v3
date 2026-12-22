"""Read Google Analytics 4 report exports (CSV).

GA4 CSV downloads start with `#` comment lines and may hold several tables
separated by blank lines. We keep each table as its own DataFrame, named by
file stem and table index.
"""

from __future__ import annotations

import io
from pathlib import Path

import pandas as pd


def read_ga_csv(text: str) -> list[pd.DataFrame]:
    lines = [ln for ln in text.splitlines() if not ln.startswith("#")]
    blocks, cur = [], []
    for ln in lines:
        if ln.strip():
            cur.append(ln)
        elif cur:
            blocks.append(cur)
            cur = []
    if cur:
        blocks.append(cur)
    out = []
    for b in blocks:
        df = pd.read_csv(io.StringIO("\n".join(b)), thousands=",")
        if len(df.columns) >= 2 and len(df):
            out.append(df)
    return out


def load_ga_dir(path: Path) -> dict[str, pd.DataFrame]:
    tables: dict[str, pd.DataFrame] = {}
    path = Path(path).expanduser()
    if not path.exists():
        return tables
    for f in sorted(path.glob("*.csv")):
        for i, df in enumerate(read_ga_csv(f.read_text(encoding="utf-8-sig"))):
            tables[f"{f.stem}" if i == 0 else f"{f.stem}#{i}"] = df
    return tables


def monthly(df: pd.DataFrame, value: str, by: str | None = None) -> pd.DataFrame:
    """Sum `value` per month (and `by`) from a table with a `Year month` (YYYYMM) column."""
    out = df.copy()
    out["month"] = pd.to_datetime(out["Year month"].astype(str), format="%Y%m")
    keys = ["month"] + ([by] if by else [])
    return out.groupby(keys, as_index=False)[value].sum()


def parse_dates(df: pd.DataFrame) -> pd.DataFrame:
    """Parse GA date-like columns (Date YYYYMMDD, Year month YYYYMM, Nth day/week)."""
    out = df.copy()
    for col in out.columns:
        name = col.lower()
        if name == "date":
            out[col] = pd.to_datetime(out[col].astype(str), format="%Y%m%d", errors="coerce")
        elif name in ("year month", "month of year"):
            out[col] = pd.to_datetime(out[col].astype(str), format="%Y%m", errors="coerce")
    return out
