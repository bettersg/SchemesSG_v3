"""
This is the main file for the Firebase Functions.

The following endpoints are available:

1. Search and Retrieval:
   - schemes: Get details of a specific scheme
   - retrieve_search_queries: Get search history for a session

2. User Interaction:
   - agent_chat_message: Chat interface for scheme recommendations
   - feedback: Submit user feedback
   - update_scheme: Submit new schemes or request edits

3. Partner API (API-key gated, server-to-server):
   - partner_api: versioned partner surface, routed on the request path
     - GET  /partner_api/v1/schemes              list + filter
     - GET  /partner_api/v1/schemes/{scheme_id}  scheme detail
     - POST /partner_api/v1/schemes/search       semantic search
     Requires an X-API-Key header matching an active `partner_keys` document.
     Deliberately NOT warmed and has no is_warmup bypass — see partner/api.py.

4. Slack Integration:
   - slack_trigger_message: Trigger a Slack review message for a specific document
   - slack_scan_and_notify: Scan source documents and post review messages for new items
   - slack_interactive: Handle Slack interactive component events (buttons, modals)

5. New Scheme Processing (Firestore Triggers):
   - on_new_scheme_entry: Triggered on schemeEntries document creation, runs pipeline steps 1-4
     (scraping, LLM extraction, planning area), then posts to Slack for human review

6. Batch Jobs:
   - scheduled_link_check_and_reindex: Weekly scheduled job to check all scheme links,
     mark dead links inactive, post summary to Slack, and reindex embeddings
   - scheduled_firebase_collection_sync: Dev only. Twice-monthly job that makes dev's
     schemes collection a copy of prod's, keeping dev's content check state
   - scheduled_notion_content_review: hourly job that applies Approved/Rejected Notion review rows
     to Firestore, then trashes the rows
   - scheduled_review_leaderboard_sync: Prod only. Daily job that counts scheme reviews per
     volunteer and refreshes the Better.sg Notion Review Leaderboard
   - scheduled_agent_quality_sync: hourly job that copies Langfuse's grounded verdicts on agent
     answers into Cloud Logging, where the quality SLO counts them

7. System:
   - health: Health check endpoint
   - keep_endpoints_warm: Scheduled task to reduce cold starts

All endpoints (except health and partner_api) support warmup requests:
- GET endpoints: Add ?is_warmup=true as URL parameter
- POST endpoints: Include {"is_warmup": true} in request body

When is_warmup=true, endpoints return 200 immediately without database operations.

Local Development:
1. Run emulator: `docker compose -f docker-compose-firebase.yml up --build`
2. Test warmup: `curl http://127.0.0.1:5001/schemessg-v3-dev/asia-southeast1/keep_endpoints_warm-0`

Note: Do not deploy functions using firebase deploy. Deployment is handled by Github Actions.
"""

import json
import os
import sys

from agent.handler import agent_chat_message  # noqa: F401
from batch_jobs.agent_quality_sync import scheduled_agent_quality_sync  # noqa: F401
from batch_jobs.notion_content_review import scheduled_notion_content_review  # noqa: F401
from batch_jobs.review_leaderboard import scheduled_review_leaderboard_sync  # noqa: F401
from batch_jobs.run_link_check_and_reindex import scheduled_link_check_and_reindex  # noqa: F401
from feedback.feedback import feedback  # noqa: F401
from firebase_functions import https_fn, options
from loguru import logger
from new_scheme.trigger_new_scheme_pipeline import on_new_scheme_entry  # noqa: F401
from partner.api import partner_api  # noqa: F401
from schemes.catalog import catalog  # noqa: F401
from schemes.schemes import schemes  # noqa: F401
from schemes.search_queries import retrieve_search_queries  # noqa: F401
from slack_integration.slack import (  # noqa: F401
    slack_interactive,
    slack_scan_and_notify,
    slack_trigger_message,
)
from update_scheme.update_scheme import update_scheme  # noqa: F401
from utils.endpoints import keep_endpoints_warm  # noqa: F401
from utils.runtime_secrets import RUNTIME_SECRETS
from whats_new.whats_new import scheduled_whats_new_sync, whats_new  # noqa: F401


# Dev-only: syncs prod's schemes into dev. Not imported, so never deployed, in prod.
if os.getenv("GCLOUD_PROJECT") == "schemessg-v3-dev":
    from batch_jobs.firebase_collection_sync import scheduled_firebase_collection_sync  # noqa: F401


# Initialise logger
logger.remove()
logger.add(
    sys.stdout,
    level="INFO",
    format="<green>{time:HH:mm:ss}</green> | <level>{level: <8}</level> | <level>{message}</level>",
    colorize=True,
)
logger.info("Logger initialised")


@https_fn.on_request(
    region="asia-southeast1",
    memory=options.MemoryOption.GB_1,  # Increases memory to 1GB
    secrets=RUNTIME_SECRETS,
)
def health(req: https_fn.Request) -> https_fn.Response:
    """
    Handler for health check endpoint

    Args:
        req (https_fn.Request): request sent from client

    Returns:
        https_fn.Response: response sent to client
    """

    return https_fn.Response(response=json.dumps({"status": "ok"}), status=200, mimetype="application/json")
