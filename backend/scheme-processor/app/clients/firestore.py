"""
Firestore client for Cloud Run service.

Provides connection to Firestore for reading/writing scheme data.
"""

import os

from firebase_admin import credentials, firestore, initialize_app
from loguru import logger


_db = None


def get_firestore_client():
    """
    Get or create Firestore client.

    Uses Firebase Admin SDK credentials from environment variables,
    falling back to Application Default Credentials on Cloud Run.
    """
    global _db
    if _db is not None:
        return _db

    try:
        private_key = os.getenv("FB_PRIVATE_KEY", "").replace("\\n", "\n")

        if private_key and os.getenv("FB_PROJECT_ID"):
            cred = credentials.Certificate(
                {
                    "type": os.getenv("FB_TYPE", "service_account"),
                    "project_id": os.getenv("FB_PROJECT_ID"),
                    "private_key_id": os.getenv("FB_PRIVATE_KEY_ID"),
                    "private_key": private_key,
                    "client_email": os.getenv("FB_CLIENT_EMAIL"),
                    "client_id": os.getenv("FB_CLIENT_ID"),
                    "auth_uri": os.getenv("FB_AUTH_URI", "https://accounts.google.com/o/oauth2/auth"),
                    "token_uri": os.getenv("FB_TOKEN_URI", "https://oauth2.googleapis.com/token"),
                    "auth_provider_x509_cert_url": os.getenv(
                        "FB_AUTH_PROVIDER_X509_CERT_URL", "https://www.googleapis.com/oauth2/v1/certs"
                    ),
                    "client_x509_cert_url": os.getenv("FB_CLIENT_X509_CERT_URL"),
                }
            )
            initialize_app(cred)
        else:
            logger.info("Firebase credentials not configured, using ADC")
            initialize_app(options={"projectId": os.getenv("FB_PROJECT_ID")})

        _db = firestore.client()
        logger.info(f"Connected to Firestore: {os.getenv('FB_PROJECT_ID')}")
        return _db

    except Exception as e:
        logger.error(f"Failed to initialize Firestore: {e}")
        return None


# A Firestore document holds 1 MiB in all. The raw page is kept for reference only, so it gives way to the draft beside it.
MAX_PAGE_TEXT_BYTES = 500_000


def save_draft(db, doc_id: str, data: dict) -> None:
    """Save what the review form opens with. Raises when it can't, so that no card is posted for a blank form (#548)."""
    text = (data.get("scraped_text") or "").encode()[:MAX_PAGE_TEXT_BYTES].decode(errors="ignore")
    if not (
        update_scheme_entry(db, doc_id, {**data, "scraped_text": text})
        or update_scheme_entry(db, doc_id, {**data, "scraped_text": ""})
    ):
        raise RuntimeError("The draft could not be saved, so there is nothing to review")


def update_scheme_entry(db, doc_id: str, data: dict) -> bool:
    """
    Update schemeEntries document.

    Args:
        db: Firestore client
        doc_id: Document ID in schemeEntries collection
        data: Fields to update

    Returns:
        True if successful, False otherwise
    """
    if db is None:
        logger.warning("Firestore not available, skipping update")
        return False

    try:
        entry_ref = db.collection("schemeEntries").document(doc_id)
        entry_ref.update(data)
        return True
    except Exception as e:
        logger.error(f"Failed to update schemeEntries/{doc_id}: {e}")
        return False
