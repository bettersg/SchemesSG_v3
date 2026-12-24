"""Dashboard smoke run on synthetic rows: public mode, loopback binding, cache key."""

import json
import os
from pathlib import Path

import pandas as pd
import pytest
import streamlit as st
from streamlit.testing.v1 import AppTest

APP = Path(__file__).resolve().parents[1] / "app.py"


@pytest.fixture
def data(tmp_path):
    raw = tmp_path / "raw"
    raw.mkdir()
    (tmp_path / "ga").mkdir()
    searches, chats, recs = [], [], []
    for i in range(60):
        day = pd.Timestamp("2025-07-01", tz="UTC") + pd.Timedelta(days=i)
        text = f"食物援助 {i}" if i < 3 else f"rent help number{i}"
        searches.append({"id": f"s{i}", "source": "userQuery", "ts": day.isoformat(), "session_id": f"s{i}", "query_text": text, "n_results": 5, "top1_score": 0.5})
        recs.append({"search_id": f"s{i}", "source": "userQuery", "rank": 1, "scheme_id": "a", "agency": "MSF", "score": 0.5})
        texts = [f"dialysis help number{i}", "how to apply?"][: 1 + i % 2]
        chats.append({"id": f"c{i}", "ts": (day + pd.DateOffset(years=1)).isoformat(), "schema": "checkpoint", "n_user": len(texts), "n_assistant": 1, "first_user_text": texts[0], "user_texts_json": json.dumps(texts), "tools": "search_schemes:3"})
    schemes = [{"id": i, "scheme": i, "agency": "MSF", "status": s, "scheme_type": "", "who_is_it_for": "", "planning_area": "", "service_area": "", "has_address": False, "created_at": ""} for i, s in (("a", "active"), ("b", "retired"), ("c", "inactive"))]
    for name, rows in (("searches", searches), ("recommendations", recs), ("chats", chats), ("schemes", schemes)):
        pd.DataFrame(rows).to_csv(raw / f"{name}.csv", index=False)
    return tmp_path


@pytest.fixture
def app(data, monkeypatch):
    monkeypatch.chdir(APP.parent)
    monkeypatch.setenv("HOME", str(data))
    (data / "schemes-analytics-data").symlink_to(data)
    st.cache_data.clear()
    return AppTest.from_file(str(APP), default_timeout=60)


def _frame(at, column):
    return next(d.value for d in at.dataframe if column in d.value.columns)


def test_config_binds_to_this_machine(monkeypatch):
    import tomllib

    assert tomllib.loads((APP.parent / ".streamlit" / "config.toml").read_text())["server"]["address"] == "127.0.0.1"


def test_app_refuses_other_addresses(app, monkeypatch):
    get_option = st.get_option
    monkeypatch.setattr(st, "get_option", lambda key: None if key == "server.address" else get_option(key))
    app.run()
    assert "127.0.0.1" in app.error[0].value and not app.dataframe


def test_public_mode_hides_small_counts_and_shares(app):
    app.run()
    assert not app.exception
    lang = _frame(app, "language").query("year == 2025").set_index("language")
    assert lang.loc["Chinese", "n"] == 3
    app.sidebar.toggle[0].set_value(True).run()
    assert not app.exception
    lang = _frame(app, "language").query("year == 2025")
    assert lang.n.isna().all() and lang.percent.isna().all()
    assert _frame(app, "schemes shown")["schemes shown"].isna().all()


def test_retired_schemes_are_not_active_catalogue(app):
    app.run()
    assert set(_frame(app, "schemes shown")["active catalogue now"]) == {1}


def test_a_new_ga_file_shows_without_a_restart(app, data):
    app.run()
    assert not app.exception
    ga = data / "ga" / "landing_behaviour.csv"
    ga.write_text("Landing group,Sessions\nhome,50\n")
    os.utime(ga, (1, 1))  # older than raw/, as a file copied from Drive can be
    app.run()
    assert _frame(app, "Landing group").Sessions.tolist() == [50]
