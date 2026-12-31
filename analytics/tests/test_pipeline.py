"""Pipeline tests on synthetic rows only (no real usage data in the repo)."""

import json

import pandas as pd
import pytest

from schemes_analytics.ga import read_ga_csv
from schemes_analytics.pipeline import burst_days, build, is_noise, language, place_kind, text_hash


def _search(i, ts, text, source="userQuery", score="0.5"):
    return {"id": f"s{i}", "source": source, "ts": ts, "session_id": f"s{i}", "query_text": text, "n_results": "5", "top1_score": score}


def _chat(i, ts, texts, schema):
    return {
        "id": i,
        "ts": ts,
        "schema": schema,
        "n_user": str(len(texts)),
        "n_assistant": str(len(texts)),
        "first_user_text": texts[0] if texts else "",
        "user_texts_json": json.dumps(texts),
        "tools": "search_schemes:1" if schema == "checkpoint" else "",
    }


@pytest.fixture
def raw():
    searches = [
        _search(1, "Thu, 10 Jul 2025 02:00:00 GMT", "I am a senior looking for financial help"),
        _search(2, "Thu, 10 Jul 2025 02:05:00 GMT", "I am a senior looking for financial help"),  # repeat in 10 min
        _search(3, "Thu, 10 Jul 2025 03:00:00 GMT", "hi"),  # noise
        _search(4, "Fri, 11 Jul 2025 12:00:00 GMT", "food pantry near me"),
        _search(5, "2026-07-01 10:00:00 UTC", "agent search", source="llmQuery", score=""),
    ]
    chats = [
        _chat("s1", "2025-07-10 02:10:00 UTC", ["what is the income limit?"], "legacy"),
        _chat("c1", "2026-07-02 01:00:00 UTC", ["my mother needs dialysis help", "how to apply?"], "checkpoint"),
        _chat("c2", "2026-07-03 01:00:00 UTC", ["help with rent in Tampines"], "checkpoint"),
    ]
    schemes = [{"id": "a", "scheme": "A", "agency": "MSF", "status": "active", "scheme_type": "", "who_is_it_for": "", "planning_area": "", "service_area": "", "has_address": "False", "created_at": ""}]
    recs = [{"search_id": "s1", "source": "userQuery", "rank": "1", "scheme_id": "a", "agency": "MSF", "score": "0.5"}]
    return {k: pd.DataFrame(v).astype(str) for k, v in {"searches": searches, "recs": recs, "chats": chats, "schemes": schemes}.items()}


def test_funnel_reconciles(raw):
    t = build(raw)
    f = t.funnel[t.funnel.year == 2025].set_index("step")["count"]
    assert f["Search docs (userQuery)"] == 4
    assert f["  minus repeats within 10 min"] == -1
    assert f["  minus noise (hi, test, digits)"] == -1
    assert f["= Valid searches"] == 2
    assert f["Search docs (userQuery)"] + f["  minus synthetic burst days"] + f["  minus repeats within 10 min"] + f["  minus noise (hi, test, digits)"] == f["= Valid searches"]


def test_sessions_span_both_eras(raw):
    s = build(raw).sessions.set_index("id")
    assert s.loc["s1", "era"].startswith("legacy") and s.loc["s1", "n_followups"] == 1
    assert s.loc["c1", "era"].startswith("v4") and s.loc["c1", "n_followups"] == 1
    assert s.loc["c2", "n_followups"] == 0
    assert "s5" not in s.index  # agent searches are not sessions
    assert s.loc["s1", "structured"]


def test_place_detection():
    terms = pd.DataFrame({"term": ["near me", "tampines"], "kind": ["proximity", "town"]})
    assert place_kind("food pantry near me", terms) == "near me"
    assert place_kind("help with rent in Tampines", terms) == "town or estate"
    assert place_kind("blk 123 singapore 520123", terms) == "postal code"
    assert place_kind("financial help", terms) == ""


def test_burst_days_flags_only_spikes():
    days = pd.date_range("2026-05-01", periods=40, freq="D", tz="Asia/Singapore")
    ts = pd.Series([d for d in days for _ in range(5)] + [days[-1]] * 500)
    assert burst_days(ts) == {days[-1].date()}


def test_noise_language_hash():
    assert is_noise("hi") and is_noise("12345") and not is_noise("rent help")
    assert language("我需要帮助") == "Chinese" and language("rent help") == "English or Malay"
    assert text_hash("Rent  Help") == text_hash("rent help")


def test_ga_csv_with_comments_and_blocks():
    text = "# GA4\n# Start date: 20260101\n\nDate,Active users\n20260101,10\n20260102,1,234\n\nDevice,Users\nmobile,5\n"
    text = text.replace("1,234", '"1,234"')
    tables = read_ga_csv(text)
    assert len(tables) == 2 and tables[0]["Active users"].tolist() == [10, 1234]


def test_auto_copied_query_is_not_a_followup(raw):
    raw["chats"].loc[raw["chats"].id == "s1", "user_texts_json"] = json.dumps(
        ["I am a senior looking for financial help", "what is the income limit?"]
    )
    raw["chats"].loc[raw["chats"].id == "s1", "n_user"] = "2"
    s = build(raw).sessions.set_index("id")
    assert s.loc["s1", "n_followups"] == 1
    assert s.loc["s1", "followup_texts"] == ["what is the income limit?"]


def test_portal_demand_supply_gap():
    from schemes_analytics.portal import cooccurrence, demand, gap, parse, supply

    assert parse("type=Food support|Housing and shelter;who=") == (["Food support", "Housing and shelter"], [])
    sessions = pd.DataFrame({"id": ["a", "b"], "year": [2025, 2025], "hash": ["h1", "h2"]})
    labels = pd.DataFrame({"hash": ["h1", "h2"], "label": ["type=Food support;who=Seniors", "type=Housing and shelter;who=Seniors"]})
    schemes = pd.DataFrame({
        "id": ["s1", "s2", "s3", "s4"], "status": ["active", "active", "inactive", "retired"],
        "scheme_type": ["Food Support", "Financial Assistance|Low Income", "Housing/Shelter", "Housing/Shelter"],
        "who_is_it_for": ["Seniors", "Low income", "Homeless", "Homeless"],
    })
    dem, sup = demand(sessions, labels), supply(schemes)
    assert set(sup[sup.field == "type"].group) == {"Food support", "Financial assistance"}  # inactive and retired dropped, groups deduped
    g = gap(dem, sup).set_index("group")
    assert g.loc["Housing and shelter", "gap"] == 50  # 50% of demand, no active supply
    assert g.loc["Financial assistance", "gap"] == -50
    assert g.gap.sum() == 0
    assert cooccurrence(dem, 2025).sessions.sum() == 2


def test_label_check_flags_misaligned_part(tmp_path):
    from schemes_analytics.labels import check

    lab = tmp_path / "labels"
    lab.mkdir()
    hashes = [f"h{i}" for i in range(10)]
    pd.DataFrame({"hash": hashes, "label": ["Financial and material support"] * 10}).to_csv(lab / "needs.csv", index=False)
    pd.DataFrame({"hash": hashes, "label": ["type=Financial assistance;who=Low income"] * 10}).to_csv(lab / "portal.p0.csv", index=False)
    pd.DataFrame({"hash": hashes, "label": ["type=Youth development;who=Bogus group"] * 10}).to_csv(lab / "portal.p1.csv", index=False)
    out = check(tmp_path, "portal", pd.DataFrame({"hash": hashes}))
    assert "portal.p0.csv: 10 rows, 0 duplicate, 0 unknown hashes, 0 invalid labels, agrees with needs 100%" in out[0]
    assert "10 invalid labels, agrees with needs 0%" in out[1]


def test_tool_calls_sums_counts_not_sessions():
    from schemes_analytics.pipeline import tool_calls

    calls = tool_calls(pd.Series(["search_schemes:5|retrieve_schemes_by_ids:2", "search_schemes:1", "", None]))
    assert calls.to_dict() == {"search_schemes": 6, "retrieve_schemes_by_ids": 2}
    assert tool_calls(pd.Series(["", None])).empty


def test_export_refuses_the_repo_root_and_below(tmp_path):
    from schemes_analytics.export import inside_repo

    root = tmp_path / "repo"
    (root / "analytics").mkdir(parents=True)
    assert inside_repo(root, root)
    assert inside_repo(root / "analytics" / "..", root)
    assert inside_repo(root / "analytics" / "out", root)
    assert not inside_repo(tmp_path / "repo-data", root)


def test_new_batches_replace_this_tasks_old_ones(tmp_path):
    from schemes_analytics.labels import write_batches

    todo = pd.DataFrame({"hash": list("abc"), "text": list("xyz")})
    write_batches(tmp_path, "needs", todo, 1)
    write_batches(tmp_path, "portal", todo, 1)
    assert [p.name for p in write_batches(tmp_path, "needs", todo[:1], 1)] == ["needs_000.csv"]
    assert sorted(p.name for p in tmp_path.iterdir()) == ["needs_000.csv", "portal_000.csv", "portal_001.csv", "portal_002.csv"]


def test_export_counts_only_the_tools_the_agent_chose():
    from schemes_analytics.export import _summarise_messages

    lookup = {"name": "retrieve_schemes_by_ids", "args": {}}
    messages = [
        {"role": "assistant", "content": "", "tool_calls": [{**lookup, "id": "page_1f"}]},  # the page they came from
        {"role": "user", "content": "similar to this"},
        {"role": "assistant", "content": "", "tool_calls": [{**lookup, "id": "call_1"}]},
    ]

    assert _summarise_messages(messages)["tools"] == "retrieve_schemes_by_ids:1"
