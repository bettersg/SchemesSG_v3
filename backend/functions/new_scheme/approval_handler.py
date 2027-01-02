"""
Saves the decision on a submission (schemeEntries): a new scheme, an update or a retirement.

``approve_entry``, ``retire_entry`` and ``reject_entry`` write to Firestore, each in one batch. The Notion review board calls
them (batch_jobs/notion_content_review.py). The ``handle_*`` functions call them for review cards that were posted to Slack
before reviews moved to Notion (#637), and answer in Slack.
"""

import json
import re
from datetime import datetime, timezone
from typing import Any, Collection, Dict, Optional

from fb_manager.firebaseManager import get_firestore_client
from firebase_admin import firestore
from google.cloud.firestore_v1 import SERVER_TIMESTAMP
from loguru import logger
from slack_sdk.errors import SlackApiError
from slack_sdk.web import WebClient
from utils.scheme_lifecycle import RETIRED_STATUS, retirement_validation_error

from new_scheme.centres import add_areas, is_complete, parse_lines, read_centres, to_fields, to_lines, with_live
from new_scheme.new_scheme_blocks import (
    build_new_scheme_approved_message,
    build_new_scheme_rejected_message,
    build_scheme_retirement_approved_message,
    build_scheme_retirement_rejected_message,
    build_scheme_update_approved_message,
    build_scheme_update_rejected_message,
)


# Fields that an approval saves under the same name in the form, the entry and the scheme
SAME_NAME = (
    "summary", "eligibility", "how_to_apply", "agency", "address", "phone", "email", "service_area", "search_booster", "planning_area",
)  # fmt: skip
TAGS = ("who_is_it_for", "what_it_gives", "scheme_type")


def approve_entry(
    db,
    entry_id: str,
    entry: Dict[str, Any],
    approved: Dict[str, Any],
    reviewer: str,
    changed: Optional[Collection[str]] = None,
    reviewer_edits: Optional[Dict[str, Any]] = None,
) -> str:
    """Save an approved new scheme or update, and mark its entry. Returns the scheme's ID.

    Args:
        approved: every reviewed value, named as in the review form (scheme_name, scheme_url, image_url, ...)
        reviewer: an email when we have one, else a Slack or Notion user ID
        changed: for an update, the scheme fields to write. None writes all of them
        reviewer_edits: {field: when} for values that a reviewer typed, which the AI must not replace. None leaves it as it is
    """
    is_update = (entry.get("typeOfRequest") or "").lower() == "update" and bool(entry.get("targetSchemeId"))
    description = approved.get("llm_description", "")
    fields = {
        "scheme": approved.get("scheme_name"),
        "link": approved.get("scheme_url"),
        "image": approved.get("image_url"),
        "description": description,
        "llm_description": description,
        **{name: approved.get(name, []) for name in TAGS},
        **{name: approved.get(name) for name in SAME_NAME},
    }
    decided = {"approved_by": reviewer, "approved_at": SERVER_TIMESTAMP}
    saved = {
        **decided,
        "status": "active",
        "source_entry_id": entry_id,
        "scraped_text": entry.get("scraped_text", ""),
        "last_scraped_update": SERVER_TIMESTAMP,
        "last_llm_processed_update": SERVER_TIMESTAMP,
    }
    if reviewer_edits is not None:
        saved["reviewer_edits"] = reviewer_edits
    batch = db.batch()
    if is_update:
        scheme_ref = db.collection("schemes").document(entry["targetSchemeId"])
        batch.update(
            scheme_ref,
            {
                **{name: value for name, value in fields.items() if changed is None or name in changed},
                **saved,
                "link_check_status_code": 200,
                "last_link_check": SERVER_TIMESTAMP,
                # The approved link starts with a clean slate: without this the old
                # fail streak survives and one more hard-dead check delists it again.
                "link_check_fail_streak": firestore.DELETE_FIELD,
                "link_check_fail_class": firestore.DELETE_FIELD,
                "link_check_error": firestore.DELETE_FIELD,
                "link_suspect": firestore.DELETE_FIELD,
                "status_reason": firestore.DELETE_FIELD,
            },
        )
    else:
        scheme_ref = db.collection("schemes").document()
        batch.set(scheme_ref, {**fields, **saved, "created_at": SERVER_TIMESTAMP})
    batch.update(
        db.collection("schemeEntries").document(entry_id),
        {
            **decided,
            "Status": "approved",
            "review_status": firestore.DELETE_FIELD,
            "approved_scheme_id": scheme_ref.id,
            # Store the reviewed/edited data
            "reviewed_data": approved,
            "Scheme": approved.get("scheme_name"),
            "Link": approved.get("scheme_url"),
            "llm_fields": {
                name: fields[name] for name in (*TAGS, "llm_description", *SAME_NAME) if name != "planning_area"
            },
            "planning_area": approved.get("planning_area"),
            "logo_url": approved.get("image_url"),
        },
    )
    batch.commit()
    logger.info(f"Entry {entry_id} approved: scheme {scheme_ref.id} {'updated' if is_update else 'created'}")
    return scheme_ref.id


def retire_entry(db, entry_id: str, reviewer: str) -> Optional[Dict[str, Any]]:
    """Retire the scheme that an entry asks for, and remove its search embedding, in one batch. Returns the scheme as it was,
    or None when this entry was already approved. Raises ValueError when it can't be retired."""
    entry_ref = db.collection("schemeEntries").document(entry_id)
    entry_snap = entry_ref.get()
    if not entry_snap.exists:
        raise ValueError(f"Retirement entry {entry_id!r} does not exist")

    entry_data = entry_snap.to_dict() or {}
    if entry_data.get("Status") == "approved":
        logger.info(f"Retirement entry {entry_id} is already approved")
        return None
    if (entry_data.get("typeOfRequest") or "").lower() != "retire":
        raise ValueError(f"Entry {entry_id!r} is not a retirement request")

    target_scheme_id = entry_data.get("targetSchemeId")
    reason = entry_data.get("retiredReason")
    merged_into = entry_data.get("mergedInto")
    if not target_scheme_id or not reason:
        raise ValueError("Retirement entry is missing targetSchemeId or retiredReason")
    target_ref = db.collection("schemes").document(target_scheme_id)
    target_snap = target_ref.get()
    if not target_snap.exists:
        raise ValueError(f"Target scheme {target_scheme_id!r} does not exist")
    target_data = target_snap.to_dict() or {}

    if target_data.get("status") == RETIRED_STATUS:
        if target_data.get("retirement_entry_id") == entry_id:
            logger.info(f"Scheme {target_scheme_id} is already retired by this entry")
            return None
        raise ValueError(f"Target scheme {target_scheme_id!r} is already retired")

    validation_error = retirement_validation_error(target_scheme_id, merged_into)
    if validation_error:
        raise ValueError(validation_error)

    merge_target_exists = True
    merge_data = None
    if merged_into:
        merge_snap = db.collection("schemes").document(merged_into).get()
        merge_data = merge_snap.to_dict() if merge_snap.exists else {}
        merge_target_exists = merge_snap.exists

    validation_error = retirement_validation_error(
        target_scheme_id,
        merged_into,
        merge_target_exists=merge_target_exists,
        merge_target_data=merge_data,
    )
    if validation_error:
        raise ValueError(validation_error)

    batch = db.batch()
    batch.update(
        target_ref,
        {
            "status": RETIRED_STATUS,
            "retired_reason": reason,
            "merged_into": merged_into or firestore.DELETE_FIELD,
            "retired_at": SERVER_TIMESTAMP,
            "retired_by": reviewer,
            "retirement_entry_id": entry_id,
            "status_updated_at": SERVER_TIMESTAMP,
        },
    )
    batch.update(
        entry_ref,
        {
            "Status": "approved",
            "review_status": firestore.DELETE_FIELD,
            "pipeline_status": "approved",
            "approved_by": reviewer,
            "approved_at": SERVER_TIMESTAMP,
            "approved_scheme_id": target_scheme_id,
            "reviewed_data": {
                "targetSchemeId": target_scheme_id,
                "retiredReason": reason,
                "mergedInto": merged_into,
            },
        },
    )
    embedding_ref = db.collection("schemes_embeddings").document(target_scheme_id)
    batch.delete(embedding_ref)
    batch.commit()
    return {**target_data, "scheme_id": target_scheme_id, "merged_into": merged_into}


def reject_entry(db, entry_id: str, reviewer: str, reason: Optional[str] = None) -> None:
    db.collection("schemeEntries").document(entry_id).update(
        {
            "Status": "rejected",
            "pipeline_status": "rejected",
            "review_status": firestore.DELETE_FIELD,
            "rejected_by": reviewer,
            "rejected_at": SERVER_TIMESTAMP,
            "rejection_reason": reason,
        }
    )


def reviewer_email(slack_client: WebClient, reviewer_id: str) -> str:
    """The Slack user's email, or their Slack ID when Slack doesn't give it."""
    try:
        user_info = slack_client.users_info(user=reviewer_id)
        if user_info.get("ok"):
            return user_info.get("user", {}).get("profile", {}).get("email") or reviewer_id
    except Exception as e:
        logger.warning(f"Could not get reviewer email from Slack: {e}")
    return reviewer_id


def handle_new_scheme_approval(
    slack_client: WebClient,
    event: dict,
    entry_doc_id: str,
) -> dict:
    """
    Handle approval of new scheme from Slack modal submission.

    Args:
        slack_client: Slack WebClient instance
        event: Slack view_submission event
        entry_doc_id: Document ID from schemeEntries collection

    Returns:
        Response dict for Slack (e.g., {"response_action": "clear"})
    """
    view = event.get("view", {})
    metadata_raw = view.get("private_metadata", "{}")

    try:
        metadata = json.loads(metadata_raw)
    except json.JSONDecodeError:
        metadata = {"doc_id": entry_doc_id}

    channel_id = metadata.get("channel")
    message_ts = metadata.get("message_ts")
    reviewer_id = event.get("user", {}).get("id", "")
    reviewed_at = datetime.now(timezone.utc).isoformat()

    # Extract form values from modal state
    state = view.get("state", {}).get("values", {})
    if "centres_block" not in state:  # opened before this box replaced the address, phone and email boxes
        return {"response_action": "errors", "errors": {"scheme_name_block": "This form is out of date. Close it and open it again."}}
    approved_data = extract_form_data(state)
    try:
        centres = parse_lines(approved_data.pop("centres"))
    except ValueError as e:
        return {"response_action": "errors", "errors": {"centres_block": str(e)}}
    cited = ("llm_description", "eligibility", "how_to_apply")  # in the order of the scheme page
    approved_data.update(zip(cited, renumber_citations(*(approved_data[field] for field in cited))))

    # Get original pipeline results to include fields not shown in Slack form
    original_data = get_processed_data_from_entry(entry_doc_id)
    original_llm_fields = original_data.get("llm_fields", {})
    known = original_data.get("centres") or []
    centres = add_areas([*centres, *to_lines(known)[1]], known)  # and those that didn't fit in the form
    approved_data.update(to_fields(centres))

    # Merge: form data takes precedence, but include LLM-only fields
    llm_only_fields = ["summary", "search_booster", "service_area"]
    for field in llm_only_fields:
        if field not in approved_data or not approved_data.get(field):
            approved_data[field] = original_llm_fields.get(field)

    logger.info(f"Processing approval for entry {entry_doc_id}")

    try:
        db = get_firestore_client()

        entry_snap = db.collection("schemeEntries").document(entry_doc_id).get()
        entry_data = (entry_snap.to_dict() if entry_snap.exists else None) or {}
        is_update = (entry_data.get("typeOfRequest") or "").lower() == "update" and bool(entry_data.get("targetSchemeId"))
        resulting_scheme_id = approve_entry(
            db, entry_doc_id, entry_data, approved_data, reviewer_email(slack_client, reviewer_id)
        )

        # Update original Slack message
        if channel_id and message_ts:
            try:
                if is_update:
                    approved_message = build_scheme_update_approved_message(
                        doc_id=entry_doc_id,
                        scheme_name=approved_data.get("scheme_name", "Unknown"),
                        target_scheme_id=resulting_scheme_id,
                        new_url=approved_data.get("scheme_url", ""),
                        reviewer_id=reviewer_id,
                        reviewed_at=reviewed_at,
                    )
                else:
                    approved_message = build_new_scheme_approved_message(
                        doc_id=entry_doc_id,
                        scheme_name=approved_data.get("scheme_name", "Unknown"),
                        scheme_url=approved_data.get("scheme_url", ""),
                        reviewer_id=reviewer_id,
                        reviewed_at=reviewed_at,
                        new_scheme_id=resulting_scheme_id,
                    )
                slack_client.chat_update(channel=channel_id, ts=message_ts, **approved_message)
            except SlackApiError as e:
                logger.error(f"Failed to update Slack message: {e}")

        no_area = "; ".join(each.address for each in centres if each.address and not each.area)

        # Post thank you message
        if channel_id:
            try:
                if is_update:
                    thank_text = (
                        f"Thank you <@{reviewer_id}>! Scheme *{approved_data.get('scheme_name', 'Unknown')}* "
                        f"(ID: `{resulting_scheme_id}`) updated in place."
                    )
                else:
                    thank_text = (
                        f"Thank you <@{reviewer_id}>! New scheme *{approved_data.get('scheme_name', 'Unknown')}* "
                        f"has been added to the database (ID: `{resulting_scheme_id}`)."
                    )
                if no_area:
                    thank_text += (
                        f"\n:warning: No planning area was found for: {no_area}. It is saved, but the location filter won't show "
                        "it. Check the postal code, then send an update."
                    )
                slack_client.chat_postMessage(channel=channel_id, text=thank_text)
            except SlackApiError:
                pass

        return {"response_action": "clear"}

    except Exception as e:
        logger.error(f"Error approving scheme {entry_doc_id}: {e}")

        # Return error to Slack modal
        return {"response_action": "errors", "errors": {"scheme_name_block": f"Error saving scheme: {str(e)}"}}


def handle_scheme_retirement_approval(
    slack_client: WebClient,
    entry_doc_id: str,
    channel_id: Optional[str],
    message_ts: Optional[str],
    reviewer_id: str,
) -> None:
    """Approve a terminal retirement and remove its search embedding atomically."""
    logger.info(f"Processing retirement approval for entry {entry_doc_id}")

    retired = retire_entry(get_firestore_client(), entry_doc_id, reviewer_email(slack_client, reviewer_id))
    if retired is None:
        return

    scheme_name = retired.get("scheme", "Unknown")
    target_scheme_id, merged_into = retired["scheme_id"], retired["merged_into"]
    reviewed_at = datetime.now(timezone.utc).isoformat()
    if channel_id and message_ts:
        message = build_scheme_retirement_approved_message(
            entry_doc_id,
            scheme_name,
            target_scheme_id,
            merged_into,
            reviewer_id,
            reviewed_at,
        )
        slack_client.chat_update(channel=channel_id, ts=message_ts, **message)

    if channel_id:
        slack_client.chat_postMessage(
            channel=channel_id,
            text=(f"Thank you <@{reviewer_id}>! Scheme *{scheme_name}* (ID: `{target_scheme_id}`) has been retired."),
        )


def handle_new_scheme_rejection(
    slack_client: WebClient,
    entry_doc_id: str,
    channel_id: Optional[str],
    message_ts: Optional[str],
    reviewer_id: str,
    reason: Optional[str] = None,
) -> None:
    """
    Handle rejection of new scheme submission.

    Args:
        slack_client: Slack WebClient instance
        entry_doc_id: Document ID from schemeEntries collection
        channel_id: Slack channel ID
        message_ts: Original message timestamp
        reviewer_id: Slack user ID of reviewer
        reason: Optional rejection reason
    """
    logger.info(f"Processing rejection for entry {entry_doc_id}")

    try:
        db = get_firestore_client()

        # Get scheme name from entry
        entry_ref = db.collection("schemeEntries").document(entry_doc_id)
        entry_doc = entry_ref.get()

        scheme_name = "Unknown"
        entry_data: Dict[str, Any] = {}
        if entry_doc.exists:
            entry_data = entry_doc.to_dict() or {}
            scheme_name = entry_data.get("Scheme", entry_data.get("scheme_name", "Unknown"))

            reject_entry(db, entry_doc_id, reviewer_id, reason)

        type_of_request = (entry_data.get("typeOfRequest") or "").lower()
        target_scheme_id = entry_data.get("targetSchemeId")
        is_update = type_of_request == "update" and bool(target_scheme_id)
        is_retire = type_of_request == "retire" and bool(target_scheme_id)

        # Update original Slack message
        if channel_id and message_ts:
            try:
                if is_retire:
                    rejected_message = build_scheme_retirement_rejected_message(
                        doc_id=entry_doc_id,
                        scheme_name=scheme_name,
                        target_scheme_id=target_scheme_id,
                        reviewer_id=reviewer_id,
                        reason=reason,
                    )
                elif is_update:
                    rejected_message = build_scheme_update_rejected_message(
                        doc_id=entry_doc_id,
                        scheme_name=scheme_name,
                        target_scheme_id=target_scheme_id,
                        reviewer_id=reviewer_id,
                        reason=reason,
                    )
                else:
                    rejected_message = build_new_scheme_rejected_message(
                        doc_id=entry_doc_id,
                        scheme_name=scheme_name,
                        reviewer_id=reviewer_id,
                        reason=reason,
                    )
                slack_client.chat_update(channel=channel_id, ts=message_ts, **rejected_message)
            except SlackApiError as e:
                logger.error(f"Failed to update Slack message: {e}")

    except Exception as e:
        logger.error(f"Error rejecting scheme {entry_doc_id}: {e}")


def renumber_citations(*fields: Optional[str]) -> list:
    """Count source links such as [2](https://... "Fact sheet (2022)") from 1 again, in reading order across the fields.
    One address keeps one number. A reviewer may have removed or moved a line that had one."""
    numbers: Dict[str, int] = {}

    def renumber(link: re.Match) -> str:
        return f"[{numbers.setdefault(link[1], len(numbers) + 1)}]({link[1]}"

    return [re.sub(r"\[\d+\]\((https?://[^\s)]+)", renumber, field) if field else field for field in fields]


def extract_form_data(state: dict) -> Dict[str, Any]:
    """
    Extract form data from Slack modal state.

    Args:
        state: Modal state values dict

    Returns:
        Dict with extracted form values
    """

    def get_value(block_id: str, action_id: str) -> Optional[str]:
        """Get text input value from state."""
        block = state.get(block_id, {})
        action = block.get(action_id, {})
        return action.get("value", "")

    def get_multi_select_as_list(block_id: str, action_id: str) -> list:
        """Get multi-select values as a list of strings."""
        block = state.get(block_id, {})
        action = block.get(action_id, {})
        selected = action.get("selected_options", [])
        return [opt.get("value", "") for opt in selected if opt.get("value")]

    return {
        "scheme_name": get_value("scheme_name_block", "scheme_name"),
        "scheme_url": get_value("scheme_url_block", "scheme_url"),
        "agency": get_value("agency_block", "agency"),
        "image_url": get_value("image_url_block", "image_url"),
        "centres": get_value("centres_block", "centres"),
        "who_is_it_for": get_multi_select_as_list("who_is_it_for_block", "who_is_it_for"),
        "what_it_gives": get_multi_select_as_list("what_it_gives_block", "what_it_gives"),
        "scheme_type": get_multi_select_as_list("scheme_type_block", "scheme_type"),
        "llm_description": get_value("llm_description_block", "llm_description"),
        "eligibility": get_value("eligibility_block", "eligibility"),
        "how_to_apply": get_value("how_to_apply_block", "how_to_apply"),
    }


def get_processed_data_from_entry(entry_doc_id: str) -> Dict[str, Any]:
    """
    Get processed data from schemeEntries document.

    Args:
        entry_doc_id: Document ID from schemeEntries collection

    Returns:
        Processed data dict for modal pre-filling
    """
    try:
        db = get_firestore_client()
        entry_ref = db.collection("schemeEntries").document(entry_doc_id)
        entry_doc = entry_ref.get()

        if not entry_doc.exists:
            logger.warning(f"Entry not found: {entry_doc_id}")
            return {}

        data = entry_doc.to_dict()
        fields = data.get("llm_fields") or {}
        centres = read_centres(fields, data.get("planning_area"))
        if (data.get("typeOfRequest") or "").lower() == "update" and data.get("targetSchemeId") and not is_complete(fields):
            live = db.collection("schemes").document(data["targetSchemeId"]).get().to_dict() or {}
            centres = with_live(centres, read_centres(live, live.get("planning_area")))

        return {
            "doc_id": entry_doc_id,
            "scheme_name": data.get("Scheme", data.get("scheme_name", "")),
            "scheme_url": data.get("Link", data.get("link", "")),
            "scraped_text": data.get("scraped_text", ""),
            "llm_fields": data.get("llm_fields", {}),
            "planning_area": data.get("planning_area"),
            "centres": centres,
            "logo_url": data.get("logo_url"),
            "original_data": data,
            "processing_status": data.get("pipeline_status", "unknown"),
            "error": data.get("pipeline_error"),
        }

    except Exception as e:
        logger.error(f"Error getting processed data for {entry_doc_id}: {e}")
        return {}
