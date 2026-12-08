"""Azure DevOps webhook receiver.

The webhook is only a doorbell: we take the work item ID and nothing else.
Webhook payloads are not signed, so the worker re-reads the ticket through
the read-only MCP server and checks the tag itself.
"""
from __future__ import annotations

import base64
import binascii
import json
import logging
import os
import secrets

from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse
from starlette.concurrency import run_in_threadpool

from app.agent.job_store import enqueue_job
from app.db import get_connection

log = logging.getLogger(__name__)

MAX_BODY_BYTES = 1_000_000
WORK_ITEM_EVENTS = {"workitem.created", "workitem.updated"}

# No /docs or /openapi.json: this endpoint will be reachable from the internet.
app = FastAPI(docs_url=None, redoc_url=None, openapi_url=None)


def _expected_credentials() -> tuple[str, str] | None:
    user = os.environ.get("WEBHOOK_USER", "")
    password = os.environ.get("WEBHOOK_PASSWORD", "")
    if not user or not password:
        return None
    return user, password


def check_basic_auth(header: str | None, expected: tuple[str, str]) -> bool:
    if not header:
        return False
    scheme, _, encoded = header.partition(" ")
    if scheme.lower() != "basic" or not encoded:
        return False
    try:
        decoded = base64.b64decode(encoded.strip(), validate=True).decode("utf-8")
    except (binascii.Error, UnicodeDecodeError):
        return False
    user, sep, password = decoded.partition(":")
    if not sep:
        return False
    # Compare both in constant time, and always both (no short-circuit).
    user_ok = secrets.compare_digest(user.encode(), expected[0].encode())
    pass_ok = secrets.compare_digest(password.encode(), expected[1].encode())
    return user_ok and pass_ok


def _positive_int(value) -> int | None:
    if isinstance(value, bool) or not isinstance(value, int):
        return None
    return value if value > 0 else None


def extract_work_item_id(payload: dict) -> int | None:
    event = payload.get("eventType")
    resource = payload.get("resource")
    if not isinstance(resource, dict):
        return None
    if event == "workitem.created":
        return _positive_int(resource.get("id"))
    if event == "workitem.updated":
        # In an update event, resource.id is the UPDATE number, not the bug.
        found = _positive_int(resource.get("workItemId"))
        if found is None:
            revision = resource.get("revision")
            if isinstance(revision, dict):
                found = _positive_int(revision.get("id"))
        return found
    return None


def enqueue(bug_id: int) -> int | None:
    """Save a job for this bug. None if the bug already has one."""
    with get_connection() as conn:
        return enqueue_job(conn, bug_id, source="webhook")


def _ignored(reason: str) -> JSONResponse:
    return JSONResponse({"status": "ignored", "reason": reason}, status_code=200)


def _error(reason: str, status: int, headers: dict | None = None) -> JSONResponse:
    return JSONResponse({"status": "error", "reason": reason}, status_code=status, headers=headers)


@app.post("/hooks/azure-devops")
async def azure_devops_hook(request: Request) -> JSONResponse:
    expected = _expected_credentials()
    if expected is None:
        log.error("WEBHOOK_USER / WEBHOOK_PASSWORD not set; refusing all requests")
        return _error("not configured", 503)

    if not check_basic_auth(request.headers.get("authorization"), expected):
        return _error("unauthorized", 401, {"WWW-Authenticate": "Basic"})

    body = await request.body()
    if len(body) > MAX_BODY_BYTES:
        return _error("too large", 413)
    try:
        payload = json.loads(body)
    except (ValueError, RecursionError):
        return _error("bad json", 400)
    if not isinstance(payload, dict):
        return _error("bad json", 400)

    event = payload.get("eventType")
    if not isinstance(event, str) or event not in WORK_ITEM_EVENTS:
        return _ignored("event type")

    bug_id = extract_work_item_id(payload)
    if bug_id is None:
        return _ignored("no work item id")

    try:
        job_id = await run_in_threadpool(enqueue, bug_id)
    except Exception as error:  # database down: a 503 makes Azure DevOps retry
        log.error("webhook could not queue work item %d: %s", bug_id, type(error).__name__)
        return _error("queue unavailable", 503)

    # Log only the event type and the IDs: payloads contain names and emails.
    if job_id is None:
        log.info("webhook duplicate: %s for work item %d already has a job", event, bug_id)
        return JSONResponse({"status": "duplicate", "bug_id": bug_id}, status_code=200)
    log.info("webhook queued: %s for work item %d as job %d", event, bug_id, job_id)
    return JSONResponse({"status": "queued", "bug_id": bug_id, "job_id": job_id}, status_code=200)