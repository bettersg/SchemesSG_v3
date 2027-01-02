"""Contracts for how the scheme-entry trigger treats a link another scheme already has."""

import pytest
from batch_jobs.entry_review import entry_notes
from new_scheme import trigger_new_scheme_pipeline as trigger
from new_scheme import url_utils


SHARED = "https://www.example.org/services/youth-outreach/"


@pytest.fixture
def processor(mocker, fake_firestore, fake_slack_client):
    fake_firestore.seed("schemes", "owner", {"scheme": "Youth Outreach", "link": SHARED, "status": "active"})
    fake_firestore.seed("schemes", "target", {"scheme": "Online Outreach", "link": "https://old.example.org/online"})
    for module in (trigger, url_utils):
        mocker.patch.object(module, "get_firestore_client", return_value=fake_firestore)
    mocker.patch.object(trigger, "get_slack_client", return_value=fake_slack_client)
    mocker.patch.object(trigger, "get_slack_channel", return_value="C-review")

    def process(url, json, **_):
        # The scheme-processor scrapes, and puts the draft up for review.
        fake_firestore.collection("schemeEntries").document(json["doc_id"]).update(
            {"pipeline_status": "completed", "review_status": "pending"}
        )
        response = mocker.Mock()
        response.json.return_value = {"success": True}
        return response

    return mocker.patch.object(trigger.requests, "post", side_effect=process)


def _submit(fake_firestore, entry_id, **entry):
    fake_firestore.seed("schemeEntries", entry_id, entry)
    trigger.process_new_scheme_entry(entry_id, entry)
    return fake_firestore.get_document("schemeEntries", entry_id)


def test_update_to_another_schemes_link_is_still_reviewed_with_a_warning(processor, fake_firestore, fake_slack_client):
    stored = _submit(
        fake_firestore, "entry-update", typeOfRequest="update", targetSchemeId="target", Scheme="Online", Link=SHARED
    )

    processor.assert_called_once()
    assert (stored["pipeline_status"], stored["review_status"]) == ("completed", "pending")
    assert fake_slack_client.posted_messages == []
    [warning] = [note for note in entry_notes(stored, {}) if "with this link too" in note]
    assert "Youth Outreach (owner)" in warning
    # Two programmes can share a page, so the note must say when to approve, not only when to reject.
    assert "Different programmes on one page: approve" in warning and "The same programme: reject this, and ask to retire" in warning


@pytest.mark.parametrize("name", ["Youth Outreach", "YOUTH OUTREACH!"])
def test_new_scheme_with_a_listed_link_and_name_is_stopped(processor, fake_firestore, fake_slack_client, name):
    stored = _submit(fake_firestore, "entry-new", typeOfRequest="New", Scheme=name, Link=SHARED)

    processor.assert_not_called()
    assert (stored["pipeline_status"], stored["duplicate_scheme_id"]) == ("duplicate", "owner")
    assert len(fake_slack_client.posted_messages) == 1


def test_five_schemes_can_share_one_page(processor, fake_firestore, fake_slack_client):
    """Each gets a row, and the row names the others. Before, all but the first were stopped and nobody reviewed them."""
    for town in ("Yishun", "Tampines", "Hougang"):
        fake_firestore.seed("schemes", town, {"scheme": f"Family Centre ({town})", "link": SHARED, "status": "active"})

    stored = _submit(fake_firestore, "entry-5", typeOfRequest="New", Scheme="Family Centre (Buangkok)", Link=SHARED)

    processor.assert_called_once()
    assert stored["review_status"] == "pending" and fake_slack_client.posted_messages == []
    [note] = [note for note in entry_notes(stored, {}) if "with this link too" in note]
    assert all(f"Family Centre ({town})" in note for town in ("Yishun", "Tampines", "Hougang")) and "Youth Outreach" in note
    assert note.endswith("The same programme: reject this")
    # The same one again is stopped, whichever of the four it is
    again = _submit(fake_firestore, "entry-6", typeOfRequest="New", Scheme="Family Centre (Tampines)", Link=SHARED)
    assert (again["pipeline_status"], again["duplicate_scheme_id"]) == ("duplicate", "Tampines")
