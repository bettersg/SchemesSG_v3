"""The pairwise judge counts a win only when both presentation orders pick the same response."""

import sys
from pathlib import Path


sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "scripts"))

import score_pairwise_from_traces as sp  # noqa: E402


def test_same_response_in_both_orders_wins():
    # Candidate shown second, then first: "2" then "1" both mean the candidate.
    result = sp.reconcile({"overall": "2"}, {"overall": "1"})

    assert result["overall"] == "candidate"


def test_a_pick_that_follows_the_position_is_a_tie():
    # "1" both times is the first slot both times: baseline once, candidate once.
    result = sp.reconcile({"overall": "1"}, {"overall": "1"})

    assert result["overall"] == "tie"


def test_missing_or_tie_picks_are_ties():
    result = sp.reconcile({"overall": "tie", "grounded": "1"}, {"overall": "1"})

    assert result["overall"] == "tie"
    assert result["cards"] == "tie"
    assert result["grounded"] == "tie"
