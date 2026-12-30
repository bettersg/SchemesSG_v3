"""
Slack Block Kit builders for new scheme review workflow.

Builds messages for new scheme submission notifications.
"""

import re
from typing import Any, Dict

from app.clients.centres import read_centres


def truncate_text(text: str, max_length: int = 500) -> str:
    """Truncate text to max_length with ellipsis."""
    if not text:
        return ""
    text = str(text)
    if len(text) <= max_length:
        return text
    return text[:max_length] + "..."


CONCERNS = {
    "duplicate": "Looks like a duplicate",
    "ended": "This scheme seems to have ended",
    "not_a_scheme": "Doesn't look like a scheme",
}


def research_text(research: Dict[str, Any]) -> str:
    """What the research agent wants the reviewer to know: a concern, a changed name or link, and its notes."""
    lines = []
    concern = CONCERNS.get(research.get("concern") or "")
    if concern:
        other = research.get("duplicate_of")
        lines.append(f":warning: *{concern}*" + (f" of *{research.get('duplicate_name')}* (`{other}`)" if other else ""))
    if research.get("concern") == "not_for_individuals":
        lines.append(":information_source: *For organisations, not individuals.* Keep it if the text says who applies.")
    if research.get("notes"):
        lines.append(truncate_text(research["notes"], 900))
    checks = [
        f"<{url}|{label}>"
        for label, url in (
            ("who can apply", (research.get("field_sources") or {}).get("eligibility")),
            ("how to apply", (research.get("field_sources") or {}).get("how_to_apply")),
        )
        if url
    ]
    if checks:
        lines.append(f"*Check against the source:* {' · '.join(checks)}")
    if research.get("submitted_name") != research.get("name"):
        lines.append(f"Submitted as: {truncate_text(research.get('submitted_name'), 150)}")
    if research.get("submitted_link") != research.get("link"):
        lines.append(f"Submitted link: {truncate_text(research.get('submitted_link'), 300)}")
    return "\n".join(lines)


def build_scheme_review_message(
    doc_id: str,
    processed_data: Dict[str, Any],
    flavor: str = "new",
) -> dict:
    """
    Build Slack message showing processed scheme data for human review.

    The body (scraped preview, LLM fields, description) is identical for
    both flavors; only the header, context line, top section (update adds
    target ID + old URL), button labels, and summary text differ.

    Args:
        doc_id: Document ID from schemeEntries collection
        processed_data: Result from processing pipeline
        flavor: "new" for new-submission review, "update" for update-in-place

    Returns:
        Slack message payload with blocks
    """
    is_update = flavor == "update"

    scheme_name = processed_data.get("scheme_name", "(No Name)")
    scheme_url = processed_data.get("scheme_url", "")
    scraped_text = processed_data.get("scraped_text", "")
    llm_fields = processed_data.get("llm_fields", {}) or {}
    planning_area = processed_data.get("planning_area", "Not Available")
    processing_status = processed_data.get("processing_status", "unknown")
    error = processed_data.get("error")

    if processing_status == "completed":
        status_emoji = ":white_check_mark:"
        status_text = "Pipeline completed successfully"
    elif processing_status == "scraping_failed":
        status_emoji = ":warning:"
        status_text = f"Scraping failed: {error}"
    elif processing_status == "needs_review":
        status_emoji = ":eyes:"
        status_text = f"Needs manual review: {error}"
    else:
        status_emoji = ":x:"
        status_text = f"Processing failed: {error}"

    if is_update:
        target_scheme_id = processed_data.get("target_scheme_id") or "?"
        original_data = processed_data.get("original_data", {}) or {}
        old_url = original_data.get("oldLink") or original_data.get("oldUrl") or ""
        header_text = "Scheme Update — Replace Dead Link"
        top_section_text = (
            f"*{scheme_name}*  (`{target_scheme_id}`)\n"
            f"*Old URL (dead):* {old_url or '_unknown_'}\n"
            f"*Proposed URL:* <{scheme_url}|{scheme_url}>"
        )
        submitter_text = "Submitted by: automated recovery bot"
        summary_text = f"Scheme update proposal: {scheme_name} ({target_scheme_id})"
    else:
        header_text = "New Scheme Submission"
        top_section_text = f"*{scheme_name}*\n<{scheme_url}|View Original Link>"
        submitter_text = "Submitted by: Anonymous user"
        summary_text = f"New scheme submission: {scheme_name}"

    blocks = [
        {"type": "header", "text": {"type": "plain_text", "text": header_text, "emoji": True}},
        {"type": "section", "text": {"type": "mrkdwn", "text": top_section_text}},
        {
            "type": "context",
            "elements": [
                {"type": "mrkdwn", "text": submitter_text},
                {"type": "mrkdwn", "text": f"{status_emoji} {status_text}"},
            ],
        },
        {"type": "divider"},
    ]

    if paused := (processed_data.get("research") or {}).get("paused"):
        safe = {key: re.sub(r"[<>|]", " ", paused[key]).replace("&", "&amp;") for key in ("notice", "url")}
        state = "is paused" if paused.get("confirmed") else "may be paused. This was not double-checked"
        warning = (
            f":warning: *This scheme {state}.* <{safe['url']}|The provider says>: “{truncate_text(safe['notice'], 300)}”\n"
            "The text starts with this. Keep the listing: a pause is not an ending."
        )
        blocks.insert(1, {"type": "section", "text": {"type": "mrkdwn", "text": warning}})
        summary_text = f"PAUSED: {summary_text}"

    research = {**(processed_data.get("research") or {}), "name": scheme_name, "link": scheme_url}
    notes = research_text(research) if processed_data.get("research") else ""
    if notes:
        blocks.append({"type": "section", "text": {"type": "mrkdwn", "text": f"*Research notes:*\n{notes}"}})

    if sources := (processed_data.get("research") or {}).get("citations"):
        shown = "*Sources not on the scheme page:*"
        for source in sources:
            name = re.sub(r"[<>|]", " ", source["name"]).replace("&", "&amp;")
            url = source["url"].replace("&", "&amp;")
            item = f"\n<{url}|[{source['number']}] {name}>"
            if len(shown) + len(item) <= 2900:  # Slack refuses a longer block
                shown += item
        blocks.append({"type": "section", "text": {"type": "mrkdwn", "text": shown}})

    if scraped_text and not notes and not scraped_text.startswith(("HTTP Error:", "Scraping Error:")):
        blocks.append(
            {
                "type": "section",
                "text": {
                    "type": "mrkdwn",
                    "text": f"*Scraped Text Preview:*\n```{truncate_text(scraped_text, 400)}```",
                },
            }
        )

    def format_list_field(value) -> str:
        if isinstance(value, list):
            return ", ".join(value) if value else ""
        return str(value) if value else ""

    if llm_fields:
        fields = []

        if llm_fields.get("who_is_it_for"):
            fields.append(
                {
                    "type": "mrkdwn",
                    "text": f"*Who is it for:*\n{truncate_text(format_list_field(llm_fields['who_is_it_for']), 100)}",
                }
            )

        if llm_fields.get("what_it_gives"):
            fields.append(
                {
                    "type": "mrkdwn",
                    "text": f"*What it gives:*\n{truncate_text(format_list_field(llm_fields['what_it_gives']), 100)}",
                }
            )

        if llm_fields.get("scheme_type"):
            fields.append(
                {
                    "type": "mrkdwn",
                    "text": f"*Scheme type:*\n{truncate_text(format_list_field(llm_fields['scheme_type']), 100)}",
                }
            )

        if isinstance(planning_area, str) and planning_area:  # several are in the list of centres
            fields.append({"type": "mrkdwn", "text": f"*Planning Area:*\n{planning_area}"})

        if fields:
            blocks.append(
                {
                    "type": "section",
                    "fields": fields[:4],
                }
            )

        centres = read_centres(llm_fields, planning_area)
        if len(centres) > 1:
            text, hidden = f"*{len(centres)} centres:*", 0
            for centre in centres:
                line = "\n• " + re.sub(r"[<>]", " ", " | ".join(filter(None, centre))).replace("&", "&amp;")
                if len(text) + len(line) > 2800:  # Slack refuses a longer block
                    hidden += 1
                else:
                    text += line
            text += f"\n…and {hidden} more, in the form" if hidden else ""
            blocks.append({"type": "section", "text": {"type": "mrkdwn", "text": text}})

        if llm_fields.get("llm_description"):
            blocks.append(
                {
                    "type": "section",
                    "text": {
                        "type": "mrkdwn",
                        "text": f"*Description:*\n{truncate_text(llm_fields['llm_description'], 300)}",
                    },
                }
            )

    blocks.append({"type": "divider"})

    # Flavor-specific button labels. action_ids identical across flavors;
    # approval handler branches on entry's typeOfRequest, not button id.
    approve_label = "Approve Update" if is_update else "Review & Approve"
    reject_label = "Reject Update" if is_update else "Reject"

    blocks.append(
        {
            "type": "actions",
            "elements": [
                {
                    "type": "button",
                    "text": {"type": "plain_text", "text": approve_label, "emoji": True},
                    "style": "primary",
                    "action_id": "review_new_scheme",
                    "value": doc_id,
                },
                {
                    "type": "button",
                    "text": {"type": "plain_text", "text": reject_label, "emoji": True},
                    "style": "danger",
                    "action_id": "reject_new_scheme",
                    "value": doc_id,
                },
            ],
        }
    )

    return {
        "text": summary_text,
        "blocks": blocks,
        "unfurl_links": False,
        "unfurl_media": False,
    }


def build_new_scheme_review_message(doc_id: str, processed_data: Dict[str, Any]) -> dict:
    """Backward-compatible wrapper — flavor='new'."""
    return build_scheme_review_message(doc_id, processed_data, flavor="new")


def build_scheme_update_review_message(doc_id: str, processed_data: Dict[str, Any]) -> dict:
    """Backward-compatible wrapper — flavor='update'."""
    return build_scheme_review_message(doc_id, processed_data, flavor="update")
