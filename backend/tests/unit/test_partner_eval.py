"""Partner eval: sheet spellings map to terms, gold applies edits at NCSS-parent level, scoring counts parents."""

import json
import sys
from argparse import Namespace
from pathlib import Path

import pytest


BACKEND = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(BACKEND / "scripts/ncss_eval"))
sys.path.insert(0, str(BACKEND / "scheme-processor"))

import partner_eval as pe  # noqa: E402


def test_sheet_spellings_map_to_canonical_terms():
    assert pe.canonical("scheme_type", "Child & Youth Emotional Support ") == "Child and youth emotional support"
    assert pe.canonical("scheme_type", "1, Protection from violence") == "Protection from Violence"
    assert pe.canonical("scheme_type", "Mental health") == "Mental Health"
    assert pe.canonical("what_it_gives", "Information & Referral Services") == "Information and referral services"
    assert pe.canonical("what_it_gives", "Helpline/hotline") == "Helpline services"
    assert pe.canonical("who_is_it_for", "Pre-school children") == "Preschool children (4-6)"
    assert pe.canonical("who_is_it_for", "Youths aged 12 to 18 with referrals") is None


def test_parents_roll_terms_up_to_ncss_labels():
    assert pe.parents("what_it_gives", ["Educational programmes"]) == {"Psychoeducation", "Training"}
    assert pe.parents("who_is_it_for", ["Primary school children (7-12)", "Youth"]) == {"Children", "Youths"}
    assert pe.parents("scheme_type", ["Child and youth emotional support"]) == {"Intrapersonal challenges"}


def _sheet_row(n, **tags):
    return {
        "row": n,
        "programme": f"Programme {n}",
        "agency": "Agency",
        "overview": "",
        "outcome": "",
        "unmapped": [],
        "scheme_type": [],
        "who_is_it_for": [],
        "what_it_gives": [],
        **tags,
    }


def _build(tmp_path, rows, edits):
    sheet, ed, out = tmp_path / "sheet.json", tmp_path / "edits.json", tmp_path / "gold.json"
    sheet.write_text(json.dumps(rows))
    ed.write_text(json.dumps(edits))
    pe.cmd_build_gold(Namespace(sheet=str(sheet), edits=str(ed), out=str(out)))
    return {g["row"]: g for g in json.loads(out.read_text())}


def test_gold_applies_partner_edits_to_as_reviewed_parents(tmp_path):
    rows = [
        _sheet_row(
            1,
            scheme_type=["Child and youth emotional support"],
            what_it_gives=["Educational programmes"],
            who_is_it_for=["Primary school children (7-12)", "Youth"],
        ),
        _sheet_row(2, what_it_gives=["Counselling"]),
    ]
    gold = _build(
        tmp_path,
        rows,
        {
            "1": {
                "need": {"remove": ["Intrapersonal challenges"], "add": ["Social support"]},
                "intervention": {"remove": ["Training"]},
                "who": {"remove": ["Children"]},
            },
            "2": {"exclude": "wrong link"},
        },
    )
    assert gold[1]["need"] == ["Social support"]
    assert gold[1]["intervention"] == ["Psychoeducation"]
    assert gold[1]["who"] == ["Youths"]
    assert gold[2]["exclude"] == "wrong link"


def test_gold_rejects_unknown_labels_missing_rows_and_stale_removes(tmp_path):
    rows = [_sheet_row(1, what_it_gives=["Counselling"])]
    with pytest.raises(SystemExit, match="not an NCSS intervention label"):
        _build(tmp_path, rows, {"1": {"intervention": {"add": ["Counseling"]}}})
    with pytest.raises(SystemExit, match="rows without an edit entry"):
        _build(tmp_path, rows, {})
    with pytest.raises(SystemExit, match="not in as-reviewed parents"):
        _build(tmp_path, rows, {"1": {"intervention": {"remove": ["Therapy"]}}})


def test_score_counts_parent_labels_per_field():
    gold = [{"row": 1, "need": ["Mental health"], "intervention": ["Counselling", "Therapy"], "who": ["Youths"]}]
    preds = {
        1: {"need": {"Mental health"}, "intervention": {"Counselling", "Befriending"}, "who": {"Youths", "Children"}}
    }
    scores, misses = pe.score_once(gold, preds)
    assert scores["need"][:3] == (1.0, 1.0, 1.0)
    assert scores["intervention"][3:] == (1, 1, 1)
    assert scores["who"][3:] == (1, 1, 0)
    assert misses[1] == ["intervention: +['Befriending'] -['Therapy']", "who: +['Children'] -[]"]
