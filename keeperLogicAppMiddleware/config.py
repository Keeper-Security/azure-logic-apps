"""Configuration constants for the Keeper Logic App middleware."""

import os
from typing import Any

JsonBody = dict[str, Any]

ENV_KSM_CONFIG = "KSM_CONFIG"

JSON_MIME_TYPE = "application/json"
CONTENT_TYPE_HEADER = "Content-Type"
FUNCTIONS_KEY_HEADER = "x-functions-key"

FIELD_MAX_LENGTH: dict[str, int] = {
    "title": 100,
    "login": 100,
    "password": 100,
    "url": 500,
    "notes": 500,
}
DEFAULT_FIELD_MAX_LENGTH = 500

# Keeper throttles at 200 requests per 10 s per device; stay 10% below that.
RATE_LIMIT_REQUESTS = 180
RATE_LIMIT_WINDOW_SECONDS = 10
RATE_LIMIT_MAX_BUCKETS = 1024

# Bounds how long a rotated Key Vault secret can go unnoticed.
KSM_CACHE_TTL_SECONDS = 600

KEEPER_CONNECT_TIMEOUT_SECONDS = 5
KEEPER_READ_TIMEOUT_SECONDS = 25
THROTTLE_RETRY_AFTER_SECONDS = 30

SECRET_STRING_FIELDS: tuple[str, ...] = ("title", "login", "password", "url", "notes")
EDITABLE_RECORD_FIELD_TYPES: tuple[str, ...] = ("login", "password", "url")
RECORD_TYPE_LOGIN = "login"

FOLDER_TYPE_CLASSIC = "classic"
FOLDER_TYPE_NSF = "nsf"
FOLDER_TAGS: dict[str, str] = {
    FOLDER_TYPE_CLASSIC: "Classic",
    FOLDER_TYPE_NSF: "NSF",
}

ACCESS_DENIED_RESULT_CODE = "access_denied"

CONFIGURATION_ERROR_MESSAGE = "Configuration error"
CONTENT_TYPE_ERROR_MESSAGE = "Content-Type must be application/json"
INVALID_JSON_ERROR_MESSAGE = "Invalid JSON in request body"
JSON_OBJECT_ERROR_MESSAGE = "Request body must be a JSON object"
RATE_LIMIT_ERROR_MESSAGE = "Rate limit exceeded"
SECRET_NOT_FOUND_MESSAGE = "Secret not found"
INVALID_FOLDER_UID_MESSAGE = "folder_uid is not an accessible folder for this application"
EMPTY_CREATE_RESPONSE_MESSAGE = "Secret creation did not return a UID"
CREATE_SUCCESS_MESSAGE = "Secret created successfully"
NOT_EDITABLE_MESSAGE = "The application does not have edit permission on this folder or secret"
ACCESS_DENIED_MESSAGE = "Keeper denied access for this application"
THROTTLED_MESSAGE = "Keeper is throttling requests; retry later"
UPSTREAM_TIMEOUT_MESSAGE = "Keeper did not respond in time"
UPSTREAM_UNAVAILABLE_MESSAGE = "Keeper could not be reached"

FAILED_TO_LIST_SECRETS = "Failed to list secrets"
FAILED_TO_FETCH_SECRET = "Failed to fetch secret"
FAILED_TO_LIST_FOLDERS = "Failed to list folders"
FAILED_TO_CREATE_SECRET = "Failed to create secret"
FAILED_TO_UPDATE_SECRET = "Failed to update secret"


class ConfigurationError(Exception):
    """The KSM configuration is missing or unusable."""


def get_ksm_config() -> str:
    config = (os.environ.get(ENV_KSM_CONFIG) or "").strip()
    if not config:
        raise ConfigurationError(f"{ENV_KSM_CONFIG} environment variable is not set")
    return config
