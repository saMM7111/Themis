import os
from time import monotonic, sleep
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
    assert client.get("/health/startup").json() == {"status": "ok", "probe": "startup"}
    assert client.get("/health/live").json() == {"status": "ok", "probe": "liveness"}
    assert client.get("/health/ready").json() == {
        "status": "ok", "probe": "readiness", "checks": {"database": "ok"},
    }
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
    scrape = client.get("/metrics")
    assert scrape.is_success
    assert 'application_build_info{commit=' in scrape.text
    assert 'http_server_requests_total{method="GET",route="/auth/me",status_code="401"}' in scrape.text
    assert 'route="/health/ready"' not in scrape.text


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


def wait_for_import(client, headers, job_id, expected_status="completed"):
    deadline = monotonic() + 40
    while monotonic() < deadline:
        response = client.get(f"/jobs/{job_id}", headers=headers)
        assert response.is_success, response.text
        job = response.json()
        if job["status"] in {"completed", "failed"}:
            assert job["status"] == expected_status, job
            return job
        sleep(0.5)
    pytest.fail("Import did not finish")


@pytest.mark.skipif(
    not os.environ.get("THEMIS_TEST_GITHUB"), reason="Set THEMIS_TEST_GITHUB=1 for a live public import"
)
def test_public_repository_import_is_immutable_and_owner_scoped(client):
    owner = register(client, credentials())
    outsider = register(client, credentials())
    workspace = client.get("/workspaces", headers=owner).json()[0]["id"]
    root = f"/workspaces/{workspace}/repositories"
    github = {"repository": "https://github.com/pallets/itsdangerous"}

    assert client.post(root, json=github, headers=outsider).status_code == 404
    first = client.post(root, json=github, headers=owner)
    assert first.status_code == 202, first.text
    repository = first.json()
    repeat = client.post(root, json={"repository": "pallets/ItsDangerous"}, headers=owner)
    assert repeat.json()["job"]["id"] == repository["job"]["id"]
    path = f"/repositories/{repository['id']}"
    job = wait_for_import(client, owner, repository["job"]["id"])
    assert client.get(f"/jobs/{job['id']}", headers=outsider).status_code == 404

    snapshots = client.get(f"{path}/snapshots", headers=owner).json()
    assert len(snapshots) == 1
    assert snapshots[0]["commit_sha"] == job["commit_sha"]
    snapshot_id = snapshots[0]["id"]
    params = {"snapshot_id": snapshot_id, "path": "src/itsdangerous/signer.py"}
    assert client.get(f"{path}/files", params=params, headers=outsider).status_code == 404
    source = client.get(f"{path}/files", params=params, headers=owner)
    assert source.is_success, source.text
    assert "class Signer" in source.json()["content"]
    assert client.get(f"{path}/tree", headers=owner).json()
    inventory = client.get(f"{path}/overview", headers=owner)
    assert inventory.is_success, inventory.text
    assert inventory.json()["snapshot"]["id"] == snapshot_id
    assert "pyproject.toml" in inventory.json()["manifests"]
    query = {
        "repository_id": repository["id"], "snapshot_id": snapshot_id, "query": "Signer", "mode": "lexical"
    }
    assert client.post("/search", json=query, headers=outsider).status_code == 404
    deadline = monotonic() + 30
    while (search := client.post("/search", json=query, headers=owner)).status_code == 409:
        assert monotonic() < deadline, "Snapshot did not become searchable"
        sleep(0.5)
    assert search.is_success, search.text
    result = search.json()
    assert result["commit_sha"] == job["commit_sha"]
    hit = next(hit for hit in result["hits"] if hit["symbol"] == "Signer")
    assert hit["path"] == params["path"]
    original = source.json()["content"].split("\n")
    assert hit["content"] == "\n".join(original[hit["start_line"] - 1:hit["end_line"]])

    conversation_input = {
        "repository_id": repository["id"], "snapshot_id": snapshot_id, "request_id": str(uuid4()),
    }
    conversation = client.post("/conversations", json=conversation_input, headers=owner)
    assert conversation.status_code == 201, conversation.text
    conversation_id = conversation.json()["id"]
    assert client.post("/conversations", json=conversation_input, headers=owner).json()["id"] == conversation_id
    messages = f"/conversations/{conversation_id}/messages"
    question = {"request_id": str(uuid4()), "text": "Where is Signer?"}
    assert client.post(messages, json=question, headers=outsider).status_code == 404
    answer = client.post(messages, json=question, headers=owner)
    assert answer.is_success, answer.text
    assert answer.json()["answer"]["claims"]
    first_citation = answer.json()["answer"]["claims"][0]["citation"]
    assert first_citation["commit_sha"] == job["commit_sha"]
    assert first_citation["path"] == params["path"]
    assert client.post(messages, json=question, headers=owner).json()["id"] == answer.json()["id"]
    assert client.post(messages, json={**question, "text": "Different question"}, headers=owner).status_code == 409
    unsupported = client.post(messages, json={
        "request_id": str(uuid4()), "text": "Which Slack channel gets an outage notification?",
    }, headers=owner)
    assert unsupported.json()["answer"]["claims"] == []
    assert len(client.get(messages, headers=owner).json()) == 2

    docs = f"{path}/documents"
    guides = {}
    for audience in ("developer", "product", "lead"):
        body = {"snapshot_id": snapshot_id, "request_id": str(uuid4()), "audience": audience}
        response = client.post(docs, json=body, headers=owner)
        assert response.status_code == 202, response.text
        guide_id = response.json()["id"]
        assert client.post(docs, json=body, headers=owner).json()["id"] == guide_id
        guide_path = f"/documents/{guide_id}"
        assert client.get(guide_path, headers=outsider).status_code == 404
        deadline = monotonic() + 35
        while True:
            guide = client.get(guide_path, headers=owner).json()
            if guide["status"] in {"failed", "completed"}:
                assert guide["status"] == "completed", guide
                break
            assert monotonic() < deadline, guide
            sleep(0.5)
        guides[audience] = [part["title"] for part in guide["sections"]]
        assert any(part["claims"] for part in guide["sections"])
        assert guide["commit_sha"] == job["commit_sha"]
        assert guide["freshness"]["status"] == "current"
        assert guide["freshness"]["latest_snapshot_id"] == snapshot_id
        exported = client.get(f"{guide_path}/export", headers=owner)
        assert exported.is_success, exported.text
        assert exported.headers["content-type"].startswith("text/markdown")
        assert guide["index_generation_id"] in exported.text
        assert f"/blob/{job['commit_sha']}/" in exported.text
        assert client.get(f"{guide_path}/export", headers=outsider).status_code == 404
    assert len({tuple(titles) for titles in guides.values()}) == 3
    history = client.get(docs, params={"include_history": "true"}, headers=owner)
    assert history.is_success, history.text
    assert {item["audience"] for item in history.json()} == guides.keys()

    if os.environ.get("THEMIS_TEST_EMBEDDINGS"):
        deadline = monotonic() + 150
        while True:
            response = client.post("/search", json={**query, "mode": "hybrid"}, headers=owner)
            assert response.is_success, response.text
            hybrid = response.json()
            if hybrid["mode"] == "hybrid":
                break
            assert monotonic() < deadline, "Snapshot embeddings did not finish"
            sleep(2)
        assert hybrid["snapshot_id"] == snapshot_id
        assert any(hit["path"] == params["path"] and hit["symbol"] == "Signer" for hit in hybrid["hits"])

    refresh = client.post(f"{path}/index", headers=owner)
    assert refresh.status_code == 202, refresh.text
    updated = wait_for_import(client, owner, refresh.json()["id"])
    if updated["commit_sha"] == job["commit_sha"]:
        assert client.get(f"{path}/snapshots", headers=owner).json() == snapshots

    invalid = client.post(root, json={**github, "branch": "themis-nonexistent-branch"}, headers=owner)
    failed = wait_for_import(client, owner, invalid.json()["job"]["id"], expected_status="failed")
    assert failed["error"]
    assert client.get(f"{path}/files", params=params, headers=owner).is_success
