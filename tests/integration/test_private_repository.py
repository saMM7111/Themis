import json
import os
from hmac import digest
from uuid import UUID, uuid4

import httpx
import pytest
from sqlalchemy.orm import Session

from app import github_app, import_worker, index_worker
from app.auth import passwords
from app.db import get_engine
from app.github_source import ArchiveContents, ImportedFile
from app.models import User, Workspace


def create_account(client):
    created = client.post("/auth/register", json={
        "email": f"{uuid4().hex}@example.com", "password": uuid4().hex,
    })
    created.raise_for_status()
    return {"Authorization": f"Bearer {created.json()['access_token']}"}


def send_event(client, secret, event, payload):
    body = json.dumps(payload).encode()
    return client.post("/webhooks/github", content=body, headers={
        "X-GitHub-Delivery": str(uuid4()),
        "X-GitHub-Event": event,
        "X-Hub-Signature-256": "sha256=" + digest(secret.encode(), body, "sha256").hex(),
    })


def test_private_binding_and_revocation_cover_preexisting_derived_data(monkeypatch):
    base = os.environ.get("THEMIS_TEST_INTERNAL_API_URL")
    workspace = os.environ.get("THEMIS_TEST_PRIVATE_WORKSPACE")
    secret = os.environ.get("THEMIS_TEST_WEBHOOK_SECRET")
    if not (base and workspace and secret):
        pytest.skip("Configure the dedicated GitHub App API fixture")
    workspace_id = UUID(workspace)
    binding = github_app.workspace_binding(workspace_id, "example/private-repo")
    assert binding
    email, password = f"{uuid4().hex}@example.com", uuid4().hex
    with Session(get_engine()) as database, database.begin():
        user = User(email=email, password_hash=passwords.hash(password))
        database.add(user)
        database.flush()
        database.add(Workspace(id=workspace_id, owner_id=user.id, name="Private tests"))

    source = "def private_rule():\n    return True\n"
    commit = "a" * 40

    def mock_token(_client, scoped_binding):
        assert scoped_binding == binding
        return {"Authorization": "Bearer fixture"}

    monkeypatch.setattr(import_worker, "installation_headers", mock_token)
    monkeypatch.setattr(import_worker, "repository_metadata", lambda *_: {"default_branch": "main"})
    monkeypatch.setattr(import_worker, "resolve_commit", lambda *_, **__: ("main", commit))
    monkeypatch.setattr(import_worker, "private_archive", lambda *_: ArchiveContents(
        [ImportedFile("app.py", "Python", "b" * 64, 2, len(source), source)], size_bytes=len(source),
    ))
    def fail_if_public(*_):
        pytest.fail("The private repository used the public download path")

    monkeypatch.setattr(import_worker, "fetch_archive", fail_if_public)

    with httpx.Client(base_url=base, timeout=10) as client, httpx.Client() as github:
        signed_in = client.post("/auth/login", json={"email": email, "password": password})
        signed_in.raise_for_status()
        owner = {"Authorization": f"Bearer {signed_in.json()['access_token']}"}
        outsider = create_account(client)
        own_list = f"/workspaces/{workspace}/repositories"
        requested = {"repository": "example/private-repo"}
        assert client.post(own_list, json=requested, headers=outsider).status_code == 404
        created = client.post(own_list, json=requested, headers=owner)
        assert created.status_code == 202, created.text
        listing = created.json()
        assert listing["private"] and not listing["access_blocked"]
        repo, job_id = listing["id"], listing["job"]["id"]
        root = f"/repositories/{repo}"
        claim = import_worker.claim_next()
        assert str(claim.job_id) == job_id
        import_worker.run_import(github, claim)
        assert index_worker.index_next()
        assert client.get(f"/jobs/{job_id}", headers=owner).json()["status"] == "completed"
        snapshots = client.get(f"{root}/snapshots", headers=owner).json()
        snapshot = snapshots[0]["id"]
        assert client.get(f"{root}/files", params={"path": "app.py"}, headers=owner).json()["content"] == source
        assert client.get(f"{root}/files", params={"path": "app.py"}, headers=outsider).status_code == 404

        conversation = client.post("/conversations", json={
            "repository_id": repo, "snapshot_id": snapshot,
        }, headers=owner).json()["id"]
        messages = f"/conversations/{conversation}/messages"
        answered = client.post(messages, json={"request_id": str(uuid4()), "text": "Where is private_rule?"},
                               headers=owner).json()["answer"]
        assert answered["mode"] == "source" and answered["claims"]
        guide = client.post(f"{root}/documents", json={
            "request_id": str(uuid4()), "snapshot_id": snapshot, "audience": "developer",
        }, headers=owner).json()
        assert guide["model"] == "source-excerpts"

        other_workspace = client.get("/workspaces", headers=outsider).json()[0]["id"]
        denied = client.post(f"/workspaces/{other_workspace}/repositories", json=requested, headers=outsider)
        assert denied.is_success and not denied.json()["private"]
        assert denied.json()["id"] != repo

        push = {"ref": "refs/heads/main", "installation": {"id": binding.installation_id},
                "repository": {"id": binding.repository_id, "full_name": binding.repository,
                               "private": True, "default_branch": "main"}}
        assert send_event(client, secret, "push", push).json()["queued"] == 1
        removed = send_event(client, secret, "installation_repositories", {
            "action": "removed", "installation": {"id": binding.installation_id},
            "repositories_removed": [{"id": binding.repository_id}],
        })
        assert removed.status_code == 202, removed.text
        assert send_event(client, secret, "push", push).json()["queued"] == 0

        blocked = client.get(own_list, headers=owner).json()[0]
        assert blocked["access_blocked"] and blocked["job"] is None and blocked["active_snapshot"] is None
        for path in (f"/jobs/{job_id}", f"{root}/snapshots", f"{root}/tree", messages,
                     f"/documents/{guide['id']}", f"/documents/{guide['id']}/export"):
            assert client.get(path, headers=owner).status_code == 404, path
        assert client.post("/search", json={"repository_id": repo, "query": "private_rule"},
                           headers=owner).status_code == 404

        assert client.delete(root, headers=owner).status_code == 204
        retried = client.post(own_list, json=requested, headers=owner).json()
        assert retried["access_blocked"] and retried["job"] is None
        assert client.delete(f"/repositories/{retried['id']}", headers=owner).status_code == 204
        assert client.delete(f"/repositories/{denied.json()['id']}", headers=outsider).status_code == 204
