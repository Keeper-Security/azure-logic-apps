"""HTTP response, request parsing, and validation helpers."""

import json
from http import HTTPStatus
from typing import Any

import azure.functions as func

from config import (
    CONTENT_TYPE_ERROR_MESSAGE,
    CONTENT_TYPE_HEADER,
    DEFAULT_FIELD_MAX_LENGTH,
    FIELD_MAX_LENGTH,
    FUNCTIONS_KEY_HEADER,
    INVALID_JSON_ERROR_MESSAGE,
    JSON_MIME_TYPE,
    JSON_OBJECT_ERROR_MESSAGE,
    JsonBody,
)


def get_functions_key(req: func.HttpRequest) -> str:
    return req.headers.get(FUNCTIONS_KEY_HEADER, "")


def json_response(
    body: dict[str, Any] | list[Any],
    status_code: int = HTTPStatus.OK,
) -> func.HttpResponse:
    return func.HttpResponse(
        json.dumps(body),
        mimetype=JSON_MIME_TYPE,
        status_code=status_code,
    )


def error_response(
    message: str,
    status_code: int = HTTPStatus.INTERNAL_SERVER_ERROR,
    **extra: Any,
) -> func.HttpResponse:
    payload = {"error": message, **extra}
    return json_response(payload, status_code)


def parse_json_body(
    req: func.HttpRequest,
) -> tuple[JsonBody | None, func.HttpResponse | None]:
    """Parse and validate a JSON request body with Content-Type check."""
    content_type = req.headers.get(CONTENT_TYPE_HEADER, "").lower()
    if JSON_MIME_TYPE not in content_type:
        return None, error_response(
            CONTENT_TYPE_ERROR_MESSAGE,
            HTTPStatus.UNSUPPORTED_MEDIA_TYPE,
        )
    try:
        body = req.get_json()
    except (ValueError, json.JSONDecodeError):
        return None, error_response(INVALID_JSON_ERROR_MESSAGE, HTTPStatus.BAD_REQUEST)
    if not isinstance(body, dict):
        return None, error_response(JSON_OBJECT_ERROR_MESSAGE, HTTPStatus.BAD_REQUEST)
    return body, None


def validate_uid(uid_value: str | None) -> tuple[str | None, func.HttpResponse | None]:
    """Validate that a UID path parameter is present and non-empty."""
    if uid_value is None or not str(uid_value).strip():
        return None, error_response("uid is required", HTTPStatus.BAD_REQUEST)
    return str(uid_value).strip(), None


def require_string(
    body: JsonBody, name: str
) -> tuple[str | None, func.HttpResponse | None]:
    """Validate that body[name] is present and a non-empty string."""
    raw = body.get(name)
    if raw is None:
        return None, error_response(f"{name} is required", HTTPStatus.BAD_REQUEST)
    if not isinstance(raw, str):
        return None, error_response(f"{name} must be a string", HTTPStatus.BAD_REQUEST)
    if not raw.strip():
        return None, error_response(
            f"{name} must not be blank (whitespace-only values are not allowed)",
            HTTPStatus.BAD_REQUEST,
        )
    return raw.strip(), None


def validate_string_fields(fields: JsonBody) -> func.HttpResponse | None:
    """Return a 400 error response if any field is non-string or too long."""
    for name, value in fields.items():
        if value is None:
            continue
        if not isinstance(value, str):
            return error_response(f"{name} must be a string", HTTPStatus.BAD_REQUEST)
        limit = FIELD_MAX_LENGTH.get(name, DEFAULT_FIELD_MAX_LENGTH)
        if len(value) > limit:
            return error_response(
                f"{name} exceeds {limit} characters", HTTPStatus.BAD_REQUEST
            )
    return None
