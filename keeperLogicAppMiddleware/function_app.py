"""Azure Functions middleware for the Keeper Secrets Manager custom connector."""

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
    NOT_EDITABLE_MESSAGE,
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
    list_all_folders,
    resolve_target_folders,
    serialize_secret_record,
    summarize_secret_record,
)

logger = logging.getLogger(__name__)

app = func.FunctionApp(http_auth_level=func.AuthLevel.FUNCTION)


@app.route(route="health", methods=["GET"])
def health(req: func.HttpRequest) -> func.HttpResponse:
    return json_response({"status": "ok"})


@app.route(route="secrets", methods=["GET"])
@endpoint("list_secrets", FAILED_TO_LIST_SECRETS)
def list_secrets(req: func.HttpRequest) -> func.HttpResponse:
    records = get_ksm_client().get_secrets()
    return json_response([summarize_secret_record(r) for r in records])


@app.route(route="secrets/{uid}", methods=["GET"])
@endpoint("get_secret", FAILED_TO_FETCH_SECRET)
def get_secret(req: func.HttpRequest) -> func.HttpResponse:
    uid, err = validate_uid(req.route_params.get("uid"))
    if err:
        return err

    records = get_ksm_client().get_secrets([uid])
    if not records:
        return error_response(SECRET_NOT_FOUND_MESSAGE, HTTPStatus.NOT_FOUND, uid=uid)
    return json_response(serialize_secret_record(records[0]))


@app.route(route="folders", methods=["GET"])
@endpoint("list_folders", FAILED_TO_LIST_FOLDERS)
def list_folders(req: func.HttpRequest) -> func.HttpResponse:
    return json_response(folders_as_dicts(list_all_folders(get_ksm_client())))


@app.route(route="secrets", methods=["POST"])
@endpoint("create_secret", FAILED_TO_CREATE_SECRET, denied_message=NOT_EDITABLE_MESSAGE)
def create_secret(req: func.HttpRequest) -> func.HttpResponse:
    body, err = parse_json_body(req)
    if err:
        return err
    folder_uid, err = require_string(body, "folder_uid")
    if err:
        return err
    title, err = require_string(body, "title")
    if err:
        return err
    err = validate_string_fields({n: body[n] for n in SECRET_STRING_FIELDS if n in body})
    if err:
        return err

    client = get_ksm_client()
    folders, create_options, folder_type = resolve_target_folders(client, folder_uid)
    if create_options is None:
        return error_response(
            INVALID_FOLDER_UID_MESSAGE, HTTPStatus.BAD_REQUEST, folder_uid=folder_uid
        )

    record = RecordCreate(record_type=RECORD_TYPE_LOGIN, title=title)
    record.notes = body.get("notes") or ""
    record.folder_uid = folder_uid
    record.fields = [
        RecordField(field_type=name, value=[body.get(name) or ""])
        for name in EDITABLE_RECORD_FIELD_TYPES
    ]

    new_uid = client.create_secret_with_options(create_options, record, folders)
    if not new_uid:
        logger.error("Keeper returned no UID creating a record in folder %s.", folder_uid)
        return error_response(EMPTY_CREATE_RESPONSE_MESSAGE)

    return json_response(
        {
            "message": CREATE_SUCCESS_MESSAGE,
            "title": title,
            "folder_uid": folder_uid,
            "folder_type": folder_type,
            "response": str(new_uid),
        },
        HTTPStatus.CREATED,
    )


@app.route(route="secrets/{uid}", methods=["PUT"])
@endpoint("update_secret", FAILED_TO_UPDATE_SECRET, denied_message=NOT_EDITABLE_MESSAGE)
def update_secret(req: func.HttpRequest) -> func.HttpResponse:
    uid, err = validate_uid(req.route_params.get("uid"))
    if err:
        return err
    body, err = parse_json_body(req)
    if err:
        return err

    changes = {n: body[n] for n in SECRET_STRING_FIELDS if body.get(n) is not None}
    if not changes:
        return error_response(
            "Request body must include at least one of: " + ", ".join(SECRET_STRING_FIELDS),
            HTTPStatus.BAD_REQUEST,
        )
    if "title" in changes:
        changes["title"], err = require_string(changes, "title")
        if err:
            return err
    err = validate_string_fields(changes)
    if err:
        return err

    client = get_ksm_client()
    records = client.get_secrets([uid])
    if not records:
        return error_response(SECRET_NOT_FOUND_MESSAGE, HTTPStatus.NOT_FOUND, uid=uid)

    record = records[0]
    if record.is_editable is False:
        return error_response(NOT_EDITABLE_MESSAGE, HTTPStatus.FORBIDDEN, uid=uid)

    present = {f.get("type") for f in record.dict.get("fields", [])}
    missing = [t for t in EDITABLE_RECORD_FIELD_TYPES if t in changes and t not in present]
    if missing:
        return error_response(
            "Record has no field: " + ", ".join(missing), HTTPStatus.BAD_REQUEST, uid=uid
        )

    if "title" in changes:
        record.title = changes["title"]
    if "notes" in changes:
        record.dict["notes"] = changes["notes"]
    for field_type in EDITABLE_RECORD_FIELD_TYPES:
        if field_type in changes:
            record.field(field_type, value=changes[field_type])

    record._update()
    client.save(record)
    return json_response({"message": f"Secret {uid} updated successfully"})
