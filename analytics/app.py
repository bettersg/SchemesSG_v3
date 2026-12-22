"""Schemes.sg usage dashboard (local only).

    uv run streamlit run app.py

Reads the export from ~/schemes-analytics-data (or files you upload; uploads stay
in memory). Shows aggregates only; never renders query or chat text.
"""

from __future__ import annotations

import io
from pathlib import Path

import pandas as pd
import plotly.express as px
import plotly.graph_objects as go
import streamlit as st

from schemes_analytics.ga import load_ga_dir, monthly, parse_dates, read_ga_csv
from schemes_analytics.labels import followups, load_labels, low_score_sessions
from schemes_analytics.pipeline import CONFIG, build, tool_calls
from schemes_analytics.portal import active_schemes, cooccurrence, demand, gap, supply
from schemes_analytics.privacy import (
    count_text,
    note_text,
    suppress,
    suppress_funnel,
    suppress_ga,
    suppress_share,
)

# Reference categorical palette (dataviz skill, validated light-surface order).
SERIES = ["#257de0", "#f47230", "#00b894", "#f2a600", "#ee7fac", "#008a17", "#6a4ce2", "#ec4647"]
YEAR_COLOR = {"2025": SERIES[0], "2026": SERIES[1]}
ERA_COLOR = {"legacy search + chat": SERIES[0], "v4 agentic chat": SERIES[1]}
EVENT_DASH = {"release": "dot", "seo": "dash", "outreach": "solid", "data": "dashdot"}
SEQ = ["#cce3fd", "#84b9f3", "#338ced", "#2370cd", "#0f4a96"]
YOY_MONTHS = [f"{m:02d}" for m in range(5, 13)]
WEEKDAYS = ["Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday"]

st.set_page_config(page_title="Schemes.sg usage 2026", layout="wide")

# .streamlit/config.toml binds to this machine, but Streamlit only reads it from the folder it is started in.
if st.get_option("server.address") not in ("127.0.0.1", "localhost", "::1"):
    st.error("Start the dashboard from the analytics/ folder: it must listen on 127.0.0.1 only.")
    st.stop()


def style(fig: go.Figure, height: int = 360) -> go.Figure:
    fig.update_layout(
        template="plotly_white",
        height=height,
        margin=dict(l=8, r=8, t=48, b=8),
        legend=dict(orientation="h", yanchor="top", y=-0.12, x=0, title=None),
        font=dict(color="#191919"),
        hovermode="x unified" if any(t.type == "scatter" for t in fig.data) else "closest",
    )
    fig.update_xaxes(showgrid=False, linecolor="#cccccc", title=None)
    fig.update_yaxes(gridcolor="#efefef", zeroline=False)
    fig.update_traces(selector=dict(type="scatter"), line=dict(width=2))
    fig.update_traces(selector=dict(type="bar"), marker_line_color="#ffffff", marker_line_width=2)
    return fig


def add_events(fig: go.Figure, events: pd.DataFrame, kinds: list[str], start, end) -> go.Figure:
    start, end = (pd.Timestamp(x).tz_localize(None) if pd.Timestamp(x).tzinfo else pd.Timestamp(x) for x in (start, end))
    ev = events[events.kind.isin(kinds) & (events.date >= start) & (events.date <= end)]
    for r in ev.itertuples():
        fig.add_vline(x=r.date, line_width=1, line_dash=EVENT_DASH.get(r.kind, "dot"), line_color="#9c9c9c")
        fig.add_annotation(
            x=r.date, y=1, yref="paper", text=r.label + (" (approx.)" if r.approx == "yes" else ""),
            textangle=-90, showarrow=False, xanchor="right", yanchor="top", font=dict(size=10, color="#666666"),
        )
    return fig


def share(df: pd.DataFrame, by: list[str], col: str) -> pd.DataFrame:
    """Percent of rows per group where col is truthy."""
    g = df.groupby(by)[col].agg(["mean", "size"]).reset_index()
    g["percent"] = (g["mean"] * 100).round(1)
    return g.rename(columns={"size": "n"})


# ---------------------------------------------------------------- data
st.sidebar.header("Data")
data_dir = Path(st.sidebar.text_input("Data folder", str(Path.home() / "schemes-analytics-data"))).expanduser()
uploads = st.sidebar.file_uploader(
    "Or upload CSVs (searches, recommendations, chats, schemes, GA exports)", type="csv", accept_multiple_files=True
)
public = st.sidebar.toggle("Public mode (hide counts under 10)", value=False)


def guard(df: pd.DataFrame, col: str, by: str | None = None, derived: tuple[str, ...] = ()) -> pd.DataFrame:
    """In public mode, blank small counts and the figures derived from them. Every count shown goes through here
    or one of the other privacy helpers."""
    return suppress(df, col, by, derived) if public else df


def guard_share(df: pd.DataFrame) -> pd.DataFrame:
    return suppress_share(df) if public else df


def num(n: int) -> str:
    return count_text(int(n), public)


@st.cache_data(show_spinner="Building tables…")
def load_tables(path: str, stamp: tuple[tuple[str, float], ...], uploaded: tuple[tuple[str, bytes], ...]):
    names = {"searches": "searches", "recommendations": "recs", "chats": "chats", "schemes": "schemes"}
    raw, ga = {}, {}
    for name, blob in uploaded:
        stem = Path(name).stem
        if stem in names:
            raw[names[stem]] = pd.read_csv(io.BytesIO(blob), dtype=str, keep_default_na=False)
        else:
            for i, df in enumerate(read_ga_csv(blob.decode("utf-8-sig"))):
                ga[stem if i == 0 else f"{stem}#{i}"] = df
    base = Path(path)
    for stem, key in names.items():
        if key not in raw and (base / "raw" / f"{stem}.csv").exists():
            raw[key] = pd.read_csv(base / "raw" / f"{stem}.csv", dtype=str, keep_default_na=False)
    ga = {**load_ga_dir(base / "ga"), **ga}
    if len(raw) < 4:
        return None, ga
    return build(raw), ga


# Names and times of every file load_tables reads, so adding, replacing or removing one rebuilds the tables.
stamp = tuple(
    (str(f), f.stat().st_mtime) for d in (data_dir / "raw", data_dir / "ga", CONFIG) for f in sorted(d.glob("*.csv"))
)
tables, ga = load_tables(str(data_dir), stamp, tuple((u.name, u.getvalue()) for u in uploads or []))
if tables is None:
    st.warning("No export found. Run the exporter (see README) or upload the four CSV files.")
    st.stop()

sessions, events = tables.sessions, tables.events
labels = {t: load_labels(data_dir, t) for t in ("needs", "chat_intent", "unmet", "agency_type", "portal")}

st.title("Schemes.sg usage: 2026 vs 2025")
st.caption(
    "Aggregates from the Firestore export and GA4 reports. A session is one visit to the search or chat tool "
    "(see Funnel). Times are Singapore time. No query text is shown."
)

tabs = st.tabs(["Overview", "Reach", "When", "What they ask", "Chat", "Served", "Demand vs supply", "GA explorer", "Method"])

# ---------------------------------------------------------------- overview
with tabs[0]:
    s25 = sessions[sessions.year == 2025]
    s26 = sessions[sessions.year == 2026]
    yoy25 = s25[s25.month.str[5:].isin(YOY_MONTHS)]
    yoy26 = s26[s26.month.str[5:].isin(YOY_MONTHS)]
    last = sessions.ts.max()
    c = st.columns(4)
    c[0].metric("Sessions 2025", num(len(s25)))
    c[1].metric(f"Sessions 2026 (to {last:%d %b})", num(len(s26)))
    c[2].metric(
        "May to Dec, 2026 vs 2025",
        num(len(yoy26)),
        None if public and min(len(yoy25), len(yoy26)) < 10 else f"{(len(yoy26) / max(len(yoy25), 1) - 1) * 100:+.0f}%",
        help="Same months in both years. December 2026 is partial.",
    )
    fy = guard_share(share(sessions, ["year"], "has_followup")).set_index("year").percent.reindex([2025, 2026])
    c[3].metric(
        "Sessions with a follow-up, 2026",
        "hidden" if pd.isna(fy[2026]) else f"{fy[2026]:.0f}%",
        None if fy.isna().any() else f"{fy[2026] - fy[2025]:+.0f} pts vs 2025",
    )
    st.subheader("Funnel")
    fn = suppress_funnel(tables.funnel) if public else tables.funnel
    f = fn.pivot(index="step", columns="year", values="count").reindex(tables.funnel.step.unique())
    st.dataframe(f, width="stretch")
    for n in tables.notes:
        st.info(note_text(n, public))

# ---------------------------------------------------------------- reach
with tabs[1]:
    kinds = st.multiselect("Mark events", ["outreach", "seo", "release", "data"], default=["outreach", "seo", "release"])
    weekly = sessions.set_index("ts").groupby("era").resample("W-MON").size().rename("sessions").reset_index()
    weekly = guard(weekly, "sessions", "era")
    fig = px.line(weekly, x="ts", y="sessions", color="era", color_discrete_map=ERA_COLOR, title="Sessions per week")
    add_events(fig, events, kinds, weekly.ts.min(), weekly.ts.max())
    st.plotly_chart(style(fig, 420), width="stretch")

    m = sessions[sessions.month.str[5:].isin(YOY_MONTHS)].groupby(["year", "month"]).size().rename("sessions").reset_index()
    m["month_name"] = pd.to_datetime(m.month).dt.strftime("%b")
    m["year"] = m.year.astype(str)
    m = guard(m, "sessions", "year")
    fig = px.bar(
        m, x="month_name", y="sessions", color="year", barmode="group", color_discrete_map=YEAR_COLOR,
        title="Sessions by month, May to December",
    )
    st.plotly_chart(style(fig), width="stretch")

    st.subheader("Site traffic (GA4)")
    if "channel_month" in ga:
        ch = monthly(ga["channel_month"], "Sessions", "Channel")
        top = ["Organic Search", "Direct", "Referral"]
        ch["Channel"] = ch.Channel.where(ch.Channel.isin(top), "Other")
        ch = guard(ch.groupby(["month", "Channel"], as_index=False).Sessions.sum(), "Sessions", "month")
        fig = px.line(ch, x="month", y="Sessions", color="Channel", category_orders={"Channel": top + ["Other"]}, color_discrete_sequence=SERIES, markers=True, title="Site sessions per month by channel")
        add_events(fig, events, kinds, ch.month.min(), ch.month.max())
        st.plotly_chart(style(fig, 420), width="stretch")
        st.caption(
            "February 2026: about 500 referral sessions came from one lead-generation site (leadsgo.io), likely automated. "
            "December 2026 runs to 15 Dec."
        )
    if "channel_landing_month" in ga:
        cl = ga["channel_landing_month"]
        org = monthly(cl[cl.Channel == "Organic Search"], "Sessions", "Landing group")
        keep = ["scheme page", "catalog", "home"]
        org["Landing group"] = org["Landing group"].where(org["Landing group"].isin(keep), "other")
        org = guard(org.groupby(["month", "Landing group"], as_index=False).Sessions.sum(), "Sessions", "month")
        fig = px.bar(org, x="month", y="Sessions", color="Landing group", category_orders={"Landing group": keep + ["other"]}, color_discrete_sequence=SERIES, title="Organic search sessions by landing page")
        add_events(fig, events, ["seo"], org.month.min(), org.month.max())
        st.plotly_chart(style(fig, 400), width="stretch")
    if "scheme_landing_distinct" in ga:
        dl = guard(monthly(ga["scheme_landing_distinct"], "Distinct scheme pages landed on"), "Distinct scheme pages landed on")
        fig = px.line(dl, x="month", y="Distinct scheme pages landed on", markers=True, color_discrete_sequence=SERIES, title="Distinct scheme pages that started a visit, per month")
        st.plotly_chart(style(fig, 320), width="stretch")
    if "landing_behaviour" in ga:
        st.subheader("What people do after landing")
        lb = ga["landing_behaviour"]
        st.dataframe(suppress_ga(lb) if public else lb, hide_index=True)
        st.caption(
            "Visitors who land on a scheme page mostly read that one page and leave: few open another scheme, "
            "search or chat. Catalog landers browse. Scheme pages are now the main entry point, so they should "
            "carry related schemes and a way into search or chat."
        )
    if "channel_month" in ga:
        site = monthly(ga["channel_month"], "Sessions").assign(source="Site sessions (GA4)")
        tool = sessions.groupby(sessions.ts.dt.tz_localize(None).dt.to_period("M").dt.to_timestamp()).size().rename("Sessions").rename_axis("month").reset_index().assign(source="Search or chat sessions (Firestore)")
        both = guard(pd.concat([site, tool]), "Sessions", "source")
        both = both[both.month <= site.month.max()]
        fig = px.line(both, x="month", y="Sessions", color="source", markers=True, color_discrete_sequence=SERIES, title="Site visits vs tool use per month")
        add_events(fig, events, ["seo", "release"], both.month.min(), both.month.max())
        st.plotly_chart(style(fig, 400), width="stretch")
        st.caption("Search engines now send people to scheme pages they can read without using the search or chat tool.")
    if not ga:
        st.info("GA4 site traffic appears here once the GA exports are in <data>/ga/.")

# ---------------------------------------------------------------- when
with tabs[2]:
    year = st.radio("Year", [2025, 2026], index=1, horizontal=True)
    h = sessions[sessions.year == year].groupby(["weekday", "hour"]).size().rename("sessions").reset_index()
    h = guard(h, "sessions")
    grid = h.pivot(index="weekday", columns="hour", values="sessions").reindex(WEEKDAYS).reindex(columns=range(24))
    if not public:  # in public mode an empty cell may be zero or hidden
        grid = grid.fillna(0)
    fig = go.Figure(go.Heatmap(z=grid.values, x=list(grid.columns), y=WEEKDAYS, colorscale=SEQ, hovertemplate="%{y} %{x}:00 · %{z} sessions<extra></extra>", xgap=2, ygap=2))
    fig.update_layout(title=f"Sessions by weekday and hour, {year}")
    st.plotly_chart(style(fig, 360), width="stretch")
    s = sessions.copy()
    s["office hours"] = s.weekday.isin(WEEKDAYS[:5]) & s.hour.between(9, 17)
    st.dataframe(guard_share(share(s, ["year"], "office hours"))[["year", "n", "percent"]].rename(columns={"percent": "% weekday 9:00 to 17:59"}), hide_index=True)

# ---------------------------------------------------------------- what
with tabs[3]:
    nl = labels["needs"]
    if len(nl):
        lab = sessions.merge(nl, on="hash", how="inner")
        lab["need"] = lab.label.str.split("|").str[0]
        cov = len(lab) / len(sessions) * 100
        g = lab.groupby(["year", "need"]).size().rename("n").reset_index()
        g["percent"] = g.n / g.groupby("year").n.transform("sum") * 100
        g = guard(g, "n", "year", ("percent",))
        g["year"] = g.year.astype(str)
        order = g[g.year == "2026"].sort_values("percent").need.tolist()
        fig = px.bar(g, y="need", x="percent", color="year", barmode="group", orientation="h", color_discrete_map=YEAR_COLOR, category_orders={"need": order[::-1]}, title=f"Main need (NCSS v1.1), share of sessions ({cov:.0f}% labelled)")
        st.plotly_chart(style(fig, 640), width="stretch")
    else:
        st.info("Needs labels not yet produced (prompts/labels.md, task `needs`).")

    c1, c2 = st.columns(2)
    p = sessions.assign(any_place=sessions.place != "")
    fig = px.line(guard_share(share(p, ["month"], "any_place")), x="month", y="percent", title="Sessions naming a place (%)", color_discrete_sequence=SERIES)
    c1.plotly_chart(style(fig), width="stretch")
    pk = p[p.any_place].groupby(["year", "place"]).size().rename("n").reset_index()
    pk = guard(pk, "n", "year")
    pk["year"] = pk.year.astype(str)
    fig = px.bar(pk, x="place", y="n", color="year", barmode="group", color_discrete_map=YEAR_COLOR, title="Kind of place mention")
    c2.plotly_chart(style(fig), width="stretch")

    c1, c2 = st.columns(2)
    q = sessions.groupby("month").agg(median_words=("words", "median"), percent=("structured", "mean"), n=("structured", "size")).reset_index()
    q["percent"] *= 100
    q = guard_share(q)
    q["median_words"] = q.median_words.where(q.n.notna())
    fig = px.line(q, x="month", y="median_words", title="Median words in the first message", color_discrete_sequence=SERIES)
    add_events(fig, events, ["release"], pd.Timestamp(q.month.min()), pd.Timestamp(q.month.max()))
    c1.plotly_chart(style(fig), width="stretch")
    fig = px.line(q, x="month", y="percent", title="Form-style queries ('I am … looking for …'), %", color_discrete_sequence=SERIES[1:])
    c2.plotly_chart(style(fig), width="stretch")
    lang = sessions.groupby(["year", "language"]).size().rename("n").reset_index()
    lang["percent"] = (lang.n / lang.groupby("year").n.transform("sum") * 100).round(2)
    st.dataframe(guard(lang, "n", "year", ("percent",)), hide_index=True)

# ---------------------------------------------------------------- chat
with tabs[4]:
    fu = guard_share(share(sessions, ["month"], "has_followup"))
    fig = px.line(fu, x="month", y="percent", title="Sessions with at least one follow-up question (%)", color_discrete_sequence=SERIES)
    add_events(fig, events, ["release"], pd.Timestamp(fu.month.min()), pd.Timestamp(fu.month.max()))
    st.plotly_chart(style(fig), width="stretch")
    c1, c2 = st.columns(2)
    d = sessions.copy()
    d["follow-ups"] = d.n_followups.clip(upper=5).map(lambda n: "5+" if n >= 5 else str(n))
    dd = d.groupby(["era", "follow-ups"]).size().rename("n").reset_index()
    dd["percent"] = dd.n / dd.groupby("era").n.transform("sum") * 100
    dd = guard(dd, "n", "era", ("percent",))
    fig = px.bar(dd, x="follow-ups", y="percent", color="era", barmode="group", color_discrete_map=ERA_COLOR, title="Follow-up questions per session")
    c1.plotly_chart(style(fig), width="stretch")
    v4 = sessions[sessions.era.str.startswith("v4")].copy()
    t = tool_calls(v4.tools).rename("calls").rename_axis("tool").reset_index()
    t["per 100 sessions"] = t.calls / max(len(v4), 1) * 100
    t = guard(t, "calls", derived=("per 100 sessions",))
    fig = px.bar(t, x="per 100 sessions", y="tool", orientation="h", title="Agent tool calls per 100 v4 sessions", color_discrete_sequence=SERIES[1:])
    c2.plotly_chart(style(fig), width="stretch")

    il = labels["chat_intent"]
    f = followups(tables)
    if len(il) and len(f):
        x = f.merge(il, on="hash")
        g = x.groupby(["era", "label"]).size().rename("n").reset_index()
        g["percent"] = g.n / g.groupby("era").n.transform("sum") * 100
        g = guard(g, "n", "era", ("percent",))
        fig = px.bar(g, x="era", y="percent", color="label", color_discrete_sequence=SERIES, title=f"First follow-up intent ({num(len(x))} labelled). 2025 Notion baseline: 35% proper, 52% search-like, 13% irrelevant")
        st.plotly_chart(style(fig), width="stretch")
    else:
        st.info("Chat intent labels not yet produced (task `chat_intent`).")

# ---------------------------------------------------------------- served
with tabs[5]:
    r = tables.recs[tables.recs.valid.fillna(False) | (tables.recs.source == "llmQuery")].copy()
    r["year"] = r.ts.dt.year
    active = active_schemes(tables.schemes)
    cov = r.groupby("year").scheme_id.nunique().rename("schemes shown").reset_index()
    cov["active catalogue now"] = len(active)
    st.dataframe(guard(guard(cov, "schemes shown"), "active catalogue now"), hide_index=True)
    top = r.groupby(["year", "agency"]).size().rename("n").reset_index()
    top["percent"] = top.n / top.groupby("year").n.transform("sum") * 100
    top = guard(top, "n", "year", ("percent",))
    top = top.sort_values("percent", ascending=False).groupby("year").head(10)
    top["year"] = top.year.astype(str)
    fig = px.bar(top, y="agency", x="percent", color="year", barmode="group", orientation="h", color_discrete_map=YEAR_COLOR, title="Top agencies, share of top-5 recommendations")
    st.plotly_chart(style(fig, 520), width="stretch")
    at = labels["agency_type"]
    if len(at):
        from schemes_analytics.pipeline import text_hash

        r["hash"] = r.agency.str.strip().map(text_hash)
        x = r.merge(at, on="hash", how="left").fillna({"label": "unlabelled"})
        g = x.groupby(["year", "label"]).size().rename("n").reset_index()
        g["percent"] = g.n / g.groupby("year").n.transform("sum") * 100
        g = guard(g, "n", "year", ("percent",))
        g["year"] = g.year.astype(str)
        fig = px.bar(g, x="year", y="percent", color="label", color_discrete_sequence=SERIES, title="Provider type of top-5 recommendations")
        st.plotly_chart(style(fig), width="stretch")
    ul = labels["unmet"]
    if len(ul):
        low = low_score_sessions(tables).merge(ul, on="hash")
        th = low.groupby("label").size().rename("sessions").sort_values(ascending=False).reset_index()
        st.subheader("Themes with weak matches (bottom 10% top-result score, legacy era)")
        st.dataframe(guard(th, "sessions"), hide_index=True)
    clicks = next((k for k in ga if "event" in k.lower()), None)
    if clicks:
        st.subheader(f"GA4 events ({clicks})")
        st.dataframe(suppress_ga(ga[clicks]) if public else ga[clicks], hide_index=True)

# ---------------------------------------------------------------- demand vs supply
with tabs[6]:
    pl = labels["portal"]
    if not len(pl):
        st.info("Portal-taxonomy labels not yet produced (prompts/labels.md, task `portal`).")
    else:
        dem, sup = demand(sessions[sessions.year.isin([2025, 2026])], pl), supply(tables.schemes)
        n_lab = dem.id.nunique()
        none = dem[dem.field == "none"].id.nunique()
        no_type = n_lab - dem[dem.field == "type"].id.nunique()
        no_who = n_lab - dem[dem.field == "who"].id.nunique()
        st.caption(
            f"{num(n_lab)} sessions labelled with the portal's scheme types and profiles (groups in config/portal_taxonomy.csv). "
            f"No scheme type: {num(no_type)} · no profile: {num(no_who)} · neither: {num(none)} (left out of shares). "
            "Shares are tag shares: a text with two groups counts once in each. Same method as the 2025 analysis."
        )
        st.subheader("Demand-supply gap")
        # Scheme counts per type stay visible: the catalogue itself is public.
        gp = guard(gap(dem, sup, "type"), "demand_tags", "year", ("demand", "gap"))
        gp["year"] = gp.year.astype(int).astype(str)
        order = gp[gp.year == gp.year.max()].sort_values("gap").group.tolist()
        fig = px.bar(gp, y="group", x="gap", color="year", barmode="group", orientation="h", color_discrete_map=YEAR_COLOR, category_orders={"group": order[::-1]},
                     hover_data={"demand": ":.1f", "supply": ":.1f", "schemes": True}, title="Share of demand minus share of catalogue, by scheme type (points). Right = more asked for than listed")
        fig.add_vline(x=0, line_color="#9c9c9c", line_width=1)
        st.plotly_chart(style(fig, 700), width="stretch")
        wide = gp.pivot(index="group", columns="year", values="demand").add_prefix("demand % ")
        wide["catalogue %"] = gp.drop_duplicates("group").set_index("group").supply
        wide["active schemes"] = gp.drop_duplicates("group").set_index("group").schemes.astype(int)
        st.dataframe(wide.round(1).sort_values(wide.columns[1] if wide.shape[1] > 3 else wide.columns[0], ascending=False), width="stretch")

        st.subheader("Classification mapping overview")
        c1, c2 = st.columns(2)
        for col, field, title in ((c1, "who", "User profiles"), (c2, "type", "Scheme types asked for")):
            g = dem[dem.field == field].groupby(["year", "group"]).id.nunique().rename("sessions").reset_index()
            g["percent"] = g.sessions / g.year.map(dem.groupby("year").id.nunique()) * 100
            g = guard(g, "sessions", "year", ("percent",))
            g["year"] = g.year.astype(str)
            order = g[g.year == g.year.max()].sort_values("percent").group.tolist()
            fig = px.bar(g, y="group", x="percent", color="year", barmode="group", orientation="h", color_discrete_map=YEAR_COLOR, category_orders={"group": order[::-1]}, title=f"{title}, % of labelled sessions")
            col.plotly_chart(style(fig, 620), width="stretch")
        yr = st.radio("Heatmap year", [2025, 2026], index=1, horizontal=True)
        co = cooccurrence(dem, yr)
        if len(co):
            grid = guard(co, "sessions").pivot(index="group_who", columns="group_type", values="sessions")
            if not public:  # in public mode an empty cell may be zero or hidden
                grid = grid.fillna(0)
            grid = grid.loc[grid.sum(axis=1).sort_values(ascending=False).index, grid.sum().sort_values(ascending=False).index]
            fig = go.Figure(go.Heatmap(z=grid.values, x=list(grid.columns), y=list(grid.index), colorscale=SEQ, xgap=2, ygap=2, hovertemplate="%{y} × %{x}: %{z} sessions<extra></extra>"))
            fig.update_layout(title=f"Profile × scheme type, sessions with both, {yr}")
            fig.update_xaxes(tickangle=-40)
            fig.update_yaxes(autorange="reversed")
            st.plotly_chart(style(fig, 640), width="stretch")

# ---------------------------------------------------------------- GA explorer
with tabs[7]:
    if not ga:
        st.info("Put GA4 CSV exports in <data>/ga/ or upload them.")
    else:
        name = st.selectbox("Report", list(ga))
        g = parse_dates(suppress_ga(ga[name]) if public else ga[name])
        st.dataframe(g, hide_index=True)
        numeric = [c for c in g.columns if pd.api.types.is_numeric_dtype(g[c])]
        if numeric:
            x = st.selectbox("x", list(g.columns), index=0)
            y = st.selectbox("y", numeric)
            kind = px.line if pd.api.types.is_datetime64_any_dtype(g[x]) else px.bar
            st.plotly_chart(style(kind(g.sort_values(x), x=x, y=y, color_discrete_sequence=SERIES)), width="stretch")

# ---------------------------------------------------------------- method
with tabs[8]:
    st.markdown((Path(__file__).parent / "METHOD.md").read_text(encoding="utf-8"))
