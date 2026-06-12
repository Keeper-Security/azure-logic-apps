"""Configuration constants for the Keeper Logic App middleware.

Only non-secret names and tunable defaults belong here. Secret values continue
to come from Azure App Settings or local.settings.json.
"""

import os
from typing import Any

JsonBody = dict[str, Any]

ENV_KSM_CONFIG = "KSM_CONFIG"

JSON_MIME_TYPE = "application/json"
CONTENT_TYPE_HEADER = "Content-Type"
FUNCTIONS_KEY_HEADER = "x-functions-key"

# Per-field max lengths for editable secret fields.
FIELD_MAX_LENGTH: dict[str, int] = {
    "title": 100,
    "login": 100,
    "password": 100,
    "url": 500,
    "notes": 500,
}
DEFAULT_FIELD_MAX_LENGTH = 500

# Keeper API throttle: 200 req/10s per Device ID (docs.keeper.io/troubleshooting).
# Pacing at 180/10s gives 10% buffer before Keeper returns 503.
RATE_LIMIT_REQUESTS = 180
RATE_LIMIT_WINDOW_SECONDS = 10

# Bounds staleness after Key Vault rotation.
KSM_CACHE_TTL_SECONDS = 600

SECRET_STRING_FIELDS: tuple[str, ...] = ("title", "login", "password", "url", "notes")
EDITABLE_RECORD_FIELD_TYPES: tuple[str, ...] = ("login", "password", "url")
RECORD_TYPE_LOGIN = "login"

CONFIGURATION_ERROR_MESSAGE = "Configuration error"
CONTENT_TYPE_ERROR_MESSAGE = "Content-Type must be application/json"
INVALID_JSON_ERROR_MESSAGE = "Invalid JSON in request body"
JSON_OBJECT_ERROR_MESSAGE = "Request body must be a JSON object"
RATE_LIMIT_ERROR_MESSAGE = "Rate limit exceeded"
SECRET_NOT_FOUND_MESSAGE = "Secret not found"
INVALID_FOLDER_UID_MESSAGE = "folder_uid is not an accessible folder for this application"
EMPTY_CREATE_RESPONSE_MESSAGE = "Secret creation did not return a UID"
CREATE_SUCCESS_MESSAGE = "Secret created successfully"

FAILED_TO_LIST_SECRETS = "Failed to list secrets"
FAILED_TO_FETCH_SECRET = "Failed to fetch secret"
FAILED_TO_LIST_FOLDERS = "Failed to list folders"
FAILED_TO_CREATE_SECRET = "Failed to create secret"
FAILED_TO_UPDATE_SECRET = "Failed to update secret"


def get_ksm_config() -> str:
    """Return the KSM config from environment variables."""
    config = (os.environ.get(ENV_KSM_CONFIG) or "").strip()
    if not config:
        raise ValueError(
            "KSM_CONFIG environment variable is not set. "
            "Ensure the Key Vault reference is configured in Azure App Settings."
        )
    return config
