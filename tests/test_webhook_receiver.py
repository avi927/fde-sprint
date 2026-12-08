import base64

import pytest
from fastapi.testclient import TestClient

from app.webhook.receiver import app, check_basic_auth, extract_work_item_id

USER = "hook-user-test"
PASSWORD = "hook-pass-SENTINEL333"
URL = "/hooks/azure-devops"


def _auth(user=USER, password=PASSWORD):
    token = base64.b64encode(f"{user}:{password}".encode()).decode()
    return {"Authorization": f"Basic {token}"}


@pytest.fixture
def client(monkeypatch):
    monkeypatch.setenv("WEBHOOK_USER", USER)
    monkeypatch.setenv("WEBHOOK_PASSWORD", PASSWORD)
    return TestClient(app)


def _created(work_item_id=14137):
    return {"eventType": "workitem.created",
            "resource": {"id": work_item_id, "rev": 1,
                         "fields": {"System.WorkItemType": "Bug"}}}


def _updated(work_item_id=14137, update_id=7):
    return {"eventType": "workitem.updated",
            "resource": {"id": update_id, "workItemId": work_item_id, "rev": 3,
                         "fields": {"System.Tags": {"oldValue": "", "newValue": "agent-ready"}},
                         "revision": {"id": work_item_id, "rev": 3, "fields": {}}}}


def test_created_event_is_accepted(client):
    r = client.post(URL, json=_created(), headers=_auth())
    assert r.status_code == 200
    assert r.json() == {"status": "accepted", "bug_id": 14137}


def test_updated_event_uses_work_item_id_not_update_id(client):
    r = client.post(URL, json=_updated(work_item_id=14137, update_id=7), headers=_auth())
    assert r.json() == {"status": "accepted", "bug_id": 14137}


def test_updated_event_falls_back_to_revision_id():
    payload = _updated()
    del payload["resource"]["workItemId"]
    assert extract_work_item_id(payload) == 14137


def test_updated_event_without_any_work_item_id_is_ignored(client):
    payload = {"eventType": "workitem.updated", "resource": {"id": 7}}
    r = client.post(URL, json=payload, headers=_auth())
    assert r.json() == {"status": "ignored", "reason": "no work item id"}


@pytest.mark.parametrize("headers", [
    {},
    _auth(password="wrong"),
    _auth(user="wrong"),
    {"Authorization": "Bearer abc"},
    {"Authorization": "Basic !!!notbase64"},
])
def test_bad_credentials_are_refused(client, headers):
    r = client.post(URL, json=_created(), headers=headers)
    assert r.status_code == 401


def test_refuses_everything_when_not_configured(monkeypatch):
    monkeypatch.delenv("WEBHOOK_USER", raising=False)
    monkeypatch.delenv("WEBHOOK_PASSWORD", raising=False)
    r = TestClient(app).post(URL, json=_created(), headers=_auth())
    assert r.status_code == 503


def test_other_event_types_are_ignored(client):
    r = client.post(URL, json={"eventType": "git.push", "resource": {}}, headers=_auth())
    assert r.json() == {"status": "ignored", "reason": "event type"}


@pytest.mark.parametrize("bad_id", [0, -1, "14137", True, None, 3.5])
def test_only_positive_integer_ids_are_accepted(bad_id):
    assert extract_work_item_id(_created(work_item_id=bad_id)) is None


def test_bad_json_is_rejected(client):
    headers = {**_auth(), "Content-Type": "application/json"}
    r = client.post(URL, content=b"{not json", headers=headers)
    assert r.status_code == 400


def test_non_object_json_and_odd_event_type(client):
    assert client.post(URL, json=[1, 2], headers=_auth()).status_code == 400
    r = client.post(URL, json={"eventType": ["workitem.created"]}, headers=_auth())
    assert r.json() == {"status": "ignored", "reason": "event type"}


def test_oversized_body_is_rejected(client):
    big = b'{"eventType": "' + b"x" * 1_100_000 + b'"}'
    headers = {**_auth(), "Content-Type": "application/json"}
    r = client.post(URL, content=big, headers=headers)
    assert r.status_code == 413


def test_check_basic_auth_handles_password_with_colon():
    header = _auth(password="a:b:c")["Authorization"]
    assert check_basic_auth(header, (USER, "a:b:c"))