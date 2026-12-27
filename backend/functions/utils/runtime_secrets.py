"""Secrets every Function gets from Secret Manager. bettersg/schemessg-infra declares them and holds the values.

Deployed functions read these from Secret Manager. Keep credentials out of the
config-only SCHEMES_APP_CONFIG payload so deployment can bind them as secrets.
In the emulator they come from functions/.env, after it logs that it can't read Secret Manager.
Every Function lists all of them: each one runs main.py, which imports every module.
"""

RUNTIME_SECRETS = [
    "FB_PRIVATE_KEY",
    "AZURE_OPENAI_API_KEY_SEA",  # chat and embeddings: the app's only Azure key
    "SLACK_BOT_TOKEN",
    "SLACK_SIGNING_SECRET",
    "CURSOR_SECRET",
    "GA4_API_SECRET",  # Measurement Protocol, for partner API events
]
