"""Keeper client, folder resolution, record serialization, and error mapping."""

import functools
import logging
import threading
import time
from collections import deque
from http import HTTPStatus
from typing import Any, Callable

import azure.functions as func
import requests
from keeper_secrets_manager_core import SecretsManager
from keeper_secrets_manager_core.dto.dtos import guard_invalid_url
from keeper_secrets_manager_core.dto.payload import CreateOptions, KSMHttpResponse
from keeper_secrets_manager_core.exceptions import KeeperAccessDenied, KeeperError, KeeperThrottleError
from keeper_secrets_manager_core.storage import InMemoryKeyValueStorage
from keeper_secrets_manager_core.utils import bytes_to_base64

from config import (
    ACCESS_DENIED_MESSAGE,
    ACCESS_DENIED_RESULT_CODE,
    CONFIGURATION_ERROR_MESSAGE,
    FOLDER_TAGS,
    FOLDER_TYPE_CLASSIC,
    FOLDER_TYPE_NSF,
    KEEPER_CONNECT_TIMEOUT_SECONDS,
    KEEPER_READ_TIMEOUT_SECONDS,
    KSM_CACHE_TTL_SECONDS,
    RATE_LIMIT_ERROR_MESSAGE,
    RATE_LIMIT_MAX_BUCKETS,
    RATE_LIMIT_REQUESTS,
    RATE_LIMIT_WINDOW_SECONDS,
    THROTTLE_RETRY_AFTER_SECONDS,
    THROTTLED_MESSAGE,
    UPSTREAM_TIMEOUT_MESSAGE,
    UPSTREAM_UNAVAILABLE_MESSAGE,
    ConfigurationError,
    get_ksm_config,
)
from http_utils import caller_id, error_response

logger = logging.getLogger(__name__)

_rate_limit_lock = threading.Lock()
_rate_limit_buckets: dict[str, deque[float]] = {}

_ksm_client_cache: tuple[float, SecretsManager] | None = None
_ksm_client_lock = threading.Lock()


class _TimeoutSecretsManager(SecretsManager):
    """SecretsManager whose HTTP calls time out instead of waiting indefinitely."""

    @staticmethod
    def post_function(
        url, transmission_key, encrypted_payload_and_signature,
        verify_ssl_certs=True, proxy_url=None,
    ):
        headers = {
            "Content-Type": "application/octet-stream",
            "Content-Length": str(len(encrypted_payload_and_signature.encrypted_payload)),
            "PublicKeyId": str(transmission_key.publicKeyId),
            "TransmissionKey": bytes_to_base64(transmission_key.encryptedKey),
            "Authorization": "Signature %s"
            % bytes_to_base64(encrypted_payload_and_signature.signature),
        }
        with guard_invalid_url():
            rs = requests.post(
                url,
                headers=headers,
                data=encrypted_payload_and_signature.encrypted_payload,
                verify=verify_ssl_certs,
                proxies={"https": proxy_url} if proxy_url else None,
                timeout=(KEEPER_CONNECT_TIMEOUT_SECONDS, KEEPER_READ_TIMEOUT_SECONDS),
            )
        return KSMHttpResponse(rs.status_code, rs.content, rs)

    @staticmethod
    def _throttle_delay(attempt, retry_after=0.0):
        """Retry a throttled call once, then fail fast so callers get a 503."""
        if attempt >= 1:
            raise KeeperThrottleError("Request throttled by Keeper backend")
        return SecretsManager._throttle_delay(attempt, retry_after)


def rate_limit_check(req: func.HttpRequest) -> func.HttpResponse | None:
    """Return a 429 response when the caller exceeds the per-instance rate limit."""
    key = caller_id(req)
    now = time.monotonic()
    cutoff = now - RATE_LIMIT_WINDOW_SECONDS

    with _rate_limit_lock:
        if len(_rate_limit_buckets) > RATE_LIMIT_MAX_BUCKETS:
            for stale in [k for k, b in _rate_limit_buckets.items() if not b or b[-1] <= cutoff]:
                del _rate_limit_buckets[stale]

        bucket = _rate_limit_buckets.setdefault(key, deque())
        while bucket and bucket[0] <= cutoff:
            bucket.popleft()

        if len(bucket) >= RATE_LIMIT_REQUESTS:
            retry_after = max(1, int(RATE_LIMIT_WINDOW_SECONDS - (now - bucket[0]) + 0.9999))
            return error_response(
                RATE_LIMIT_ERROR_MESSAGE,
                HTTPStatus.TOO_MANY_REQUESTS,
                headers={"Retry-After": str(retry_after)},
                retry_after_seconds=retry_after,
            )

        bucket.append(now)
        return None


def get_ksm_client() -> SecretsManager:
    """Return a cached client, rebuilt every KSM_CACHE_TTL_SECONDS to pick up config rotation."""
    global _ksm_client_cache
    now = time.monotonic()
    with _ksm_client_lock:
        if _ksm_client_cache and (now - _ksm_client_cache[0]) < KSM_CACHE_TTL_SECONDS:
            return _ksm_client_cache[1]
        config = get_ksm_config()
        try:
            client = _TimeoutSecretsManager(config=InMemoryKeyValueStorage(config))
        except (ValueError, TypeError, KeeperError) as exc:
            raise ConfigurationError("KSM_CONFIG could not be parsed") from exc
        _ksm_client_cache = (now, client)
        return client


def _folder_type(obj: Any) -> str:
    return FOLDER_TYPE_NSF if getattr(obj, "is_drive", False) else FOLDER_TYPE_CLASSIC


def fetch_folders(client: SecretsManager, include_nsf: bool = True) -> list[Any]:
    """Accessible folders; NSF folders need a full record listing, so they are opt-in."""
    return list(client.get_folders(include_nsf=include_nsf))


def list_all_folders(client: SecretsManager) -> list[Any]:
    """Classic and NSF folders; falls back to classic folders if the NSF listing fails."""
    try:
        return fetch_folders(client, include_nsf=True)
    except KeeperThrottleError:
        raise
    except KeeperError as exc:
        if exc.result_code == ACCESS_DENIED_RESULT_CODE:
            raise
        logger.warning("NSF folder listing failed (%s); returning classic folders.", exc.result_code)
        return fetch_folders(client, include_nsf=False)


def resolve_target_folders(
    client: SecretsManager, folder_uid: str
) -> tuple[list[Any], CreateOptions | None, str]:
    """Resolve a create target, fetching NSF folders only when the UID is not a classic folder."""
    folders = fetch_folders(client, include_nsf=False)
    create_options, folder_type = resolve_create_target(folders, folder_uid)
    if create_options is None:
        folders = fetch_folders(client, include_nsf=True)
        create_options, folder_type = resolve_create_target(folders, folder_uid)
    return folders, create_options, folder_type


def folders_as_dicts(folders: list[Any]) -> list[dict[str, Any]]:
    results = []
    for folder in folders:
        folder_type = _folder_type(folder)
        name = folder.name or ""
        results.append(
            {
                "uid": folder.folder_uid,
                "name": name,
                "display_name": f"{name.strip()} [{FOLDER_TAGS[folder_type]}]",
                "parent_uid": folder.parent_uid or "",
                "folder_type": folder_type,
                "is_nsf": folder_type == FOLDER_TYPE_NSF,
            }
        )
    return results


def resolve_create_target(
    folders: list[Any], folder_uid: str
) -> tuple[CreateOptions | None, str]:
    """Map a folder UID to SDK CreateOptions and its folder type.

    Returns (None, "") when the folder is not accessible. A classic subfolder is
    addressed as (root shared folder, subfolder); an NSF folder is its own target.
    """
    by_uid = {f.folder_uid: f for f in folders}
    target = by_uid.get(folder_uid)
    if target is None:
        return None, ""

    if _folder_type(target) == FOLDER_TYPE_NSF:
        return CreateOptions(folder_uid, None), FOLDER_TYPE_NSF

    root_uid = folder_uid
    seen = {folder_uid}
    parent_uid = target.parent_uid or ""
    while parent_uid:
        if parent_uid in seen or parent_uid not in by_uid:
            return None, ""
        seen.add(parent_uid)
        root_uid = parent_uid
        parent_uid = by_uid[parent_uid].parent_uid or ""

    subfolder_uid = folder_uid if root_uid != folder_uid else None
    return CreateOptions(root_uid, subfolder_uid), FOLDER_TYPE_CLASSIC


def summarize_secret_record(record: Any) -> dict[str, Any]:
    folder_type = _folder_type(record)
    return {
        "uid": record.uid,
        "title": record.title,
        "display_name": f"{(record.title or '').strip()} [{FOLDER_TAGS[folder_type]}]",
        "type": record.type,
        "folder_uid": getattr(record, "folder_uid", "") or "",
        "folder_type": folder_type,
        "is_nsf": folder_type == FOLDER_TYPE_NSF,
    }


def serialize_secret_record(record: Any) -> dict[str, Any]:
    """Flatten every field of any record type into top-level keys."""
    data: dict[str, Any] = getattr(record, "dict", {}) or {}
    folder_type = _folder_type(record)

    result: dict[str, Any] = {
        "uid": record.uid,
        "title": record.title,
        "type": record.type,
        "notes": data.get("notes", ""),
        "folder_uid": getattr(record, "folder_uid", "") or "",
        "inner_folder_uid": getattr(record, "inner_folder_uid", None) or "",
        "folder_type": folder_type,
        "is_nsf": folder_type == FOLDER_TYPE_NSF,
        "is_editable": getattr(record, "is_editable", False),
    }

    for field in data.get("fields", []):
        field_type = field.get("type", "")
        if not field_type:
            continue
        values = field.get("value", [])
        result[field_type] = values[0] if len(values) == 1 else values

    result["custom"] = [
        {
            "type": c.get("type", ""),
            "label": c.get("label", ""),
            "value": c.get("value", []),
        }
        for c in data.get("custom", [])
    ]
    return result


def _map_upstream_error(
    route_name: str, exc: Exception, denied_message: str
) -> func.HttpResponse | None:
    """Translate a known Keeper or network failure into a specific response."""
    if isinstance(exc, KeeperThrottleError):
        logger.warning("%s throttled by Keeper.", route_name)
        return error_response(
            THROTTLED_MESSAGE,
            HTTPStatus.SERVICE_UNAVAILABLE,
            headers={"Retry-After": str(THROTTLE_RETRY_AFTER_SECONDS)},
            retry_after_seconds=THROTTLE_RETRY_AFTER_SECONDS,
        )
    if isinstance(exc, KeeperAccessDenied) or (
        isinstance(exc, KeeperError) and exc.result_code == ACCESS_DENIED_RESULT_CODE
    ):
        logger.warning("%s denied by Keeper: %s", route_name, exc)
        return error_response(denied_message, HTTPStatus.FORBIDDEN)
    if isinstance(exc, requests.Timeout):
        logger.warning("%s timed out calling Keeper.", route_name)
        return error_response(UPSTREAM_TIMEOUT_MESSAGE, HTTPStatus.GATEWAY_TIMEOUT)
    if isinstance(exc, requests.ConnectionError):
        logger.warning("%s could not reach Keeper.", route_name)
        return error_response(UPSTREAM_UNAVAILABLE_MESSAGE, HTTPStatus.BAD_GATEWAY)
    return None


def endpoint(
    route_name: str, failure_message: str, denied_message: str = ACCESS_DENIED_MESSAGE
) -> Callable:
    """Apply the rate limit, then turn Keeper and runtime errors into HTTP responses."""

    def decorator(fn: Callable[..., func.HttpResponse]) -> Callable[..., func.HttpResponse]:
        @functools.wraps(fn)
        def wrapper(req: func.HttpRequest, *args: Any, **kwargs: Any) -> func.HttpResponse:
            limited = rate_limit_check(req)
            if limited is not None:
                return limited
            try:
                return fn(req, *args, **kwargs)
            except ConfigurationError:
                logger.exception("Invalid KSM configuration in %s.", route_name)
                return error_response(CONFIGURATION_ERROR_MESSAGE)
            except Exception as exc:
                mapped = _map_upstream_error(route_name, exc, denied_message)
                if mapped is not None:
                    return mapped
                logger.exception("%s failed.", route_name)
                return error_response(failure_message)

        return wrapper

    return decorator
