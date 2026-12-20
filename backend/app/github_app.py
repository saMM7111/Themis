import re
from tempfile import TemporaryFile
from time import time
from uuid import UUID

import httpx
import jwt
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.config import GitHubBinding, get_settings
from app.github_source import ArchiveContents, ImportErrorDetail, MAX_ARCHIVE, download, github_json, read_archive
from app.models import GitHubRevocation, Repository

API = "https://api.github.com"
TOKEN = re.compile(r"[A-Za-z0-9_.-]{1,4096}")


def workspace_binding(workspace_id: UUID, slug: str) -> GitHubBinding | None:
    return next((item for item in get_settings().themis_github_bindings
                 if item.workspace_id == workspace_id and item.repository == slug), None)


def repository_accessible(database: Session, repository: Repository | None) -> bool:
    if repository is None:
        return False
    if repository.github_installation_id is None:
        return True
    binding = workspace_binding(repository.workspace_id, repository.slug)
    if (not binding or binding.installation_id != repository.github_installation_id
            or binding.repository_id != repository.github_repository_id):
        return False
    return not database.scalar(select(GitHubRevocation.installation_id).where(
        GitHubRevocation.installation_id == binding.installation_id,
        GitHubRevocation.repository_id.in_((0, binding.repository_id)),
    ).limit(1))


def app_jwt() -> str:
    settings = get_settings()
    if not settings.themis_github_app_issuer or not settings.themis_github_app_key_file:
        raise ImportErrorDetail("GitHub App authentication requires an issuer and private key file")
    now = int(time())
    try:
        return jwt.encode(
            {"iss": settings.themis_github_app_issuer, "iat": now - 60, "exp": now + 5 * 60},
            settings.themis_github_app_key_file.read_bytes(), algorithm="RS256",
        )
    except (OSError, jwt.PyJWTError, ValueError, TypeError):
        raise ImportErrorDetail("GitHub App authentication could not load the configured private key") from None


def installation_headers(client: httpx.Client, binding: GitHubBinding) -> dict[str, str]:
    headers = {"Accept": "application/vnd.github+json", "X-GitHub-Api-Version": "2026-03-10"}
    try:
        response = client.post(
            f"{API}/app/installations/{binding.installation_id}/access_tokens",
            headers={**headers, "Authorization": f"Bearer {app_jwt()}"},
            json={"repository_ids": [binding.repository_id], "permissions": {"contents": "read"}},
            follow_redirects=False,
        )
        if response.status_code != 201:
            raise ImportErrorDetail("GitHub did not grant access to the configured repository")
        token = response.json()["token"]
        if not isinstance(token, str) or not TOKEN.fullmatch(token):
            raise ValueError
    except (httpx.HTTPError, KeyError, TypeError, ValueError):
        raise ImportErrorDetail("Could not obtain scoped GitHub App access") from None
    return {**headers, "Authorization": f"Bearer {token}"}


def repository_metadata(client: httpx.Client, binding: GitHubBinding, headers: dict[str, str]) -> dict:
    metadata = github_json(client, f"/repos/{binding.repository}", headers=headers)
    if metadata.get("id") != binding.repository_id:
        raise ImportErrorDetail("GitHub repository does not match its configured installation binding")
    return metadata


def private_archive(
    client: httpx.Client, slug: str, commit: str, headers: dict[str, str],
) -> ArchiveContents:
    try:
        with client.stream("GET", f"{API}/repos/{slug}/tarball/{commit}",
                           headers=headers, follow_redirects=False) as response:
            if response.status_code != 302:
                raise ImportErrorDetail("GitHub did not return a private archive for the selected commit")
            target = httpx.URL(response.headers.get("Location", ""))
    except (httpx.HTTPError, httpx.InvalidURL):
        raise ImportErrorDetail("Could not open the private GitHub archive") from None

    paths = {f"/{slug}/legacy.tar.gz/{commit}", f"/{slug}/tar.gz/{commit}"}
    if (target.scheme != "https" or target.host != "codeload.github.com" or target.userinfo
            or target.port not in {None, 443} or target.path.lower() not in paths):
        raise ImportErrorDetail("GitHub returned an unexpected archive location")

    with TemporaryFile() as archive:
        download(client, str(target), archive, MAX_ARCHIVE)
        return read_archive(archive)
