"""HTTP response, request parsing, and validation helpers."""

import hashlib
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


def caller_id(req: func.HttpRequest) -> str:
    """Stable identifier for the caller that never keeps the raw function key."""
    key = req.headers.get(FUNCTIONS_KEY_HEADER) or req.params.get("code", "")
    return hashlib.sha256(key.encode()).hexdigest()[:16]


def json_response(
    body: dict[str, Any] | list[Any],
    status_code: int = HTTPStatus.OK,
    headers: dict[str, str] | None = None,
) -> func.HttpResponse:
    return func.HttpResponse(
        json.dumps(body),
        mimetype=JSON_MIME_TYPE,
        status_code=status_code,
        headers=headers,
    )


def error_response(
    message: str,
    status_code: int = HTTPStatus.INTERNAL_SERVER_ERROR,
    headers: dict[str, str] | None = None,
    **extra: Any,
) -> func.HttpResponse:
    return json_response({"error": message, **extra}, status_code, headers)


def parse_json_body(
    req: func.HttpRequest,
) -> tuple[JsonBody | None, func.HttpResponse | None]:
    content_type = req.headers.get(CONTENT_TYPE_HEADER, "").lower()
    if JSON_MIME_TYPE not in content_type:
        return None, error_response(
            CONTENT_TYPE_ERROR_MESSAGE, HTTPStatus.UNSUPPORTED_MEDIA_TYPE
        )
    try:
        body = req.get_json()
    except ValueError:
        return None, error_response(INVALID_JSON_ERROR_MESSAGE, HTTPStatus.BAD_REQUEST)
    if not isinstance(body, dict):
        return None, error_response(JSON_OBJECT_ERROR_MESSAGE, HTTPStatus.BAD_REQUEST)
    return body, None


def validate_uid(uid_value: str | None) -> tuple[str | None, func.HttpResponse | None]:
    if uid_value is None or not str(uid_value).strip():
        return None, error_response("uid is required", HTTPStatus.BAD_REQUEST)
    return str(uid_value).strip(), None


def require_string(
    body: JsonBody, name: str
) -> tuple[str | None, func.HttpResponse | None]:
    """Require body[name] to be a non-blank string; return it stripped."""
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
    """Return a 400 response if any provided field is not a string or is too long."""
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
