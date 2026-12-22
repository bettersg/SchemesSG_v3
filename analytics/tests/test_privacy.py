"""Public mode hides small counts and what they can be worked out from (synthetic numbers)."""

import pandas as pd

from schemes_analytics.privacy import count_text, note_text, suppress, suppress_funnel, suppress_ga, suppress_share


def test_small_counts_and_their_shares_are_blanked_zeros_stay():
    df = pd.DataFrame({"year": 2025, "n": [100, 6, 5, 0], "percent": [90.0, 5.4, 4.5, 0.0]})
    out = suppress(df, "n", "year", ("percent",))
    assert out.n.isna().tolist() == [False, True, True, False]
    assert out.percent.isna().tolist() == [False, True, True, False]


def test_a_lone_small_count_takes_the_next_smallest_with_it():
    df = pd.DataFrame({"year": [2025] * 3 + [2026] * 2, "n": [100, 40, 3, 50, 20]})
    out = suppress(df, "n", "year")
    assert out.n.isna().tolist() == [False, True, True, False, False]


def test_share_is_hidden_when_numerator_or_remainder_is_small():
    df = pd.DataFrame({"n": [200, 200, 200, 8], "percent": [50.0, 2.0, 98.0, 50.0]})
    out = suppress_share(df)
    assert out.percent.isna().tolist() == [False, True, True, True]
    assert out.n.isna().tolist() == [False, False, False, True]


def _funnel(burst, dup, noise, legacy=100, v4=0, asked=80):
    total = 1000
    rows = {
        "Search docs (userQuery)": total,
        "  minus synthetic burst days": -burst,
        "  minus repeats within 10 min": -dup,
        "  minus noise (hi, test, digits)": -noise,
        "= Valid searches": total - burst - dup - noise,
        "Chat docs (chatHistory)": legacy + v4,
        "  legacy schema": legacy,
        "  v4 checkpoint schema": v4,
        "  with at least one user question": asked,
    }
    return pd.DataFrame({"year": 2025, "step": list(rows), "count": list(rows.values())})


def test_funnel_hides_what_would_give_a_small_step_back():
    hidden = lambda f: set(f[f["count"].isna()].step.str.strip())  # noqa: E731
    assert hidden(suppress_funnel(_funnel(0, 50, 60))) == set()
    assert hidden(suppress_funnel(_funnel(0, 50, 4))) == {"minus repeats within 10 min", "minus noise (hi, test, digits)"}
    assert hidden(suppress_funnel(_funnel(0, 0, 4))) == {"minus noise (hi, test, digits)", "Search docs (userQuery)"}
    assert hidden(suppress_funnel(_funnel(0, 50, 60, v4=5))) == {"legacy schema", "v4 checkpoint schema"}
    assert hidden(suppress_funnel(_funnel(0, 50, 60, asked=97))) == {"with at least one user question"}


def test_ga_tables_blank_counts_rates_and_averages():
    df = pd.DataFrame(
        {
            "Year month": [202601, 202601, 202601],
            "Landing group": ["a", "b", "c"],
            "Sessions": [1000, 500, 4],
            "Views per session": [1.4, 3.6, 2.0],
            "% sent chat": [5.0, 0.8, 50.0],
        }
    )
    out = suppress_ga(df)
    assert out["Year month"].tolist() == [202601] * 3
    assert out.Sessions.isna().tolist() == [False, True, True]
    assert out["Views per session"].isna().tolist() == [False, False, True]
    assert out["% sent chat"].isna().tolist() == [False, True, True]  # 0.8% of 500 is 4 people


def test_ga_rates_without_a_base_are_hidden():
    out = suppress_ga(pd.DataFrame({"Page": ["a"], "Bounce rate": [0.4]}))
    assert out["Bounce rate"].isna().all()


def test_counts_in_text():
    assert count_text(4, True) == "under 10" and count_text(4, False) == "4" and count_text(1234, True) == "1,234"
    assert note_text("4 legacy chats", True) == "Under 10 legacy chats"
    assert note_text("4 legacy chats", False) == "4 legacy chats"
