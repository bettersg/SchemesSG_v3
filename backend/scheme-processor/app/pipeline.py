"""
Scheme Processing Pipeline.

Orchestrates scraping, research (or LLM extraction as the fallback), and Slack posting.
"""

import asyncio
import time
from datetime import datetime, timezone
from typing import Any, Dict, Optional

from app.clients.centres import read_centres, to_fields, with_live
from app.clients.firestore import get_firestore_client, save_draft, update_scheme_entry
from app.clients.onemap import PlanningAreaService
from app.clients.slack_poster import post_to_slack_for_review
from app.services.extraction import extract_contacts
from app.services.llm_extractor import extract_with_llm, tag_taxonomy
from app.services.research_agent import PageAttack, research_scheme
from app.services.scraper import scrape_url
from loguru import logger


# Cloud Run ends the request at 300 s. Research gets what is left after the scrape, minus time for tagging
# and Slack, or for the fallback extraction. Below the minimum it is not worth starting.
REQUEST_SECONDS = 300
RESERVED_SECONDS = 90
RESEARCH_SECONDS = (45, 200)


async def process_scheme(
    doc_id: str,
    scheme_name: str,
    scheme_url: str,
    original_data: Dict[str, Any],
    type_of_request: str = "new",
    target_scheme_id: Optional[str] = None,
) -> Dict[str, Any]:
    """
    Run full processing pipeline for a scheme submission.

    Steps:
    1. Scrape URL
    2. Research the scheme with the agent, which also covers steps 3 and 4
       (fallback: extract fields from the scraped page with one LLM call)
    3. Extract contacts with regex
    4. Get planning area from address
    5. Update Firestore
    6. Post to Slack

    Returns:
        Dict with success, doc_id, status, slack_ts, error
    """
    logger.info(f"Starting pipeline for: {doc_id}")
    started = time.monotonic()

    result = {"success": False, "doc_id": doc_id, "status": "processing", "slack_ts": None, "error": None}

    # Get Firestore client
    db = get_firestore_client()

    # Update status to processing
    update_scheme_entry(
        db, doc_id, {"pipeline_status": "processing", "pipeline_started_at": datetime.now(timezone.utc).isoformat()}
    )

    try:
        # Step 1: Scrape URL
        logger.info(f"Step 1: Scraping {scheme_url}")
        scrape_result = await scrape_url(scheme_url)

        scraped_text = scrape_result.get("content", "")
        logo_url = scrape_result.get("logo_url")

        if scrape_result.get("error"):
            logger.warning(f"Scrape warning for {doc_id}: {scrape_result['error']}")

        # Step 2: Research the scheme
        llm_fields = {}
        llm_failed = False
        planning_area = "No Location"
        entry_changes: Dict[str, Any] = {}
        least, most = RESEARCH_SECONDS
        budget = min(most, REQUEST_SECONDS - RESERVED_SECONDS - (time.monotonic() - started))
        research = None
        attacked = False
        if budget >= least:
            logger.info(f"Step 2: Researching {scheme_url} ({budget:.0f}s budget)")
            try:
                research = await research_scheme(
                    db,
                    scheme_name,
                    scheme_url,
                    scrape_result,
                    target_scheme_id=target_scheme_id,
                    request_note=str(original_data.get("Changes") or ""),
                    budget_seconds=budget,
                )
            except PageAttack:
                attacked = True
        if research:
            llm_fields = research["llm_fields"]
            planning_area = research["planning_area"] or "No Location"
            logo_url = research["logo_url"] or logo_url
            new_url = research["scheme_url"] or scheme_url
            if new_url != scheme_url or not scraped_text:
                scraped_text = research["link_text"] or scraped_text
            tags = await asyncio.to_thread(tag_taxonomy, llm_fields, research["scheme_name"], scraped_text)
            llm_fields.update(tags)
            entry_changes = {
                "Scheme": research["scheme_name"] or scheme_name,
                "Link": new_url,
                "research": {**research["research"], "submitted_name": scheme_name, "submitted_link": scheme_url},
            }
            scheme_name, scheme_url = entry_changes["Scheme"], new_url

        # Fallback: one LLM call over the scraped page
        elif scraped_text and len(scraped_text) > 500 and not attacked:
            logger.info(f"Step 2: Extracting fields with LLM ({len(scraped_text)} chars)")
            llm_fields = await extract_with_llm(scraped_text, scheme_name=scheme_name)
            llm_failed = not llm_fields

        # Step 3: Extract contacts with regex (more reliable than that call)
        if scraped_text and not research and not attacked:
            logger.info("Step 3: Extracting contacts with regex")
            contacts = extract_contacts(scraped_text)
            if contacts.emails:
                llm_fields["email"] = ", ".join(contacts.emails)
            if contacts.phones:
                llm_fields["phone"] = ", ".join(contacts.phones)

        # Step 4: Get planning area from address
        address = llm_fields.get("address")
        if address and not research:
            logger.info("Step 4: Getting planning area for address")
            try:
                planning_service = PlanningAreaService()
                planning_area = planning_service.get_planning_area(address) or "No Location"
            except Exception as e:
                logger.warning(f"Planning area extraction failed: {e}")

        # An update keeps the live centres. The research agent does this itself, and says which it left out.
        if db and target_scheme_id and not research:
            live = db.collection("schemes").document(target_scheme_id).get().to_dict() or {}
            centres = with_live(read_centres(llm_fields, planning_area), read_centres(live, live.get("planning_area")))
            if len(centres) > 1:
                contact = to_fields(centres)
                planning_area = contact.pop("planning_area")
                llm_fields.update(contact)

        # Prepare processed data
        processing_status = "completed"
        error_msg = None

        if attacked:
            error_msg = (
                "MANUAL_REVIEW_NEEDED: a page has text that tries to control AI tools. "
                "Nothing was filled in; check the site and its contacts yourself"
            )
            processing_status = "needs_review"
        elif scrape_result.get("error") and not research:
            error_msg = scrape_result["error"]
            if "MANUAL_REVIEW" in error_msg:
                processing_status = "needs_review"
            elif "Error" in error_msg:
                processing_status = "scraping_failed"
        elif research and research["research"]["to_check"]:
            error_msg = f"MANUAL_REVIEW_NEEDED: {'; '.join(research['research']['to_check'])}"
            processing_status = "needs_review"
        elif llm_failed:
            # Regex contacts alone must not pass for a completed extraction
            error_msg = "MANUAL_REVIEW_NEEDED: LLM extraction returned no fields, only regex contacts"
            processing_status = "needs_review"
        elif not research:
            error_msg = (
                "MANUAL_REVIEW_NEEDED: research didn't finish. These fields come from one quick read of the page; "
                "check eligibility, how to apply and contacts against it"
            )
            processing_status = "needs_review"

        processed_data = {
            "doc_id": doc_id,
            "scheme_name": scheme_name,
            "scheme_url": scheme_url,
            "scraped_text": scraped_text,
            "llm_fields": llm_fields,
            "planning_area": planning_area,
            "logo_url": logo_url,
            "research": entry_changes.get("research"),
            "original_data": original_data,
            "processing_status": processing_status,
            "error": error_msg,
            "type_of_request": type_of_request,
            "target_scheme_id": target_scheme_id,
        }

        # Step 5: Update Firestore
        logger.info(f"Step 5: Updating Firestore for {doc_id}")
        save_draft(
            db,
            doc_id,
            {
                "pipeline_status": processing_status,
                "pipeline_completed_at": datetime.now(timezone.utc).isoformat(),
                "scraped_text": scraped_text,
                "llm_fields": llm_fields,
                "planning_area": planning_area,
                "logo_url": logo_url,
                "pipeline_error": error_msg,
                **entry_changes,
            },
        )

        # Step 6: Post to Slack
        logger.info(f"Step 6: Posting to Slack for {doc_id}")
        slack_result = post_to_slack_for_review(doc_id, processed_data, db)

        result["success"] = True
        result["status"] = processing_status
        result["slack_ts"] = slack_result.get("ts") if slack_result else None

        logger.info(f"Pipeline completed for {doc_id}")
        return result

    except Exception as e:
        logger.error(f"Pipeline error for {doc_id}: {e}")
        import traceback

        traceback.print_exc()

        # Update Firestore with error status
        try:
            update_scheme_entry(
                db,
                doc_id,
                {
                    "pipeline_status": "failed",
                    "pipeline_error": str(e),
                    "pipeline_failed_at": datetime.now(timezone.utc).isoformat(),
                },
            )
        except Exception as update_error:
            logger.error(f"Failed to update error status: {update_error}")

        result["status"] = "failed"
        result["error"] = str(e)
        return result
