import re
from datetime import datetime
from typing import Literal
from urllib.parse import quote
from uuid import UUID

from fastapi import APIRouter, HTTPException, Query, Response
from pydantic import BaseModel
from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert

from app.auth import SignedInUser
from app.metrics import measure_operation
from app.telemetry import identify
from app.chunking import INDEX_PROFILE
from app.config import get_settings
from app.db import Database
from app.document_graph import AUDIENCES, LOCAL_MODEL, TEMPLATE, Audience, DocumentSection
from app.generation import hosted_enabled
from app.github_app import repository_accessible
from app.models import DocumentRun, IndexGeneration, Repository, Snapshot, SourceFile, Workspace
from app.repositories import newest_snapshot, require_repository, require_snapshot

router = APIRouter(tags=["documentation"])


class DocumentInput(BaseModel):
    snapshot_id: UUID | None = None
    request_id: UUID
    audience: Audience


class DocumentSummary(BaseModel):
    id: UUID
    repository_id: UUID
    snapshot_id: UUID
    index_generation_id: UUID
    commit_sha: str
    audience: Audience
    template_version: str
    model: str
    status: str
    stage: str
    error: str | None
    created_at: datetime
    completed_at: datetime | None


class DocumentFreshness(BaseModel):
    status: Literal["current", "unchanged", "stale", "unknown"]
    latest_snapshot_id: UUID
    latest_commit_sha: str
    changed_paths: list[str]
    missing_paths: list[str]


class DocumentView(DocumentSummary):
    sections: list[DocumentSection] | None
    freshness: DocumentFreshness | None = None


def document_freshness(
    database: Database, snapshot: Snapshot, sections: list[DocumentSection],
) -> DocumentFreshness:
    latest = newest_snapshot(database, snapshot.repository_id, indexed=True) or snapshot
    metadata = {"latest_snapshot_id": latest.id, "latest_commit_sha": latest.commit_sha}
    if latest.id == snapshot.id:
        return DocumentFreshness(status="current", changed_paths=[], missing_paths=[], **metadata)

    paths = {claim.citation.path for section in sections for claim in section.claims}
    hashes: dict[UUID, dict[str, str]] = {snapshot.id: {}, latest.id: {}}
    for reference, path, digest in database.execute(select(
        SourceFile.snapshot_id, SourceFile.path, SourceFile.sha256,
    ).where(SourceFile.snapshot_id.in_(hashes), SourceFile.path.in_(paths))):
        hashes[reference][path] = digest
    prior, current = hashes[snapshot.id], hashes[latest.id]
    missing = sorted(prior.keys() - current.keys())
    changed = sorted(path for path in prior.keys() & current.keys() if prior[path] != current[path])
    if missing or changed:
        status = "stale"
    else:
        status = "unchanged" if paths and paths == prior.keys() else "unknown"
    return DocumentFreshness(status=status, changed_paths=changed, missing_paths=missing, **metadata)


def summary(row: DocumentRun, snapshot: Snapshot) -> DocumentSummary:
    return DocumentSummary(
        id=row.id, repository_id=snapshot.repository_id, snapshot_id=snapshot.id, commit_sha=snapshot.commit_sha,
        index_generation_id=row.index_generation_id,
        audience=row.audience, template_version=row.template_version, model=row.model,
        status=row.status, stage=row.stage, error=row.error, created_at=row.created_at,
        completed_at=row.completed_at,
    )


def owned_document(database: Database, identity: UUID, user_id: UUID):
    row = database.execute(
        select(DocumentRun, Snapshot, Repository).select_from(DocumentRun)
        .join(Snapshot, DocumentRun.snapshot_id == Snapshot.id)
        .join(Repository, Snapshot.repository_id == Repository.id)
        .join(Workspace, Repository.workspace_id == Workspace.id)
        .where(DocumentRun.id == identity, Workspace.owner_id == user_id)
    ).one_or_none()
    if row is None or not repository_accessible(database, row[2]):
        raise HTTPException(404, "Document not found")
    identify(workspace_id=row[2].workspace_id)
    return row


@router.post("/repositories/{repository_id}/documents", response_model=DocumentSummary, status_code=202)
@measure_operation("queue_guide")
def queue_document(
    repository_id: UUID, request: DocumentInput, user: SignedInUser, database: Database,
) -> DocumentSummary:
    repository = require_repository(database, repository_id, user.id)
    snapshot = require_snapshot(database, repository.id, request.snapshot_id)
    generation = database.scalar(select(IndexGeneration.id).where(
        IndexGeneration.snapshot_id == snapshot.id, IndexGeneration.profile == INDEX_PROFILE,
    ))
    if not generation:
        raise HTTPException(409, "Source search is still indexing this snapshot")

    database.execute(insert(DocumentRun).values(
        snapshot_id=snapshot.id, index_generation_id=generation,
        request_id=request.request_id, audience=request.audience,
        template_version=TEMPLATE,
        model=(get_settings().themis_openai_model
               if repository.github_installation_id is None and hosted_enabled() else LOCAL_MODEL),
    ).on_conflict_do_nothing(index_elements=["snapshot_id", "request_id"]))
    row = database.scalars(select(DocumentRun).where(
        DocumentRun.snapshot_id == snapshot.id, DocumentRun.request_id == request.request_id,
    )).one()
    if row.audience != request.audience:
        raise HTTPException(409, "Request ID was already used for another audience")
    view = summary(row, snapshot)
    database.commit()
    return view


@router.get("/repositories/{repository_id}/documents", response_model=list[DocumentSummary])
def list_documents(
    repository_id: UUID, user: SignedInUser, database: Database,
    snapshot_id: UUID | None = None, offset: int = Query(0, ge=0), include_history: bool = False,
) -> list[DocumentSummary]:
    repository = require_repository(database, repository_id, user.id)
    snapshot = require_snapshot(database, repository.id, snapshot_id)
    statement = select(DocumentRun, Snapshot).join(Snapshot).where(
        Snapshot.repository_id == repository.id,
    )
    if not include_history:
        statement = statement.where(Snapshot.id == snapshot.id)
    rows = database.execute(statement.order_by(
        DocumentRun.created_at.desc(), DocumentRun.id.desc(),
    ).offset(offset).limit(30))
    return [summary(row, document_snapshot) for row, document_snapshot in rows]


@router.get("/documents/{document_id}", response_model=DocumentView)
def read_document(document_id: UUID, user: SignedInUser, database: Database) -> DocumentView:
    row, snapshot, _ = owned_document(database, document_id, user.id)
    document = DocumentView(**summary(row, snapshot).model_dump(), sections=row.sections)
    if document.sections is not None:
        document.freshness = document_freshness(database, snapshot, document.sections)
    return document


def escape_markdown(value: str) -> str:
    value = value.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")
    return re.sub(r"([\\\[\]_*#\x60|~!])", r"\\\1", value)


def export_markdown(slug: str, document: DocumentView) -> str:
    elements = [
        f"# {AUDIENCES[document.audience]} guide for {slug}",
        f"Commit: {document.commit_sha}",
        f"Index generation: {document.index_generation_id}",
        f"Template: {document.template_version} | Generator: {escape_markdown(document.model)}",
        f"Generated: {document.completed_at.isoformat()}",
    ]
    for section in document.sections or []:
        elements.append(f"## {section.title}")
        if section.limitation:
            elements.append(escape_markdown(section.limitation))
        for claim in section.claims:
            ref = claim.citation
            path = quote(ref.path, safe="/")
            url = f"https://github.com/{slug}/blob/{ref.commit_sha}/{path}#L{ref.start_line}-L{ref.end_line}"
            label = escape_markdown(f"{ref.path}:{ref.start_line}–{ref.end_line}")
            fence = chr(96) * max(3, 1 + max(map(len, re.findall(r"\x60+", ref.quote)), default=0))
            elements.extend([escape_markdown(claim.text), f"[{label}]({url})",
                             f"{fence}\n{ref.quote}\n{fence}"])
    return "\n\n".join(elements) + "\n"


@router.get("/documents/{document_id}/export")
def download_document(document_id: UUID, user: SignedInUser, database: Database) -> Response:
    row, snapshot, repository = owned_document(database, document_id, user.id)
    if row.status != "completed":
        raise HTTPException(409, "The document is not ready for export")
    document = DocumentView(**summary(row, snapshot).model_dump(), sections=row.sections)
    return Response(
        export_markdown(repository.slug, document), media_type="text/markdown",
        headers={"Content-Disposition": f'attachment; filename="themis-{row.audience}-guide.md"'},
    )
