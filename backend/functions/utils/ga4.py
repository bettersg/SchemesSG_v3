"""Server-side GA4 events for the partner API, sent with the Measurement Protocol.

Only the key name (`consumer`), the endpoint and the status code are sent. Never add search text:
see "No PII, ever" in docs/analytics.md.
"""

import hashlib
import os

import requests
from loguru import logger


COLLECT_URL = "https://www.google-analytics.com/mp/collect"

# The website's own web streams (docs/analytics.md). Public: they ship in every page.
MEASUREMENT_IDS = {"schemessg": "G-VBPLJL8GYV", "schemessg-v3-dev": "G-QXYGFZZ7X6"}

# Key names that scripts/smoke_partner_api.py seeds.
SMOKE_CONSUMER_PREFIX = "smoke-test"

# The send blocks the partner's response: Cloud Functions may freeze background work once it returns.
TIMEOUT_SECONDS = 1


def track_partner_request(consumer: str, endpoint: str, status_code: int) -> None:
    """Send one ``partner_api_request`` event. Never raises.

    Does nothing without ``GA4_API_SECRET`` or a known project, and for smoke test keys.

    Args:
        consumer: Key name from the partner's ``partner_keys`` document.
        endpoint: Partner API operation, e.g. ``search``.
        status_code: HTTP status returned to the partner.
    """
    api_secret = os.getenv("GA4_API_SECRET")
    measurement_id = MEASUREMENT_IDS.get(os.getenv("FB_PROJECT_ID", ""))
    if not api_secret or not measurement_id or consumer.startswith(SMOKE_CONSUMER_PREFIX):
        return

    # GA4 requires a client_id shaped <number>.<number>. One per key name, so a partner is one "user".
    digest = hashlib.sha256(consumer.encode()).hexdigest()
    client_id = f"{int(digest[:8], 16)}.{int(digest[8:16], 16)}"

    try:
        requests.post(
            COLLECT_URL,
            params={"measurement_id": measurement_id, "api_secret": api_secret},
            json={
                "client_id": client_id,
                "events": [
                    {
                        "name": "partner_api_request",
                        "params": {"partner_id": consumer, "endpoint": endpoint, "status_code": status_code},
                    }
                ],
            },
            timeout=TIMEOUT_SECONDS,
        ).raise_for_status()
    except Exception as exc:  # noqa: BLE001 - analytics must never affect the partner's response
        # Type only: a requests error message includes the URL, which carries the api_secret.
        logger.warning(f"GA4 partner event not sent: {type(exc).__name__}")
