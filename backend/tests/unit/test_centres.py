"""Several centres for one scheme: read from Firestore, shown as lines in the Slack form, and saved as lists again."""

import json
import time
from pathlib import Path

import pytest
from new_scheme import centres
from new_scheme.centres import Centre, add_areas, parse_lines, read_centres, to_fields, to_lines, with_live
from new_scheme.new_scheme_blocks import build_new_scheme_review_modal


BACKEND = Path(__file__).resolve().parents[2]
AMK = "463 Ang Mo Kio Avenue 10 #01-1132, Singapore 560463"
SENGKANG = "193 Rivervale Drive #01-787, Singapore 540193"
PUNGGOL = "677B Punggol Drive #01-774, Singapore 822677"
THREE = {
    "address": [AMK, SENGKANG, PUNGGOL],
    "phone": ["6038 4040", "", "6111 2222, 6111 3333"],
    "email": ["", "a@b.sg", ""],
    "planning_area": ["ANG MO KIO", "SENGKANG", "PUNGGOL"],
}


@pytest.fixture(autouse=True)
def no_onemap(monkeypatch):
    def refuse():
        raise AssertionError("looked up an area that was known")

    monkeypatch.setattr(centres, "PlanningAreaService", refuse)


def approve_unchanged(fields):
    known = read_centres(fields, fields.get("planning_area"))
    text, hidden = to_lines(known)
    return to_fields(add_areas([*parse_lines(text), *hidden], known))


@pytest.mark.parametrize(
    "fields",
    [
        THREE,  # a missing phone or email in the middle keeps its place
        {"address": AMK, "phone": "6038 4040", "email": "a@b.sg", "planning_area": "ANG MO KIO"},
        {"address": "", "phone": "6038 4040, 6111 2222", "email": "", "planning_area": "No Location"},
        {"address": "", "phone": "", "email": "a@b.sg", "planning_area": "No Location"},
        {"address": "", "phone": "", "email": "", "planning_area": "No Location"},
        {"address": "", "phone": "", "email": "", "planning_area": ["BEDOK", "TAMPINES"]},  # areas only
        {"address": "", "phone": "", "email": "", "planning_area": "South East District"},  # not one of the 55 areas
        {"address": "", "phone": ["6038 4040", "6111 2222"], "email": "", "planning_area": ["BEDOK", "TAMPINES"]},
        {"address": [AMK, "Tent @ City Square"], "phone": "", "email": "", "planning_area": ["ANG MO KIO", "No Location"]},
    ],
)
def test_approving_without_changes_keeps_every_centre(fields, monkeypatch):
    monkeypatch.setattr(centres, "_look_up", lambda addresses, seconds: {})  # an address that has no area is tried again

    assert approve_unchanged(fields) == fields


def test_old_shapes_are_read_as_the_site_shows_them():
    one_phone = read_centres({"address": [AMK, PUNGGOL], "phone": "6038 4040"}, ["ANG MO KIO", "PUNGGOL"])
    assert [each.phone for each in one_phone] == ["6038 4040", "6038 4040"]
    more_phones = read_centres({"address": [AMK, PUNGGOL], "phone": ["1", "2", "3"]}, ["ANG MO KIO"])
    assert [each.phone for each in more_phones] == ["1", "2, 3"] and {each.area for each in more_phones} == {""}
    assert read_centres({"address": AMK, "phone": ["6038 4040", "6111 2222"]}, "ANG MO KIO") == [
        Centre(AMK, "6038 4040, 6111 2222", "", "ANG MO KIO")
    ]
    assert read_centres({}, None) == [] == read_centres({"address": None}, "No Location")


def test_a_reviewer_can_type_a_centre_in_short():
    assert parse_lines(f"\n{PUNGGOL}\n6038 4040 | a@b.sg\na@b.sg\n{AMK} | a@b.sg\nbedok | 6038 4040\n| 6038 4040\n | |\n") == [
        Centre(PUNGGOL), Centre("", "6038 4040", "a@b.sg"), Centre("", "", "a@b.sg"), Centre(AMK, "", "a@b.sg"),
        Centre("", "6038 4040", "", "BEDOK"), Centre("", "6038 4040"),
    ]  # fmt: skip
    with pytest.raises(ValueError, match="too many parts"):
        parse_lines(f"{AMK} | 6038 4040 | a@b.sg | BEDOK")
    assert parse_lines(None) == []


def test_only_new_addresses_are_looked_up(monkeypatch):
    asked = []
    monkeypatch.setattr(centres, "_look_up", lambda addresses, seconds: asked.extend(addresses) or {PUNGGOL: "PUNGGOL"})
    known = [Centre(AMK, area="ANG MO KIO"), Centre(SENGKANG, area="No Location")]

    found = add_areas([Centre("Blk 463 AMK Ave 10 S 560463"), Centre(PUNGGOL), Centre("Nowhere")], known)

    assert [each.area for each in found] == ["ANG MO KIO", "PUNGGOL", ""] and asked == [PUNGGOL, "Nowhere"]


def test_a_slow_lookup_does_not_hold_up_slack(monkeypatch):
    class Slow:
        def get_planning_area(self, address):
            time.sleep(0 if address == AMK else 1)
            return "ANG MO KIO"

    monkeypatch.setattr(centres, "PlanningAreaService", Slow)
    monkeypatch.setattr(centres, "LOOKUP_SECONDS", 0.2)
    started = time.monotonic()

    assert [each.area for each in add_areas([Centre(AMK), Centre(PUNGGOL)], [])] == ["ANG MO KIO", ""]
    assert time.monotonic() - started < 0.8


def test_a_draft_with_one_centre_does_not_hide_the_live_ones():
    live = read_centres(THREE, THREE["planning_area"])
    other = Centre("1 New Road, Singapore 059564", "6222 0000", "", "OUTRAM")

    merged = with_live([Centre("Blk 463 Ang Mo Kio Ave 10, Singapore 560463", "6999 0000", "", "ANG MO KIO")], live)
    assert [each.phone for each in merged] == ["6999 0000", "", "6111 2222, 6111 3333"]
    assert with_live([other], live) == [*live, other]
    assert with_live([], live) == live
    assert with_live(live[:2], live) == live
    assert with_live([other], live[:1]) == [other]


def test_centres_that_do_not_fit_in_the_box_are_kept():
    many = [Centre(f"{n} Example Street With A Long Name #01-{n:02}, Singapore {100000 + n}", "6038 4040", "", "BEDOK") for n in range(90)]
    text, hidden = to_lines(many)

    assert len(text) <= 3000 and hidden and [*add_areas(parse_lines(text), many), *hidden] == many
    modal = json.dumps(build_new_scheme_review_modal("{}", {"llm_fields": {}, "centres": many}))
    assert f"{len(hidden)} more don't fit here" in modal


def test_the_form_has_one_box_for_centres():
    modal = build_new_scheme_review_modal("{}", {"llm_fields": {}, "centres": read_centres(THREE, THREE["planning_area"])})
    boxes = {block.get("block_id"): block for block in modal["blocks"]}

    assert boxes["centres_block"]["element"]["initial_value"].splitlines() == [
        f"{AMK} | 6038 4040", f"{SENGKANG} |  | a@b.sg", f"{PUNGGOL} | 6111 2222, 6111 3333"
    ]  # fmt: skip
    assert not {"address_block", "phone_block", "email_block", "planning_area_block"} & set(boxes)


def test_two_centres_in_one_building_both_stay():
    live = [Centre("5 Bedok Road #01-01, Singapore 460005", "6111 1111"), Centre("5 Bedok Road #02-02, Singapore 460005", "6222 2222")]
    second = Centre("Blk 5 Bedok Road # 02-02 S460005", "6999 9999")

    assert [each.phone for each in with_live([second], live)] == ["6111 1111", "6999 9999"]
    assert centres.left_out([second], live) == live[:1]
    assert len(with_live([Centre("5 Bedok Road, Singapore 460005")], live)) == 2


def test_a_list_of_one_or_none_is_complete():
    one = [Centre(AMK, "6038 4040", "", "ANG MO KIO")]

    for given in (one, []):
        fields = to_fields(given, complete=True)
        assert centres.is_complete(fields) and read_centres(fields, fields["planning_area"]) == given
    assert not centres.is_complete(to_fields(one)) and not centres.is_complete({})


@pytest.mark.parametrize("name", ["onemap.py", "centres.py"])
def test_both_services_have_the_same_copy(name):
    assert (BACKEND / "functions/new_scheme" / name).read_text() == (BACKEND / "scheme-processor/app/clients" / name).read_text()
