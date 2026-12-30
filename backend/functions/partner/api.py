"""Partner API — a single Firebase function serving the versioned partner surface.

    GET   /v1/schemes              list + filter
    GET   /v1/schemes/{scheme_id}  detail
    POST  /v1/schemes/search       semantic search

One function rather than three because the version belongs in the path, not in a
function name: a Firebase function's name is the first path segment, so it forms
the *service root* and everything after it arrives as ``req.path`` to route.

Local testing:
    http://127.0.0.1:5001/schemessg-v3-dev/asia-southeast1/partner_api/v1/schemes

Deliberately absent:

* **No warmup, and no ``is_warmup`` bypass.** This function is not in
  ``keep_endpoints_warm``. Warmup exists to spare *interactive site users* a cold
  start; a server-to-server partner is latency-tolerant. Adding it would mean
  standing a live partner key up in function environment config, and an env var
  whose absence fails silently forever, to save a cold start nobody is waiting on.
  Do not "fix" the omission.

* **No CORS.** ``utils/cors_config.ALLOWED_ORIGINS`` is a browser-``Origin``
  allowlist, and CORS is enforced by browsers, not by servers — a partner's backend
  ignores it entirely. Omitting it is the security control: the only way a partner
  could use this from browser JavaScript is by shipping their secret key to every
  end user, so the absent headers make that mistake fail in development instead of
  leaking the key in production. A partner needing browser access should proxy
  through their own backend. **Do not add partner domains to ALLOWED_ORIGINS.**
"""

from typing import Any

from fb_manager.firebaseManager import FirebaseManager
from firebase_functions import https_fn, options
from loguru import logger
from schemes.catalog import (
    DEFAULT_LIMIT,
    build_catalog_filters,
    list_schemes,
    normalize_filter_values,
)
from utils.catalog_filtering import parse_updated_since
from utils.catalog_pagination import is_valid_cursor
from utils.ga4 import track_partner_request
from utils.json_utils import safe_json_dumps
from utils.partner_auth import AuthError, check_and_increment_rate_limit, verify_partner_key
from utils.runtime_secrets import RUNTIME_SECRETS
from utils.scheme_lifecycle import NON_SEARCHABLE_STATUSES, RETIRED_STATUS

from .routing import Route, RouteError, resolve_route
from .serializers import (
    CURSOR_ERROR_MESSAGE,
    LIST_FIELDS,
    PartnerRequestError,
    clamp_limit,
    error_body,
    to_public_scheme,
)


SCHEMES_COLLECTION = "schemes"

# Partner list params: the documented catalog filters, updated_since and pagination.
# Named here so a filter added for our own catalog page does not widen this contract.
# Notably no `is_warmup` and no `sort`, unlike the frontend's /catalog.
LIST_FILTERS = ("agency", "area", "category")
LIST_QUERY_PARAMS = {*LIST_FILTERS, "updated_since", "limit", "cursor"}


def create_firebase_manager() -> FirebaseManager:
    """Factory function to create a FirebaseManager instance."""
    return FirebaseManager()


@https_fn.on_request(
    region="asia-southeast1",
    # 2GB because the search branch loads the embeddings/ranking stack.
    #
    # This module keeps that stack out of its own import graph (see the lazy import
    # in _dispatch, asserted by test_partner_handlers.py). Be aware that today it
    # buys nothing at runtime: main.py imports agent.handler at module scope, which
    # imports search.retriever, so every function in this deployment already pays
    # the load. The lazy import is the half we control, and it starts paying off
    # the moment agent.handler defers its own import.
    memory=options.MemoryOption.GB_2,
    secrets=RUNTIME_SECRETS,
)
def partner_api(req: https_fn.Request) -> https_fn.Response:
    """Handler for the partner API.

    Args:
        req (https_fn.Request): request sent from the partner.

    Returns:
        https_fn.Response: response sent to the partner.
    """
    # Auth and throttling talk to Firestore, so they can raise. Wrapped so a
    # backend blip still answers in the documented error envelope, not a bare 500.
    try:
        db = create_firebase_manager().firestore_client

        identity = verify_partner_key(req, db)
        if isinstance(identity, AuthError):
            # No consumer was identified, so there is no budget to report. Rate-limit
            # headers are deliberately absent here rather than guessed at.
            return _error(identity.code, identity.message, identity.status)

        allowed, remaining = check_and_increment_rate_limit(
            db, identity.consumer, identity.rate_limit_per_min
        )
    except Exception:  # noqa: BLE001 - partner-facing 5xx must not leak internals
        logger.exception("partner_api auth/rate-limit failed")
        return _error("internal_error", "Internal server error", 500)

    rate_limit = identity.rate_limit_per_min
    rate_headers = _limit_headers(remaining, rate_limit)
    if not allowed:
        return _error(
            "rate_limited",
            f"Rate limit of {rate_limit} requests/minute exceeded",
            429,
            headers={**rate_headers, "Retry-After": "60"},
        )

    route = resolve_route(req.method, req.path)
    if isinstance(route, RouteError):
        return _error(route.code, route.message, route.status, headers=rate_headers)

    response = _serve(route, req, db, rate_headers, identity.consumer)
    # Searches only for now: the counts wanted are searches per key name.
    if route.kind == "search":
        track_partner_request(identity.consumer, route.kind, response.status_code)
    return response


def _serve(
    route: Route, req: https_fn.Request, db: Any, rate_headers: dict[str, str], consumer: str
) -> https_fn.Response:
    """Run a routed request, turning failures into the partner error envelope."""
    try:
        return _dispatch(route, req, db, rate_headers)
    except PartnerRequestError as exc:
        # Only messages authored in this package reach a partner. A bare
        # `except ValueError` here would also echo messages raised inside
        # Firestore, pandas or the shared catalog helpers.
        return _error("invalid_request", exc.client_message, 400, headers=rate_headers)
    except Exception:  # noqa: BLE001 - partner-facing 5xx must not leak internals
        logger.exception(f"partner_api failed for consumer={consumer} path={req.path}")
        return _error("internal_error", "Internal server error", 500, headers=rate_headers)


def _dispatch(route: Route, req: https_fn.Request, db: Any, headers: dict[str, str]) -> https_fn.Response:
    """Route a verified request to its handler."""
    if route.kind == "list":
        return _json(_handle_list(db, req.args), headers=headers)

    if route.kind == "detail":
        body, status = _handle_detail(db, route.scheme_id)
        return _json(body, status=status, headers=headers)

    # Validated before the import below, so a malformed body is rejected without
    # paying for the embeddings stack. `get_json` happily returns a list, string
    # or number for valid JSON that isn't an object, and handle_search would then
    # blow up on .get() as a 500.
    payload = req.get_json(silent=True) or {}
    if not isinstance(payload, dict):
        raise PartnerRequestError("Request body must be a JSON object")

    # Lazy import: keeps the embeddings/ranking stack out of list and detail.
    from .search import handle_search

    return _json(handle_search(create_firebase_manager(), payload), headers=headers)


def _handle_list(db: Any, args: Any) -> dict[str, Any]:
    """List schemes; filters combine (AND) and each takes several values (OR)."""
    unknown = set(args.keys()) - LIST_QUERY_PARAMS
    if unknown:
        raise PartnerRequestError(f"Unsupported query parameter(s): {', '.join(sorted(unknown))}")

    # No `or None`: `?cursor=` present but empty is a cursor truncated to nothing,
    # and the docs promise a 400 for a truncated cursor. Only an absent parameter
    # means "start at the first page".
    cursor = args.get("cursor")
    if cursor is not None and not is_valid_cursor(cursor):
        raise PartnerRequestError(CURSOR_ERROR_MESSAGE)

    values: dict[str, list[str]] = {}
    for filter_name in LIST_FILTERS:
        raw_values = [value.strip() for value in args.getlist(filter_name) if value.strip()]
        if not raw_values:
            continue
        # Only `normalize` is wrapped, because it is the only client-driven call
        # here. A ValueError raised deeper — inside Firestore or pagination — must
        # stay a logged 500 rather than have its internal message restated to a
        # partner. The message below is ours, not the catalog's.
        try:
            values[filter_name] = normalize_filter_values(filter_name, raw_values)
        except ValueError as exc:
            shown = raw_values[0] if len(raw_values) == 1 else raw_values
            raise PartnerRequestError(f"Invalid value for {filter_name!r}: {shown!r}") from exc

    updated_since = None
    raw_since = args.get("updated_since")
    if raw_since is not None:
        try:
            updated_since = parse_updated_since(raw_since)
        except ValueError as exc:
            raise PartnerRequestError(
                f"Invalid value for 'updated_since': {raw_since!r}. Use ISO 8601, e.g. 2026-10-01T00:00:00Z"
            ) from exc

    collection = db.collection(SCHEMES_COLLECTION)
    filters = build_catalog_filters(collection, values, updated_since)

    # Partners never see retired *or* inactive in a listing. With updated_since they
    # do, carrying their status, so an incremental sync learns what to drop.
    results = list_schemes(
        collection,
        filters,
        cursor=cursor,
        limit=clamp_limit(args.get("limit"), default=DEFAULT_LIMIT),
        exclude_statuses=frozenset() if updated_since else NON_SEARCHABLE_STATUSES,
        fields=LIST_FIELDS,
    )

    return {
        "data": [to_public_scheme(item.get("scheme_id"), item) for item in results.data],
        "next_cursor": results.next_cursor,
        "has_more": results.has_more,
        "total_count": results.total_count,
    }


def _handle_detail(db: Any, scheme_id: str) -> tuple[dict[str, Any], int]:
    """Fetch one scheme by ID, signalling merge targets for retired schemes."""
    doc = db.collection(SCHEMES_COLLECTION).document(scheme_id).get()
    if not doc.exists:
        return error_body("not_found", "Scheme with provided id does not exist"), 404

    data = doc.to_dict() or {}
    status = data.get("status")

    if status in NON_SEARCHABLE_STATUSES:
        merged_into = data.get("merged_into")
        if status == RETIRED_STATUS and merged_into:
            # A bare 404 would leave the partner holding a dead id with no way to
            # learn it became a different one.
            return (
                error_body(
                    "scheme_retired",
                    "Scheme was retired and merged into another scheme",
                    merged_into=merged_into,
                ),
                404,
            )
        return error_body("not_found", "Scheme with provided id does not exist"), 404

    return {"data": to_public_scheme(doc.id, data)}, 200


def _limit_headers(remaining: int, limit: int) -> dict[str, str]:
    return {"X-RateLimit-Remaining": str(remaining), "X-RateLimit-Limit": str(limit)}


def _json(body: dict[str, Any], status: int = 200, headers: dict[str, str] | None = None) -> https_fn.Response:
    return https_fn.Response(
        response=safe_json_dumps(body),
        status=status,
        mimetype="application/json",
        headers=headers or {},
    )


def _error(code: str, message: str, status: int, headers: dict[str, str] | None = None) -> https_fn.Response:
    return _json(error_body(code, message), status=status, headers=headers)
