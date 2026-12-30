"""Integration tests for approval handler's update-in-place branch."""

import json
from typing import Optional

import pytest

A, B, C = ('https://a.sg/facts.pdf#page=2 "Fact sheet (2022), page 2"', 'https://b.sg/faq "FAQ"', "https://c.sg/form")

def _approval_event(scheme_url: str = "https://example.com/replacement", centres: Optional[str] = None) -> dict:
    return {
        "user": {"id": "U123"},
        "view": {
            "private_metadata": json.dumps(
                {"doc_id": "entry-1", "channel": "C1", "message_ts": "1.0"}
            ),
            "state": {
                "values": {
                    "scheme_name_block": {
                        "scheme_name": {"value": "Existing Scheme"}
                    },
                    "scheme_url_block": {"scheme_url": {"value": scheme_url}},
                    "agency_block": {"agency": {"value": "SkillsFuture SG"}},
                    "image_url_block": {"image_url": {"value": ""}},
                    "centres_block": {"centres": {"value": centres}},
                    "who_is_it_for_block": {
                        "who_is_it_for": {"selected_options": []}
                    },
                    "what_it_gives_block": {
                        "what_it_gives": {"selected_options": []}
                    },
                    "scheme_type_block": {
                        "scheme_type": {"selected_options": []}
                    },
                    "llm_description_block": {
                        "llm_description": {"value": "Updated description."}
                    },
                    "eligibility_block": {"eligibility": {"value": ""}},
                    "how_to_apply_block": {"how_to_apply": {"value": ""}},
                }
            },
        },
    }


def _entry_dict(
    type_of_request: str = "update",
    target_scheme_id: Optional[str] = "scheme-abc",
) -> dict:
    return {
        "typeOfRequest": type_of_request,
        "targetSchemeId": target_scheme_id,
        "Scheme": "Existing Scheme",
        "Link": "https://example.com/replacement",
        "scraped_text": "Some new page text.",
        "llm_fields": {"llm_description": "Updated description."},
    }


def _wire_db(mocker, entry_data: dict, target_status: Optional[str] = "inactive"):
    """Return (db_mock, entry_ref, target_or_new_ref)."""
    db = mocker.MagicMock()
    entry_ref = mocker.MagicMock()
    entry_snap = mocker.MagicMock()
    entry_snap.exists = True
    entry_snap.to_dict.return_value = entry_data
    entry_ref.get.return_value = entry_snap

    target_or_new_ref = mocker.MagicMock()
    target_or_new_ref.id = entry_data.get("targetSchemeId") or "scheme-new"

    target_snap = mocker.MagicMock()
    target_snap.exists = target_status is not None
    target_snap.to_dict.return_value = (
        {"status": target_status} if target_status is not None else None
    )
    target_or_new_ref.get.return_value = target_snap

    def collection(name):
        col = mocker.MagicMock()
        if name == "schemeEntries":
            col.document.return_value = entry_ref
        elif name == "schemes":
            col.document.return_value = target_or_new_ref
        return col

    db.collection.side_effect = collection
    mocker.patch(
        "new_scheme.approval_handler.get_firestore_client", return_value=db
    )
    return db, entry_ref, target_or_new_ref


def _mock_slack(mocker):
    slack = mocker.MagicMock()
    slack.users_info.return_value = {
        "ok": True,
        "user": {"profile": {"email": "rev@example.com"}},
    }
    return slack


def test_update_approval_patches_target_scheme(mocker):
    from new_scheme import approval_handler as mod

    entry_data = _entry_dict()
    db, entry_ref, target_ref = _wire_db(mocker, entry_data)
    mocker.patch.object(
        mod,
        "get_processed_data_from_entry",
        return_value={
            "original_data": {"scraped_text": "Some new page text."},
            "llm_fields": {},
        },
    )
    slack = _mock_slack(mocker)

    mod.handle_new_scheme_approval(slack, _approval_event(), "entry-1")

    target_ref.update.assert_called_once()
    patch = target_ref.update.call_args.args[0]
    assert patch["link"] == "https://example.com/replacement"
    assert patch["scheme"] == "Existing Scheme"
    # The site and search read llm_description before description, so both must carry the reviewed text.
    assert patch["description"] == "Updated description."
    assert patch["llm_description"] == "Updated description."
    assert patch["status"] == "active"
    assert patch["link_check_status_code"] == 200
    assert "last_link_check" in patch
    assert "last_scraped_update" in patch
    assert "last_llm_processed_update" in patch
    assert patch["approved_by"] == "rev@example.com"
    assert patch["source_entry_id"] == "entry-1"
    # The approved link starts clean, so a later failure doesn't inherit the
    # dead link's streak.
    for cleared in (
        "link_check_fail_streak",
        "link_check_fail_class",
        "link_check_error",
        "link_suspect",
        "status_reason",
    ):
        assert patch[cleared] is mod.firestore.DELETE_FIELD

    # Must not have created a new doc
    target_ref.set.assert_not_called()


@pytest.mark.parametrize(
    ("eligibility", "how_to_apply", "expected"),
    [
        # The line with [1] was deleted, so the rest move up, and the same address keeps its number
        (f"- Citizens [2]({B})", f"1. Call [3]({C}) [2]({B})", (f"- Citizens [1]({B})", f"1. Call [2]({C}) [1]({B})")),
        # Lines swapped
        (f"- Age 60 [2]({B})\n- Citizens [1]({A})", "Call.", (f"- Age 60 [1]({B})\n- Citizens [2]({A})", "Call.")),
        # Nothing to change: right numbers, a named link, a bracketed number, an empty field
        (f"- Age 60 [1]({A})", "See the [form](https://a.sg/form) [2026].", None),
        ("", None, None),
    ],
)
@pytest.mark.parametrize("target_scheme_id", ["scheme-abc", None])
def test_source_numbers_are_counted_again_on_approval(mocker, eligibility, how_to_apply, expected, target_scheme_id):
    from new_scheme import approval_handler as mod

    entry_data = _entry_dict("update" if target_scheme_id else "new", target_scheme_id)
    _, entry_ref, scheme_ref = _wire_db(mocker, entry_data)
    mocker.patch.object(mod, "get_processed_data_from_entry", return_value={"llm_fields": {}})
    event = _approval_event()
    values = event["view"]["state"]["values"]
    values["eligibility_block"]["eligibility"]["value"] = eligibility
    values["how_to_apply_block"]["how_to_apply"]["value"] = how_to_apply

    mod.handle_new_scheme_approval(_mock_slack(mocker), event, "entry-1")

    saved = (scheme_ref.update if target_scheme_id else scheme_ref.set).call_args.args[0]
    want = expected or (eligibility, how_to_apply)
    assert (saved["eligibility"], saved["how_to_apply"]) == want
    entry = entry_ref.update.call_args.args[0]["llm_fields"]
    assert (entry["eligibility"], entry["how_to_apply"]) == want


LIVE = {
    "status": "active",
    "address": ["1 Bedok Road, Singapore 460001", "2 Tampines Road, Singapore 520002"],
    "phone": ["6111 1111", ""],
    "email": "",
    "planning_area": ["BEDOK", "TAMPINES"],
}


def _open_and_approve(mocker, entry_data, live, edit=lambda text: text):
    """Open the form for this entry, change the Centres box, and approve. Returns what was saved, and the Slack client."""
    from new_scheme import approval_handler as mod
    from new_scheme.new_scheme_blocks import build_new_scheme_review_modal

    db, entry_ref, scheme_ref = _wire_db(mocker, entry_data)
    scheme_ref.get.return_value.to_dict.return_value = live
    mocker.patch.object(mod, "get_firestore_client", return_value=db)
    modal = build_new_scheme_review_modal("{}", mod.get_processed_data_from_entry("entry-1"))
    text = next(block for block in modal["blocks"] if block.get("block_id") == "centres_block")["element"]["initial_value"]
    slack = _mock_slack(mocker)

    answer = mod.handle_new_scheme_approval(slack, _approval_event(centres=edit(text)), "entry-1")

    call = scheme_ref.update.call_args or scheme_ref.set.call_args
    return answer, call and call.args[0], slack


@pytest.mark.parametrize("draft", [{}, {"address": "1 Bedok Road, Singapore 460001", "phone": "6111 1111"}])
def test_an_unchanged_update_keeps_every_live_centre(mocker, draft):
    entry = {**_entry_dict(), "llm_fields": draft, "planning_area": "BEDOK" if draft else "No Location"}

    answer, saved, slack = _open_and_approve(mocker, entry, LIVE)

    assert answer == {"response_action": "clear"}
    assert {name: saved[name] for name in ("address", "phone", "email", "planning_area")} == {
        name: LIVE[name] for name in ("address", "phone", "email", "planning_area")
    }
    assert "No planning area" not in slack.chat_postMessage.call_args.kwargs["text"]


@pytest.mark.parametrize("address", [["3 Public Office, Singapore 760003"], []])
def test_live_addresses_do_not_come_back_when_the_draft_is_complete(mocker, address):
    """A correction down to one centre, or a shelter whose address must stay private."""
    draft = {"address": address, "phone": [""] * len(address), "email": [""] * len(address)}
    entry = {**_entry_dict(), "llm_fields": draft, "planning_area": ["YISHUN"] * len(address)}

    _, saved, _ = _open_and_approve(mocker, entry, LIVE)

    assert saved["address"] == (address[0] if address else "") and "Bedok" not in str(saved) and "BEDOK" not in str(saved)


def test_a_reviewer_can_add_a_centre_and_is_told_when_it_has_no_area(mocker):
    mocker.patch("new_scheme.centres._look_up", return_value={"3 Yishun Road, Singapore 760003": "YISHUN"})
    entry = {**_entry_dict("new", None), "llm_fields": {"address": "1 Bedok Road, Singapore 460001"}, "planning_area": "BEDOK"}

    _, saved, slack = _open_and_approve(
        mocker, entry, None, lambda text: f"{text}\n3 Yishun Road, Singapore 760003 | 6333 3333\nThe Hut, Pulau Ubin"
    )

    assert saved["planning_area"] == ["BEDOK", "YISHUN", "No Location"] and saved["phone"] == ["", "6333 3333", ""]
    assert saved["address"][2] == "The Hut, Pulau Ubin" and "centres" not in saved
    assert "No planning area was found for: The Hut, Pulau Ubin." in slack.chat_postMessage.call_args.kwargs["text"]


def test_a_reviewer_can_remove_a_centre_and_one_centre_is_saved_as_text(mocker):
    _, saved, _ = _open_and_approve(mocker, _entry_dict(), LIVE, lambda text: text.splitlines()[1])

    assert (saved["address"], saved["planning_area"]) == ("2 Tampines Road, Singapore 520002", "TAMPINES")


def test_a_line_that_cannot_be_read_saves_nothing(mocker):
    answer, saved, _ = _open_and_approve(mocker, _entry_dict(), LIVE, lambda text: "a | b | c | d")

    assert "too many parts" in answer["errors"]["centres_block"] and saved is None


def test_a_form_from_before_the_centres_box_saves_nothing(mocker):
    from new_scheme import approval_handler as mod

    _, _, target_ref = _wire_db(mocker, _entry_dict())
    event = _approval_event()
    del event["view"]["state"]["values"]["centres_block"]

    assert "out of date" in mod.handle_new_scheme_approval(_mock_slack(mocker), event, "entry-1")["errors"]["scheme_name_block"]
    target_ref.update.assert_not_called()


def test_update_approval_writes_update_flavored_slack(mocker):
    from new_scheme import approval_handler as mod

    entry_data = _entry_dict()
    _wire_db(mocker, entry_data)
    mocker.patch.object(
        mod,
        "get_processed_data_from_entry",
        return_value={"original_data": {"scraped_text": ""}, "llm_fields": {}},
    )

    update_msg_builder = mocker.patch.object(
        mod, "build_scheme_update_approved_message", return_value={"blocks": []}
    )
    new_msg_builder = mocker.patch.object(
        mod, "build_new_scheme_approved_message", return_value={"blocks": []}
    )
    slack = _mock_slack(mocker)

    mod.handle_new_scheme_approval(slack, _approval_event(), "entry-1")

    update_msg_builder.assert_called_once()
    new_msg_builder.assert_not_called()
    kwargs = update_msg_builder.call_args.kwargs
    assert kwargs["target_scheme_id"] == "scheme-abc"
    assert kwargs["new_url"] == "https://example.com/replacement"


def test_update_approval_persists_resulting_id_on_entry(mocker):
    from new_scheme import approval_handler as mod

    entry_data = _entry_dict()
    db, entry_ref, target_ref = _wire_db(mocker, entry_data)
    mocker.patch.object(
        mod,
        "get_processed_data_from_entry",
        return_value={"original_data": {"scraped_text": ""}, "llm_fields": {}},
    )
    slack = _mock_slack(mocker)

    mod.handle_new_scheme_approval(slack, _approval_event(), "entry-1")

    # entry_ref.update called once to write approval status
    entry_ref.update.assert_called_once()
    entry_patch = entry_ref.update.call_args.args[0]
    assert entry_patch["approved_scheme_id"] == "scheme-abc"
    assert entry_patch["Status"] == "approved"


def test_new_approval_still_creates_doc(mocker):
    from new_scheme import approval_handler as mod

    entry_data = _entry_dict(type_of_request="new", target_scheme_id=None)
    db, entry_ref, new_doc_ref = _wire_db(mocker, entry_data)
    mocker.patch.object(
        mod,
        "get_processed_data_from_entry",
        return_value={"original_data": {"scraped_text": ""}, "llm_fields": {}},
    )
    slack = _mock_slack(mocker)

    mod.handle_new_scheme_approval(slack, _approval_event(), "entry-1")

    new_doc_ref.set.assert_called_once()
    new_doc_ref.update.assert_not_called()


def test_update_rejection_uses_update_flavored_message(mocker):
    from new_scheme import approval_handler as mod

    entry_data = _entry_dict()
    db, entry_ref, target_ref = _wire_db(mocker, entry_data)

    update_reject_builder = mocker.patch.object(
        mod, "build_scheme_update_rejected_message", return_value={"blocks": []}
    )
    new_reject_builder = mocker.patch.object(
        mod, "build_new_scheme_rejected_message", return_value={"blocks": []}
    )
    slack = mocker.MagicMock()

    mod.handle_new_scheme_rejection(
        slack, "entry-1", "C1", "1.0", "U123", reason="bad fit"
    )

    # Target scheme doc untouched
    target_ref.update.assert_not_called()
    target_ref.set.assert_not_called()

    # Entry marked rejected
    entry_ref.update.assert_called_once()
    assert entry_ref.update.call_args.args[0]["Status"] == "rejected"

    update_reject_builder.assert_called_once()
    new_reject_builder.assert_not_called()
    kwargs = update_reject_builder.call_args.kwargs
    assert kwargs["target_scheme_id"] == "scheme-abc"
    assert kwargs["reason"] == "bad fit"


def test_new_rejection_uses_new_flavored_message(mocker):
    from new_scheme import approval_handler as mod

    entry_data = _entry_dict(type_of_request="new", target_scheme_id=None)
    _wire_db(mocker, entry_data)

    update_reject_builder = mocker.patch.object(
        mod, "build_scheme_update_rejected_message", return_value={"blocks": []}
    )
    new_reject_builder = mocker.patch.object(
        mod, "build_new_scheme_rejected_message", return_value={"blocks": []}
    )
    slack = mocker.MagicMock()

    mod.handle_new_scheme_rejection(
        slack, "entry-1", "C1", "1.0", "U123", reason=None
    )

    new_reject_builder.assert_called_once()
    update_reject_builder.assert_not_called()


def test_update_approval_warns_when_target_status_active(mocker, caplog):
    """Approving update-in-place against an active target should log a warning."""
    import logging

    from new_scheme import approval_handler as mod

    entry_data = _entry_dict()
    _wire_db(mocker, entry_data, target_status="active")
    mocker.patch.object(
        mod,
        "get_processed_data_from_entry",
        return_value={"original_data": {"scraped_text": ""}, "llm_fields": {}},
    )
    slack = _mock_slack(mocker)

    warnings: list[str] = []

    def _capture_warning(msg, *args, **kwargs):
        warnings.append(str(msg))

    mocker.patch.object(mod.logger, "warning", side_effect=_capture_warning)

    with caplog.at_level(logging.WARNING):
        mod.handle_new_scheme_approval(slack, _approval_event(), "entry-1")

    assert any(
        "scheme-abc" in w and "'active'" in w for w in warnings
    ), f"expected active-status warning; got: {warnings}"


def test_update_approval_no_warning_when_target_inactive(mocker):
    """Approving update-in-place against inactive target should not warn about status."""
    from new_scheme import approval_handler as mod

    entry_data = _entry_dict()
    _wire_db(mocker, entry_data, target_status="inactive")
    mocker.patch.object(
        mod,
        "get_processed_data_from_entry",
        return_value={"original_data": {"scraped_text": ""}, "llm_fields": {}},
    )
    slack = _mock_slack(mocker)

    warnings: list[str] = []

    def _capture_warning(msg, *args, **kwargs):
        warnings.append(str(msg))

    mocker.patch.object(mod.logger, "warning", side_effect=_capture_warning)

    mod.handle_new_scheme_approval(slack, _approval_event(), "entry-1")

    assert not any("current status" in w for w in warnings)
