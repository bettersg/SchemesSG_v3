"""Helpers for cursor-based pagination in catalog Firestore queries."""

import base64
import hashlib
import hmac
import json
import os
from dataclasses import dataclass
from typing import Any, Optional, Sequence

from google.cloud.firestore_v1 import CollectionReference, Query
from loguru import logger


# Secret key for cursor signature
# In a production environment, this should be stored in environment variables
# or a secure configuration system
CURSOR_SECRET = os.environ.get("CURSOR_SECRET", "schemes_pagination_secret_key")

CATALOG_FIELDS = (
    "scheme",
    "agency",
    "summary",
    "description",
    "llm_description",
    "scheme_type",
    "who_is_it_for",
    "what_it_gives",
    "link",
    "image",
    "planning_area",
    "last_scraped_update",
    "status",
    "merged_into",
)

# Scheme documents also hold internal fields (`approved_by` is a reviewer's
# email, `scraped_text` a raw page dump), so public reads of a whole scheme
# (detail page, search, chat) use an allowlist: the catalog card fields plus
# what the detail page renders.
DETAIL_FIELDS = (
    *CATALOG_FIELDS,
    "eligibility",
    "how_to_apply",
    "phone",
    "email",
    "address",
    "service_area",
    "search_booster",
)


@dataclass
class PaginationResult:
    """Page of serialized catalog results plus cursor metadata."""

    data: list[dict[str, Any]]
    next_cursor: Optional[str] = None
    has_more: bool = False
    total_count: Optional[int] = None


def _encode_cursor(doc_id: str) -> str:
    """Encode a signed pagination cursor for a Firestore document ID.

    Args:
        doc_id: Firestore document ID for the last document on the page.

    Returns:
        A URL-safe base64 cursor token containing the document ID and an
        HMAC signature.
    """
    # Create cursor data
    cursor_data = {"doc_id": doc_id}
    cursor_json = json.dumps(cursor_data)

    # Create signature for verification
    signature = hmac.new(CURSOR_SECRET.encode(), cursor_json.encode(), hashlib.sha256).hexdigest()

    # Combine cursor data and signature
    cursor_token = {"data": cursor_data, "signature": signature}

    # Encode as b64
    cursor_token_json = json.dumps(cursor_token).encode()
    cursor_token_b64 = base64.urlsafe_b64encode(cursor_token_json).decode()

    return cursor_token_b64


def _decode_cursor(cursor: str) -> Optional[str]:
    """Decode and validate a pagination cursor.

    Args:
        cursor: URL-safe base64 cursor token previously created by
            `_encode_cursor`.

    Returns:
        The Firestore document ID embedded in the cursor when the token is
        present and the signature is valid. Returns `None` for malformed,
        tampered, or otherwise invalid cursors.
    """
    try:
        # Decode cursor from b64
        cursor_token_json = base64.urlsafe_b64decode(cursor.encode())
        cursor_token = json.loads(cursor_token_json.decode())

        # Extract data and signature
        received_cursor_data = cursor_token.get("data")
        received_signature = cursor_token.get("signature")

        if not received_cursor_data or not received_signature:
            logger.warning("Invalid cursor format: missing data or signature")
            return None

        # Verify signature
        cursor_json = json.dumps(received_cursor_data)
        expected_signature = hmac.new(CURSOR_SECRET.encode(), cursor_json.encode(), hashlib.sha256).hexdigest()

        if not hmac.compare_digest(received_signature, expected_signature):
            logger.warning("Cursor signature verification failed")
            return None

        return received_cursor_data.get("doc_id")
    except Exception as e:
        logger.warning(f"Error decoding cursor: {e}")
        return None


def is_valid_cursor(cursor: str) -> bool:
    """Report whether a cursor is one we issued and can still be trusted.

    Exists so a caller can reject a bad cursor *before* pagination runs.
    `_get_paginated_query` deliberately falls back to the first page instead
    (three separate branches), which suits `/catalog` — a person clicks again and
    sees results. It does not suit a machine consumer: the partner API would
    return page one with `200` and a fresh `next_cursor`, so a client whose cursor
    got truncated re-reads page one forever and never learns why.

    Only covers signature and format. A validly signed cursor whose document has
    since been deleted still falls back to page one inside
    `_get_paginated_query`; schemes are retired rather than deleted, so that path
    is rare and needs a Firestore read to detect.
    """
    return _decode_cursor(cursor) is not None


def _get_paginated_query(
    collection_ref: CollectionReference,
    base_query: Optional[Query] = None,
    cursor: Optional[str] = None,
    limit: int = 10,
    fields: Sequence[str] = CATALOG_FIELDS,
) -> Query:
    """Build a Firestore query with ordering, limit, and optional cursor.

    The query projects onto `CATALOG_FIELDS`, orders by `last_scraped_update`
    from newest to oldest, and requests `limit + 1` documents so the caller can
    determine whether another page exists. When a cursor is provided, the
    corresponding document snapshot is fetched and used with `start_at(...)`.

    The `__name__` tie-break stays implicit: Firestore appends it in the last
    explicit ordering's direction, matching the composite indexes in
    `firestore.indexes.json`. An explicit `__name__ ASCENDING` would need three
    new mixed-direction indexes deployed first.

    Args:
        collection_ref: Base Firestore collection for the catalog.
        base_query: Optional filtered query to paginate instead of the full
            collection.
        cursor: Optional signed cursor token from a previous page.
        limit: Number of documents requested by the caller before the extra
            lookahead document is applied.
        fields: Field paths to project onto; the partner API asks for more
            than the catalog card needs.

    Returns:
        A Firestore query ready to execute.
    """
    # Catalog pages only need card and routing data. Project at the Firestore
    # query so large detail-only fields such as scraped_text are never fetched.
    source = base_query if base_query is not None else collection_ref
    # select() takes one iterable of field paths, not varargs.
    q = source.select(fields).order_by("last_scraped_update", direction=Query.DESCENDING).limit(limit + 1)

    if not cursor:
        return q

    # Decode cursor to get doc_id to start_at
    doc_id = _decode_cursor(cursor)
    if not doc_id:
        return q

    try:
        snapshot = collection_ref.document(doc_id).get()
        if getattr(snapshot, "exists", False):
            return q.start_at(snapshot)
        logger.warning(f"Cursor doc_id not found in collection: {doc_id}")
        return q
    except Exception as e:
        logger.error(f"Error fetching snapshot for cursor doc_id {doc_id}: {e}")
        return q


def _count_total(
    collection_ref: CollectionReference,
    base_query: Optional[Query] = None,
) -> Optional[int]:
    """Return the total number of documents matching the (unpaginated) query.

    Uses a Firestore count() aggregation, which is billed cheaply (roughly one
    read per 1000 matched documents) rather than reading every document. Counts
    the filtered base_query when present, else the whole collection. Returns
    None on failure so the caller can degrade gracefully.

    Issues no `order_by`. `_count_excluded_schemes` counts a `status ==` filter
    through here, and ordering that count would need a composite index per
    filter combination — none of which are deployed. The cost is that a scheme
    missing `last_scraped_update` is counted but never paginated, which the
    frontend's enumeration reports as a total mismatch.
    """
    try:
        source = base_query if base_query is not None else collection_ref
        aggregate = source.count()
        result = aggregate.get()
        # google-cloud-firestore returns a list of aggregation-result rows.
        return int(result[0][0].value)
    except Exception as e:
        logger.warning(f"Failed to count catalog total: {e}")
        return None


def get_paginated_results(
    collection_ref: CollectionReference,
    base_query: Optional[Query] = None,
    cursor: Optional[str] = None,
    limit: int = 10,
    fields: Sequence[str] = CATALOG_FIELDS,
) -> PaginationResult:
    """Execute a paginated catalog query and serialize the result page.

    Args:
        collection_ref: Firestore collection reference.
        base_query: Optional filtered query to paginate.
        cursor: Optional signed cursor token from a previous response.
        limit: Maximum number of results to return in this page.
        fields: Field paths to project onto (defaults to the catalog card fields).

    The function fetches `limit + 1` documents internally to determine whether
    another page exists. Returned documents are converted to dictionaries with
    `DocumentSnapshot.to_dict()`.

    Returns:
        Pagination metadata and serialized document data for the current page.
    """
    # Set default return values
    docs = []
    has_more = False
    next_cursor = None

    ref = _get_paginated_query(collection_ref, base_query, cursor, limit, fields)

    docs = ref.get()

    has_more = len(docs) > limit
    if has_more:
        next_cursor = _encode_cursor(docs[-1].id)
        docs = docs[:-1]

    return PaginationResult(
        data=[{"scheme_id": doc.id, **doc.to_dict()} for doc in docs],
        next_cursor=next_cursor,
        has_more=has_more,
        total_count=_count_total(collection_ref, base_query),
    )
