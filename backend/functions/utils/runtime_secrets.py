"""Secrets every Function gets from Secret Manager. bettersg/schemessg-infra declares them and holds the values.

Deployed, they come from Secret Manager, so they must not also be in FUNCTIONS_ENV_VARS*, or the deploy fails.
In the emulator they come from functions/.env, after it logs that it can't read Secret Manager.
Every Function lists all of them: each one runs main.py, which imports every module.
"""

RUNTIME_SECRETS = [
    "FB_PRIVATE_KEY",
    "AZURE_OPENAI_API_KEY_SEA",  # chat and embeddings: the SEA resource's one key
    "AZURE_OPENAI_API_KEY_EASTUS2",
    "AZURE_OPENAI_API_KEY_JAPANEAST",
    "SLACK_BOT_TOKEN",
    "SLACK_SIGNING_SECRET",
    "LANGFUSE_SECRET_KEY",  # read by the Langfuse SDK
    "CURSOR_SECRET",
]
