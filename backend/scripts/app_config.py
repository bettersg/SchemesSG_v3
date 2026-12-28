"""Validate the config-only payload shared by local setup and CI."""

import json
from urllib.parse import urlsplit


APP_CONFIG_SECRET = "SCHEMES_APP_CONFIG"
FUNCTIONS_REQUIRED = frozenset({
    "AZURE_OPENAI_DEPLOYMENT_NAME",
    "AZURE_OPENAI_EMBEDDING_DEPLOYMENT_NAME",
    "AZURE_OPENAI_EMBEDDING_ENDPOINT",
    "AZURE_OPENAI_ENDPOINT_SEA",
    "FB_API_KEY",
    "FB_AUTH_PROVIDER_X509_CERT_URL",
    "FB_AUTH_URI",
    "FB_CLIENT_EMAIL",
    "FB_CLIENT_ID",
    "FB_CLIENT_X509_CERT_URL",
    "FB_PRIVATE_KEY_ID",
    "FB_PROJECT_ID",
    "FB_TOKEN_URI",
    "FB_TYPE",
    "FB_UNIVERSE_DOMAIN",
    "OPENAI_API_VERSION",
    "OPENAI_EMBEDDING_API_VERSION",
    "PROCESSOR_SERVICE_URL",
    "SLACK_CHANNEL_ID",
})
FUNCTIONS_OPTIONAL = frozenset({
    "AZURE_OPENAI_ENDPOINT",
    "AZURE_OPENAI_ENDPOINT_EASTUS2",
    "AZURE_OPENAI_ENDPOINT_JAPANEAST",
    "LANGFUSE_BASE_URL",
    "LANGFUSE_PUBLIC_KEY",
})
PROCESSOR_ONLY = frozenset({"ONEMAP_EMAIL"})
FRONTEND_REQUIRED = frozenset({
    "NEXT_PUBLIC_API_BASE_URL",
    "NEXT_PUBLIC_FB_API_KEY",
    "NEXT_PUBLIC_FIREBASE_APP_ID",
    "NEXT_PUBLIC_FIREBASE_PROJECT_ID",
})
FRONTEND_OPTIONAL = frozenset({"NEXT_PUBLIC_FIREBASE_MEASUREMENT_ID"})
URL_KEYS = frozenset({
    "AZURE_OPENAI_EMBEDDING_ENDPOINT",
    "AZURE_OPENAI_ENDPOINT",
    "AZURE_OPENAI_ENDPOINT_EASTUS2",
    "AZURE_OPENAI_ENDPOINT_JAPANEAST",
    "AZURE_OPENAI_ENDPOINT_SEA",
    "FB_AUTH_PROVIDER_X509_CERT_URL",
    "FB_AUTH_URI",
    "FB_CLIENT_X509_CERT_URL",
    "FB_TOKEN_URI",
    "LANGFUSE_BASE_URL",
    "NEXT_PUBLIC_API_BASE_URL",
    "PROCESSOR_SERVICE_URL",
})


def unique_object(pairs: list[tuple[str, object]]) -> dict[str, object]:
    result: dict[str, object] = {}
    for key, value in pairs:
        if key in result:
            raise ValueError("JSON contains a duplicate key")
        result[key] = value
    return result


def _is_http_url(value: str) -> bool:
    try:
        url = urlsplit(value)
        return (
            url.scheme in {"http", "https"}
            and bool(url.hostname)
            and url.port != 0
            and not any(char.isspace() for char in value)
        )
    except ValueError:
        return False


def validate_section(
    name: str, section: object, required: frozenset[str], optional: frozenset[str],
) -> dict[str, str]:
    if not isinstance(section, dict):
        raise ValueError(f"{name} must be an object")
    if section.keys() - required - optional:
        raise ValueError(f"{name} contains unsupported keys")
    missing = required - section.keys()
    if missing:
        raise ValueError(f"{name} missing required keys: {', '.join(sorted(missing))}")
    for key, value in section.items():
        if (
            not isinstance(value, str)
            or (key in required and not value)
            or value != value.strip()
            or any(char in value for char in "\n\r\0$")
        ):
            raise ValueError(f"{name}.{key} must be a single-line literal string")
        try:
            value.encode("utf-8")
        except UnicodeEncodeError:
            raise ValueError(f"{name}.{key} must be valid UTF-8") from None
        if key in URL_KEYS and value and not _is_http_url(value):
            raise ValueError(f"{name}.{key} must be an absolute HTTP(S) URL")
    return section


def parse_app_config(payload: bytes, project: str) -> tuple[dict[str, str], dict[str, str]]:
    try:
        data = json.loads(payload, object_pairs_hook=unique_object)
    except (json.JSONDecodeError, UnicodeDecodeError):
        raise ValueError("expected valid JSON") from None
    if not isinstance(data, dict) or data.keys() != {"backend", "frontend"}:
        raise ValueError("expected backend and frontend objects")

    backend = validate_section("backend", data["backend"], FUNCTIONS_REQUIRED | PROCESSOR_ONLY, FUNCTIONS_OPTIONAL)
    frontend = validate_section("frontend", data["frontend"], FRONTEND_REQUIRED, FRONTEND_OPTIONAL)
    for section, key in ((backend, "FB_PROJECT_ID"), (frontend, "NEXT_PUBLIC_FIREBASE_PROJECT_ID")):
        if section[key] != project:
            raise ValueError(f"{key} does not match the requested project")
    # An empty measurement ID takes precedence over legacy values in .env.
    return backend, dict.fromkeys(FRONTEND_OPTIONAL, "") | frontend
