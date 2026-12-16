import os
from uuid import uuid4

import httpx
import pytest


@pytest.fixture
def client():
    base = os.environ.get("THEMIS_TEST_API_URL")
    if not base:
        pytest.skip("Set THEMIS_TEST_API_URL to a disposable Themis stack")
    with httpx.Client(base_url=base, timeout=10) as http:
        yield http


def credentials():
    return {"email": f"themis-{uuid4().hex}@example.com", "password": uuid4().hex}


def register(client, account):
    response = client.post("/auth/register", json=account)
    assert response.status_code == 201, response.text
    return {"Authorization": f"Bearer {response.json()['access_token']}"}


def test_health_and_authentication(client):
    assert client.get("/health/live").json() == {"status": "ok"}
    assert client.get("/health/ready").json() == {"status": "ok"}
    assert client.get("/auth/me").status_code == 401
    assert client.get("/auth/me", headers={"Authorization": "Bearer invalid"}).status_code == 401

    account = credentials()
    headers = register(client, account)
    assert client.get("/auth/me", headers=headers).json()["email"] == account["email"]
    assert client.post("/auth/register", json=account).status_code == 409
    assert client.post("/auth/login", json=account).status_code == 200

    wrong_password = {**account, "password": "incorrect password"}
    assert client.post("/auth/login", json=wrong_password).status_code == 401

    invalid = {**account, "password": "tiny-secret"}
    response = client.post("/auth/login", json=invalid)
    assert response.status_code == 422
    assert invalid["password"] not in response.text


def test_workspace_access_is_limited_to_its_owner(client):
    first = register(client, credentials())
    second = register(client, credentials())

    assert client.get("/workspaces").status_code == 401
    first_list = client.get("/workspaces", headers=first).json()
    second_list = client.get("/workspaces", headers=second).json()
    assert len(first_list) == len(second_list) == 1
    workspace = first_list[0]
    assert workspace["id"] != second_list[0]["id"]

    path = f"/workspaces/{workspace['id']}"
    assert client.get(path, headers=first).json() == workspace
    assert client.get(path, headers=second).status_code == 404
