"""
url for local testing:
http://127.0.0.1:5001/schemessg-v3-dev/asia-southeast1/schemes
"""

import json

from fb_manager.firebaseManager import FirebaseManager
from firebase_functions import https_fn, options
from loguru import logger
from search import similar_scheme_ids
from utils.catalog_pagination import DETAIL_FIELDS
from utils.cors_config import get_cors_headers, handle_cors_preflight
from utils.json_utils import safe_json_dumps
from utils.runtime_secrets import RUNTIME_SECRETS
from utils.scheme_lifecycle import INACTIVE_STATUS


def create_firebase_manager() -> FirebaseManager:
    """Factory function to create a FirebaseManager instance."""

    return FirebaseManager()


@https_fn.on_request(
    region="asia-southeast1",
    memory=options.MemoryOption.GB_1,  # Increases memory to 1GB
    secrets=RUNTIME_SECRETS,
)
def schemes(req: https_fn.Request) -> https_fn.Response:
    """
    Handler for single schemes page endpoint

    - GET /{id}: the scheme's public record
    - GET /{id}/similar: ids of similar schemes, best match first. Few or none when few are similar

    Args:
        req (https_fn.Request): request sent from client

    Returns:
        https_fn.Response: response sent to client
    """
    # Handle CORS preflight request
    if req.method == "OPTIONS":
        return handle_cors_preflight(req)

    # Get standard CORS headers for all other requests
    headers = get_cors_headers(req)

    if not req.method == "GET":
        return https_fn.Response(
            response=json.dumps({"error": "Invalid request method; only GET is supported"}),
            status=405,
            mimetype="application/json",
            headers=headers,
        )

    splitted_path = req.path.split("/")
    wants_similar = len(splitted_path) == 3 and splitted_path[2] == "similar"
    schemes_id = splitted_path[1] if len(splitted_path) == 2 or wants_similar else None

    # Check if this is a warmup request from the query parameters
    is_warmup = req.args.get("is_warmup", "false").lower() == "true"

    if not schemes_id:
        return https_fn.Response(
            response=safe_json_dumps({"error": "Invalid path parameters, please provide schemes id"}),
            status=400,
            mimetype="application/json",
            headers=headers,
        )

    # For warmup requests, return success immediately without querying Firestore
    if is_warmup:
        return https_fn.Response(
            response=safe_json_dumps({"message": "Warmup request successful"}),
            status=200,
            mimetype="application/json",
            headers=headers,
        )

    # Scheme details are intentionally public. Every visitor receives the same
    # record, and server-rendered detail pages need access without a user token.
    firebase_manager = create_firebase_manager()

    # Public for the same reason: ids of public schemes, the same for every caller.
    if wants_similar:
        try:
            ids = similar_scheme_ids(firebase_manager, schemes_id)
        except Exception:
            logger.exception("Unable to find similar schemes")
            return https_fn.Response(
                response=safe_json_dumps({"error": "Internal server error, unable to find similar schemes"}),
                status=500,
                mimetype="application/json",
                headers=headers,
            )
        return https_fn.Response(
            response=safe_json_dumps({"data": ids}),
            status=200,
            mimetype="application/json",
            headers=headers,
        )

    try:
        ref = firebase_manager.firestore_client.collection("schemes").document(schemes_id)
        doc = ref.get()
    except Exception as e:
        logger.exception("Unable to fetch scheme from firestore", e)
        return https_fn.Response(
            response=safe_json_dumps({"error": "Internal server error, unable to fetch scheme from firestore"}),
            status=500,
            mimetype="application/json",
            headers=headers,
        )

    data = doc.to_dict() if doc.exists else None
    # Inactive schemes (dead link) are unlisted. Retired ones still answer, with
    # status and merged_into, so the site can redirect or show its notice.
    if data is None or data.get("status") == INACTIVE_STATUS:
        return https_fn.Response(
            response=safe_json_dumps({"error": "Scheme with provided id does not exist"}),
            status=404,
            mimetype="application/json",
            headers=headers,
        )

    results = {"data": {field: data[field] for field in DETAIL_FIELDS if field in data}}
    return https_fn.Response(
        response=safe_json_dumps(results),
        status=200,
        mimetype="application/json",
        headers=headers,
    )
