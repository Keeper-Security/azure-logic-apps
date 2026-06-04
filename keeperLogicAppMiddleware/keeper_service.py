"""Keeper Secrets Manager service helpers and runtime middleware state."""

import functools
import json
import logging
import threading
import time
from collections import deque
from http import HTTPStatus
from typing import Any, Callable

import azure.functions as func
from keeper_secrets_manager_core import SecretsManager
from keeper_secrets_manager_core.storage import InMemoryKeyValueStorage

from config import (
    CONFIGURATION_ERROR_MESSAGE,
    JSON_MIME_TYPE,
    KSM_CACHE_TTL_SECONDS,
    RATE_LIMIT_ERROR_MESSAGE,
    RATE_LIMIT_REQUESTS,
    RATE_LIMIT_WINDOW_SECONDS,
    get_ksm_config,
)
from http_utils import error_response, get_functions_key

logger = logging.getLogger(__name__)

_rate_limit_lock = threading.Lock()
_rate_limit_buckets: dict[str, deque[float]] = {}

_ksm_client_cache: tuple[float, SecretsManager] | None = None
_ksm_client_lock = threading.Lock()


def rate_limit_check(req: func.HttpRequest) -> func.HttpResponse | None:
    """Return 429 response if the caller exceeds the rate limit."""
    key = get_functions_key(req)
    now = time.monotonic()

    with _rate_limit_lock:
        bucket = _rate_limit_buckets.get(key)
        if bucket is None:
            bucket = deque()
            _rate_limit_buckets[key] = bucket

        cutoff = now - RATE_LIMIT_WINDOW_SECONDS
        while bucket and bucket[0] <= cutoff:
            bucket.popleft()

        if len(bucket) >= RATE_LIMIT_REQUESTS:
            retry_after = max(
                1,
                int(RATE_LIMIT_WINDOW_SECONDS - (now - bucket[0]) + 0.9999),
            )
            payload = {
                "error": RATE_LIMIT_ERROR_MESSAGE,
                "retry_after_seconds": retry_after,
            }
            return func.HttpResponse(
                json.dumps(payload),
                mimetype=JSON_MIME_TYPE,
                status_code=HTTPStatus.TOO_MANY_REQUESTS,
                headers={"Retry-After": str(retry_after)},
            )

        bucket.append(now)
        return None


def get_ksm_client() -> SecretsManager:
    """Return a cached KSM client; refreshes every 10 min for config rotation."""
    global _ksm_client_cache
    now = time.monotonic()
    with _ksm_client_lock:
        if (
            _ksm_client_cache
            and (now - _ksm_client_cache[0]) < KSM_CACHE_TTL_SECONDS
        ):
            return _ksm_client_cache[1]
        client = SecretsManager(config=InMemoryKeyValueStorage(get_ksm_config()))
        _ksm_client_cache = (now, client)
        return client


def folders_as_dicts(client: SecretsManager) -> list[dict[str, Any]]:
    """Return folder list as dicts."""
    folders = client.get_folders()
    results: list[dict[str, Any]] = []
    for f in folders:
        uid = getattr(f, "folder_uid", None) or getattr(f, "uid", "")
        name = getattr(f, "name", "")
        parent_uid = getattr(f, "parent_uid", "")
        results.append({"uid": uid, "name": name, "parent_uid": parent_uid})
    return results


def valid_folder_uids(client: SecretsManager) -> set[str]:
    """Return the set of accessible folder UIDs."""
    return {f["uid"] for f in folders_as_dicts(client) if f.get("uid")}


def serialize_secret_record(record: Any) -> dict[str, Any]:
    """Build a flat response payload from any record type.

    Iterates ALL fields from the SDK record and flattens them as top-level
    keys so login, SSH, BankCard, and every other record type are returned
    with their full field data.
    """
    data: dict[str, Any] = getattr(record, "dict", {}) or {}
    raw_fields: list[dict[str, Any]] = data.get("fields", [])
    custom_fields: list[dict[str, Any]] = data.get("custom", [])

    result: dict[str, Any] = {
        "uid": record.uid,
        "title": record.title,
        "type": record.type,
        "notes": data.get("notes", ""),
        "folder_uid": getattr(record, "folder_uid", ""),
        "is_editable": getattr(record, "is_editable", False),
    }

    for f in raw_fields:
        field_type = f.get("type", "")
        values = f.get("value", [])
        if not field_type:
            continue
        result[field_type] = values[0] if len(values) == 1 else values

    result["custom"] = [
        {
            "type": c.get("type", ""),
            "label": c.get("label", ""),
            "value": c.get("value", []),
        }
        for c in custom_fields
    ]

    return result


def endpoint(
    route_name: str,
    failure_message: str,
    log: logging.Logger | None = None,
) -> Callable:
    """Enforce rate limit, then catch KSM/runtime errors for route handlers."""
    route_logger = log or logger

    def decorator(
        fn: Callable[..., func.HttpResponse],
    ) -> Callable[..., func.HttpResponse]:
        @functools.wraps(fn)
        def wrapper(
            req: func.HttpRequest, *args: Any, **kwargs: Any
        ) -> func.HttpResponse:
            rl = rate_limit_check(req)
            if rl is not None:
                return rl
            try:
                return fn(req, *args, **kwargs)
            except ValueError:
                route_logger.exception("KSM configuration error in %s.", route_name)
                return error_response(CONFIGURATION_ERROR_MESSAGE)
            except Exception:
                route_logger.exception("%s failed.", route_name)
                return error_response(failure_message)

        return wrapper

    return decorator
