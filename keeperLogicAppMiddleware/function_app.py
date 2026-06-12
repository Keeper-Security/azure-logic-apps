"""Azure Functions middleware for the Keeper Secrets Manager custom connector.

Security invariant: no secret value (login, password, url value, notes body)
is ever passed to `logger`.
Only non-sensitive identifiers (uid, folder_uid, title, record counts) appear
in logs. `logger.exception` is used only inside `except` blocks so that the
traceback comes from the Keeper SDK or Azure Functions runtime, never from a
user-provided payload.
"""

import logging
from http import HTTPStatus

import azure.functions as func
from keeper_secrets_manager_core.dto.dtos import RecordCreate, RecordField

from config import (
    CREATE_SUCCESS_MESSAGE,
    EDITABLE_RECORD_FIELD_TYPES,
    EMPTY_CREATE_RESPONSE_MESSAGE,
    FAILED_TO_CREATE_SECRET,
    FAILED_TO_FETCH_SECRET,
    FAILED_TO_LIST_FOLDERS,
    FAILED_TO_LIST_SECRETS,
    FAILED_TO_UPDATE_SECRET,
    INVALID_FOLDER_UID_MESSAGE,
    RECORD_TYPE_LOGIN,
    SECRET_NOT_FOUND_MESSAGE,
    SECRET_STRING_FIELDS,
)
from http_utils import (
    error_response,
    json_response,
    parse_json_body,
    require_string,
    validate_string_fields,
    validate_uid,
)
from keeper_service import (
    endpoint,
    folders_as_dicts,
    get_ksm_client,
    serialize_secret_record,
    valid_folder_uids,
)

logger = logging.getLogger(__name__)

app = func.FunctionApp(http_auth_level=func.AuthLevel.FUNCTION)


# --- HEALTH CHECK ---
@app.route(route="health", methods=["GET"], auth_level=func.AuthLevel.FUNCTION)
def health(req: func.HttpRequest) -> func.HttpResponse:
    return json_response({"status": "ok"})


# --- 1. LIST ALL SECRETS ---
@app.route(route="secrets", methods=["GET"])
@endpoint("list_secrets", FAILED_TO_LIST_SECRETS, log=logger)
def list_secrets(req: func.HttpRequest) -> func.HttpResponse:
    logger.info("Fetching all secrets.")
    client = get_ksm_client()
    records = client.get_secrets()
    logger.info("Retrieved %d secret(s).", len(records))
    results = [
        {
            "uid": r.uid,
            "title": r.title,
            "type": r.type,
            "folder_uid": r.folder_uid,
        }
        for r in records
    ]
    return json_response(results)


# --- 2. GET SECRET DETAILS ---
@app.route(route="secrets/{uid}", methods=["GET"])
@endpoint("get_secret", FAILED_TO_FETCH_SECRET, log=logger)
def get_secret(req: func.HttpRequest) -> func.HttpResponse:
    uid, err = validate_uid(req.route_params.get("uid"))
    if err:
        return err
    logger.info("Fetching secret %s", uid)
    client = get_ksm_client()
    records = client.get_secrets([uid])

    if not records:
        return error_response(SECRET_NOT_FOUND_MESSAGE, HTTPStatus.NOT_FOUND, uid=uid)

    return json_response(serialize_secret_record(records[0]))


# --- 3. LIST ALL FOLDERS ---
@app.route(route="folders", methods=["GET"])
@endpoint("list_folders", FAILED_TO_LIST_FOLDERS, log=logger)
def list_folders(req: func.HttpRequest) -> func.HttpResponse:
    logger.info("Fetching all folders.")
    client = get_ksm_client()
    results = folders_as_dicts(client)
    logger.info("Retrieved %d folder(s).", len(results))
    return json_response(results)


# --- 4. CREATE SECRET ---
@app.route(route="secrets", methods=["POST"])
@endpoint("create_secret", FAILED_TO_CREATE_SECRET, log=logger)
def create_secret(req: func.HttpRequest) -> func.HttpResponse:
    body, err = parse_json_body(req)
    if err:
        return err

    folder_uid, err = require_string(body, "folder_uid")
    if err:
        return err

    client = get_ksm_client()
    allowed = valid_folder_uids(client)
    if folder_uid not in allowed:
        return error_response(
            INVALID_FOLDER_UID_MESSAGE,
            HTTPStatus.BAD_REQUEST,
            folder_uid=folder_uid,
        )

    title, err = require_string(body, "title")
    if err:
        return err

    field_err = validate_string_fields({
        name: body[name] for name in SECRET_STRING_FIELDS if name in body
    })
    if field_err:
        return field_err

    login = body.get("login", "")
    password = body.get("password", "")
    url = body.get("url", "")
    notes = body.get("notes", "")

    record = RecordCreate(record_type=RECORD_TYPE_LOGIN, title=title)
    record.notes = notes
    record.folder_uid = folder_uid
    record.fields = [
        RecordField(field_type="login", value=[login]),
        RecordField(field_type="password", value=[password]),
        RecordField(field_type="url", value=[url]),
    ]

    logger.info("Creating record '%s' in folder '%s'.", title, folder_uid)
    response = client.create_secret(folder_uid, record)
    if not response:
        logger.error(
            "create_secret returned empty uid for title=%r folder_uid=%s",
            title, folder_uid,
        )
        return error_response(EMPTY_CREATE_RESPONSE_MESSAGE)

    return json_response(
        {
            "message": CREATE_SUCCESS_MESSAGE,
            "title": title,
            "folder_uid": folder_uid,
            "response": str(response),
        },
        HTTPStatus.CREATED,
    )


# --- 5. UPDATE SECRET ---
@app.route(route="secrets/{uid}", methods=["PUT"])
@endpoint("update_secret", FAILED_TO_UPDATE_SECRET, log=logger)
def update_secret(req: func.HttpRequest) -> func.HttpResponse:
    uid, err = validate_uid(req.route_params.get("uid"))
    if err:
        return err
    body, err = parse_json_body(req)
    if err:
        return err
    known = {k: body[k] for k in SECRET_STRING_FIELDS if k in body}
    if not known:
        return error_response(
            "Request body must include at least one of: "
            + ", ".join(SECRET_STRING_FIELDS),
            HTTPStatus.BAD_REQUEST,
        )

    field_err = validate_string_fields(known)
    if field_err:
        return field_err

    client = get_ksm_client()

    records = client.get_secrets([uid])
    if not records:
        return error_response(SECRET_NOT_FOUND_MESSAGE, HTTPStatus.NOT_FOUND, uid=uid)

    record = records[0]

    if "title" in body:
        record.title = body["title"]
    if "notes" in body:
        record.dict["notes"] = body["notes"]

    for field_type in EDITABLE_RECORD_FIELD_TYPES:
        if field_type in body:
            record.field(field_type, value=body[field_type])

    # Rebuild raw_json from dict so save() picks up ALL changes
    # (e.g. notes set via record.dict).
    record._update()
    client.save(record)
    logger.info("Secret %s updated.", uid)

    return json_response({"message": f"Secret {uid} updated successfully"})
