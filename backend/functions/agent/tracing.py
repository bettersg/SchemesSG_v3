from langfuse import get_client
from langfuse.langchain import CallbackHandler
import logging
import os
from dotenv import load_dotenv, find_dotenv

load_dotenv(find_dotenv())

# Dev and prod share one Langfuse project, so tag each deploy. The quality evaluator scores production only.
os.environ.setdefault(
    "LANGFUSE_TRACING_ENVIRONMENT", "production" if os.getenv("FB_PROJECT_ID") == "schemessg" else "development"
)


def load_langfuse_client_and_handler():
    """Initializes and returns a Langfuse client using environment variables."""
    client = get_client()

    if client.auth_check():
        logging.info("Langfuse client is authenticated and ready!")
    else:
        logging.error("Langfuse authentication failed. Please check your credentials and host.")
    handler = CallbackHandler()
    return client, handler
