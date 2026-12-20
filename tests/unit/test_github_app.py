import gzip
import io
import json
import tarfile
from uuid import uuid4

import httpx
import jwt
import pytest
from cryptography.hazmat.primitives.asymmetric import rsa
from cryptography.hazmat.primitives.serialization import Encoding, NoEncryption, PrivateFormat

from app import github_app
from app.config import GitHubBinding, Settings
from app.github_source import ImportErrorDetail, resolve_commit


@pytest.fixture
def binding():
    return GitHubBinding(
        workspace_id=uuid4(), repository="Owner/Private", installation_id=10, repository_id=42,
    )


def test_installation_token_is_scoped_and_archive_download_does_not_forward_it(tmp_path, monkeypatch, binding):
    key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    key_file = tmp_path / "fixture.pem"
    key_file.write_bytes(key.private_bytes(Encoding.PEM, PrivateFormat.PKCS8, NoEncryption()))
    monkeypatch.setattr(github_app, "get_settings", lambda: Settings(
        database_url="postgresql+psycopg://localhost/themis", auth_secret="a" * 32,
        themis_github_app_issuer="fixture-client-id", themis_github_app_key_file=key_file,
    ))
    commit = "a" * 40
    archive = io.BytesIO()
    source = b"def private_function():\n    return True\n"
    with tarfile.open(fileobj=archive, mode="w:") as tar:
        entry = tarfile.TarInfo("repo-root/private.py")
        entry.size = len(source)
        tar.addfile(entry, io.BytesIO(source))

    def github(request):
        auth = request.headers.get("Authorization")
        if request.url.path.endswith("/access_tokens"):
            claims = jwt.decode(auth.removeprefix("Bearer "), key.public_key(), algorithms=["RS256"])
            assert claims["iss"] == "fixture-client-id"
            assert claims["exp"] - claims["iat"] <= 600
            assert request.url.path == "/app/installations/10/access_tokens"
            assert json.loads(request.content) == {"repository_ids": [42], "permissions": {"contents": "read"}}
            return httpx.Response(201, json={"token": "fixture.token"})
        if request.url.host == "api.github.com":
            assert auth == "Bearer fixture.token"
            if request.url.path == "/repos/owner/private":
                payload = {"id": 42, "default_branch": "main"}
            elif request.url.path.endswith("/git/ref/heads/main"):
                payload = {"object": {"type": "commit", "sha": commit}}
            else:
                assert request.url.path == f"/repos/owner/private/tarball/{commit}"
                return httpx.Response(302, headers={
                    "Location": f"https://codeload.github.com/Owner/Private/legacy.tar.gz/{commit}?token=fixture"
                })
            return httpx.Response(200, stream=httpx.ByteStream(json.dumps(payload).encode()))
        assert request.url.host == "codeload.github.com"
        assert auth is None
        return httpx.Response(200, stream=httpx.ByteStream(gzip.compress(archive.getvalue())))

    with httpx.Client(transport=httpx.MockTransport(github), follow_redirects=True) as client:
        headers = github_app.installation_headers(client, binding)
        metadata = github_app.repository_metadata(client, binding, headers)
        assert resolve_commit(client, binding.repository, "", headers=headers, repository=metadata) == ("main", commit)
        files = github_app.private_archive(client, binding.repository, commit, headers).files
        assert files[0].content == source.decode()


@pytest.mark.parametrize("location", [
    "https://example.com/owner/private/tar.gz/" + "a" * 40,
    "https://codeload.github.com/other/private/tar.gz/" + "a" * 40,
    "https://codeload.github.com/owner/private/tar.gz/" + "b" * 40,
])
def test_private_archive_rejects_unexpected_destination(location):
    def github(request):
        assert request.url.host == "api.github.com"
        return httpx.Response(302, headers={"Location": location})

    with httpx.Client(transport=httpx.MockTransport(github), follow_redirects=True) as client:
        with pytest.raises(ImportErrorDetail, match="unexpected archive location"):
            github_app.private_archive(client, "owner/private", "a" * 40, {"Authorization": "Bearer fixture"})
