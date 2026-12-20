import json
import re
from dataclasses import dataclass
from hmac import compare_digest, digest
from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Request
from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert

from app.config import get_settings
from app.db import Database
from app.github_app import repository_accessible
from app.github_source import branch_name, repository_slug
from app.models import GitHubRevocation, ImportJob, Repository, WebhookEvent

router = APIRouter(tags=["webhooks"])
MAX_DELIVERY_BYTES = 1_000_000
SIGNATURE = re.compile(r"sha256=[a-f0-9]{64}")


@dataclass(frozen=True)
class Delivery:
    identity: UUID
    event: str
    slug: str | None = None
    branch: str | None = None
    default_branch: str | None = None
    installation_id: int | None = None
    repository_id: int | None = None
    revoked_ids: tuple[int, ...] = ()


def github_id(value: object) -> int:
    if type(value) is not int or not 0 < value < 2**63:
        raise ValueError
    return value


def parse_delivery(identity: UUID, event: str, payload: dict) -> Delivery:
    action = payload.get("action")
    if event == "installation" and action in ("deleted", "suspend"):
        return Delivery(identity, event, installation_id=github_id(payload["installation"]["id"]),
                        revoked_ids=(0,))
    if event == "installation_repositories" and action == "removed":
        revoked = tuple(sorted({github_id(repo["id"]) for repo in payload["repositories_removed"]}))
        return Delivery(identity, event, installation_id=github_id(payload["installation"]["id"]),
                        revoked_ids=revoked)
    if event != "push":
        return Delivery(identity, event)

    reference = payload["ref"]
    repository = payload["repository"]
    if not isinstance(reference, str) or not isinstance(repository, dict):
        raise ValueError
    if payload.get("deleted") or not reference.startswith("refs/heads/"):
        return Delivery(identity, event)
    slug = repository_slug(repository["full_name"])
    branch = branch_name(reference.removeprefix("refs/heads/"))
    default = branch_name(repository["default_branch"])
    if not branch or not default:
        raise ValueError
    if repository.get("private") is False:
        return Delivery(identity, event, slug, branch, default)
    if repository.get("private") is True and "installation" in payload:
        return Delivery(
            identity, event, slug, branch, default,
            installation_id=github_id(payload["installation"]["id"]),
            repository_id=github_id(repository["id"]),
        )
    return Delivery(identity, event)


async def verified_delivery(request: Request) -> Delivery:
    secret = get_settings().themis_github_webhook_secret
    if secret is None:
        raise HTTPException(404, "GitHub webhooks are disabled")
    signature = request.headers.get("x-hub-signature-256", "")
    if not SIGNATURE.fullmatch(signature):
        raise HTTPException(401, "Invalid GitHub webhook signature")

    body = bytearray()
    async for block in request.stream():
        if len(body) + len(block) > MAX_DELIVERY_BYTES:
            raise HTTPException(413, "Webhook exceeds the delivery size limit")
        body.extend(block)
    actual = "sha256=" + digest(secret.get_secret_value().encode(), body, "sha256").hex()
    if not compare_digest(actual, signature):
        raise HTTPException(401, "Invalid GitHub webhook signature")

    event = request.headers.get("x-github-event", "")
    try:
        identity = UUID(request.headers.get("x-github-delivery", ""))
        if not re.fullmatch(r"[a-z_]{1,40}", event):
            raise ValueError
        payload = json.loads(body)
        if not isinstance(payload, dict):
            raise ValueError
        return parse_delivery(identity, event, payload)
    except (ValueError, TypeError, KeyError, AttributeError, RecursionError):
        raise HTTPException(400, "Invalid GitHub webhook delivery") from None


@router.post("/webhooks/github", status_code=202)
def github_delivery(delivery: Annotated[Delivery, Depends(verified_delivery)], database: Database):
    received = database.scalar(insert(WebhookEvent).values(
        delivery_id=delivery.identity, event=delivery.event,
    ).on_conflict_do_nothing(index_elements=["delivery_id"]).returning(WebhookEvent.delivery_id))
    if received is None:
        return {"queued": 0, "duplicate": True}

    queued = 0
    if delivery.revoked_ids:
        database.execute(insert(GitHubRevocation).on_conflict_do_nothing(), [
            {"installation_id": delivery.installation_id, "repository_id": identity}
            for identity in delivery.revoked_ids
        ])
    if delivery.slug is not None:
        repositories = database.scalars(select(Repository).where(
            Repository.slug == delivery.slug,
            Repository.github_installation_id == delivery.installation_id,
            Repository.github_repository_id == delivery.repository_id,
            (Repository.branch == delivery.branch)
            | ((Repository.branch == "") & (delivery.branch == delivery.default_branch)),
        ).order_by(Repository.id).with_for_update())
        for repository in repositories:
            if not repository_accessible(database, repository):
                continue
            pending = database.scalar(select(ImportJob.id).where(
                ImportJob.repository_id == repository.id, ImportJob.status == "queued",
            ).limit(1))
            if pending is None:
                database.add(ImportJob(repository_id=repository.id))
                queued += 1
    database.commit()
    return {"queued": queued, "duplicate": False}
