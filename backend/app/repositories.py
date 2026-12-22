from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, HTTPException, Query, Response
from pydantic import BaseModel, ConfigDict, Field, field_validator
from sqlalchemy import case, func, select
from sqlalchemy.dialects.postgresql import insert

from app.auth import SignedInUser
from app.metrics import measure_operation
from app.telemetry import identify
from app.chunking import INDEX_PROFILE
from app.config import get_settings
from app.db import Database
from app.github_app import repository_accessible, workspace_binding
from app.github_source import branch_name, repository_slug
from app.models import PENDING_IMPORT_STATES, ImportJob, IndexGeneration, Repository, Snapshot, SourceFile, Workspace

router = APIRouter(tags=["repositories"])


class RepositoryInput(BaseModel):
    repository: str = Field(max_length=200)
    branch: str = Field(default="", max_length=255)

    @field_validator("repository")
    @classmethod
    def validate_repository(cls, value: str) -> str:
        return repository_slug(value)

    @field_validator("branch")
    @classmethod
    def validate_branch(cls, value: str) -> str:
        return branch_name(value)


class JobView(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: UUID
    repository_id: UUID
    status: str
    attempts: int
    branch: str | None
    commit_sha: str | None
    error: str | None


class SnapshotView(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: UUID
    commit_sha: str
    file_count: int
    skipped_count: int
    failed_count: int
    size_bytes: int


class RepositoryView(BaseModel):
    id: UUID
    slug: str
    branch: str
    job: JobView | None
    active_snapshot: SnapshotView | None
    indexing: bool
    private: bool
    access_blocked: bool


class FileView(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    path: str
    language: str
    line_count: int
    size_bytes: int


class SourceView(FileView):
    content: str


class LanguageSummary(BaseModel):
    language: str
    files: int


class RepositoryOverview(BaseModel):
    snapshot: SnapshotView
    languages: list[LanguageSummary]
    modules: list[str]
    manifests: list[str]
    entry_point_candidates: list[str]


def require_workspace(database: Database, workspace_id: UUID, user_id: UUID) -> None:
    if not database.scalar(select(Workspace.id).where(
        Workspace.id == workspace_id, Workspace.owner_id == user_id
    )):
        raise HTTPException(404, "Workspace not found")
    identify(workspace_id=workspace_id)


def require_repository(
    database: Database, repository_id: UUID, user_id: UUID, *, lock: bool = False,
    for_removal: bool = False,
) -> Repository:
    statement = select(Repository).join(Workspace).where(
        Repository.id == repository_id, Workspace.owner_id == user_id
    )
    if lock:
        statement = statement.with_for_update(of=Repository)
    repository = database.scalar(statement)
    if repository is None or (not for_removal and not repository_accessible(database, repository)):
        raise HTTPException(404, "Repository not found")
    identify(workspace_id=repository.workspace_id)
    return repository


def job_query(repository_id: UUID):
    return select(ImportJob).where(ImportJob.repository_id == repository_id).order_by(
        ImportJob.created_at.desc(), ImportJob.id.desc()
    )


def newest_snapshot(database: Database, repository_id: UUID, *, indexed: bool = False) -> Snapshot | None:
    statement = job_query(repository_id).where(ImportJob.status == "completed")
    if indexed:
        statement = statement.where(select(IndexGeneration.id).where(
            IndexGeneration.snapshot_id == ImportJob.snapshot_id, IndexGeneration.profile == INDEX_PROFILE,
        ).exists())
    job = database.scalar(statement.limit(1))
    return database.get(Snapshot, job.snapshot_id) if job and job.snapshot_id else None


def active_snapshot(database: Database, repository_id: UUID) -> Snapshot | None:
    return newest_snapshot(database, repository_id, indexed=True) or newest_snapshot(database, repository_id)


def latest_view(database: Database, repository: Repository, job: ImportJob | None = None) -> RepositoryView:
    private = repository.github_installation_id is not None
    if not repository_accessible(database, repository):
        return RepositoryView(
            id=repository.id, slug=repository.slug, branch=repository.branch, job=None,
            active_snapshot=None, indexing=False, private=private, access_blocked=True,
        )
    latest = job or database.scalars(job_query(repository.id).limit(1)).one()
    imported = newest_snapshot(database, repository.id)
    indexed = newest_snapshot(database, repository.id, indexed=True) if imported else None
    snapshot = indexed or imported
    return RepositoryView(
        id=repository.id, slug=repository.slug, branch=repository.branch,
        job=JobView.model_validate(latest),
        active_snapshot=SnapshotView.model_validate(snapshot) if snapshot else None,
        indexing=bool(imported and (indexed is None or indexed.id != imported.id)),
        private=private, access_blocked=False,
    )


@router.post("/workspaces/{workspace_id}/repositories", response_model=RepositoryView, status_code=202)
@measure_operation("queue_import")
def register_repository(
    workspace_id: UUID, request: RepositoryInput, user: SignedInUser, database: Database
) -> RepositoryView:
    require_workspace(database, workspace_id, user.id)
    binding = workspace_binding(workspace_id, request.repository)
    if binding and get_settings().themis_github_webhook_secret is None:
        raise HTTPException(503, "GitHub App imports require webhook verification to be configured")
    inserted_id = database.scalar(
        insert(Repository).values(
            workspace_id=workspace_id, slug=request.repository, branch=request.branch,
            github_installation_id=binding.installation_id if binding else None,
            github_repository_id=binding.repository_id if binding else None,
        )
        .on_conflict_do_nothing(index_elements=["workspace_id", "slug", "branch"])
        .returning(Repository.id)
    )
    repository = database.scalars(select(Repository).where(
        Repository.workspace_id == workspace_id,
        Repository.slug == request.repository,
        Repository.branch == request.branch,
    )).one()
    if binding and repository.github_installation_id is None:
        raise HTTPException(409, "This repository is already registered without a GitHub App binding")
    if inserted_id is not None:
        database.add(ImportJob(repository_id=inserted_id))
        database.flush()
    view = latest_view(database, repository)
    database.commit()
    return view


@router.get("/workspaces/{workspace_id}/repositories", response_model=list[RepositoryView])
def list_repositories(
    workspace_id: UUID, user: SignedInUser, database: Database,
    offset: Annotated[int, Query(ge=0)] = 0,
) -> list[RepositoryView]:
    require_workspace(database, workspace_id, user.id)
    repositories = database.scalars(select(Repository).where(Repository.workspace_id == workspace_id)
        .order_by(Repository.slug, Repository.branch).offset(offset).limit(30))
    return [latest_view(database, repository) for repository in repositories]


@router.post("/repositories/{repository_id}/index", response_model=JobView, status_code=202)
@measure_operation("queue_refresh")
def refresh_repository(repository_id: UUID, user: SignedInUser, database: Database) -> ImportJob:
    repository = require_repository(database, repository_id, user.id, lock=True)
    job = database.scalar(
        job_query(repository.id).where(ImportJob.status.in_(PENDING_IMPORT_STATES)).limit(1)
    )
    if job is None:
        job = ImportJob(repository_id=repository.id)
        database.add(job)
    database.commit()
    database.refresh(job)
    return job


@router.delete("/repositories/{repository_id}", status_code=204)
def delete_repository(repository_id: UUID, user: SignedInUser, database: Database) -> Response:
    repository = require_repository(database, repository_id, user.id, lock=True, for_removal=True)
    database.delete(repository)
    database.commit()
    return Response(status_code=204)


@router.get("/jobs/{job_id}", response_model=JobView)
def read_job(job_id: UUID, user: SignedInUser, database: Database) -> ImportJob:
    job = database.scalar(select(ImportJob).join(Repository).join(Workspace).where(
        ImportJob.id == job_id, Workspace.owner_id == user.id
    ))
    if job is None:
        raise HTTPException(404, "Job not found")
    if not repository_accessible(database, database.get(Repository, job.repository_id)):
        raise HTTPException(404, "Job not found")
    return job


@router.get("/repositories/{repository_id}/snapshots", response_model=list[SnapshotView])
def list_snapshots(repository_id: UUID, user: SignedInUser, database: Database) -> list[Snapshot]:
    repository = require_repository(database, repository_id, user.id)
    return list(database.scalars(select(Snapshot).where(Snapshot.repository_id == repository.id)
        .order_by(Snapshot.commit_sha)))


def require_snapshot(database: Database, repository_id: UUID, snapshot_id: UUID | None) -> Snapshot:
    snapshot = active_snapshot(database, repository_id) if snapshot_id is None else database.scalar(
        select(Snapshot).where(Snapshot.id == snapshot_id, Snapshot.repository_id == repository_id)
    )
    if snapshot is None:
        raise HTTPException(404, "Snapshot not found")
    return snapshot


@router.get("/repositories/{repository_id}/tree", response_model=list[FileView])
def repository_tree(
    repository_id: UUID, user: SignedInUser, database: Database,
    snapshot_id: UUID | None = None, offset: Annotated[int, Query(ge=0)] = 0,
):
    repository = require_repository(database, repository_id, user.id)
    snapshot = require_snapshot(database, repository.id, snapshot_id)
    return list(database.execute(
        select(SourceFile.path, SourceFile.language, SourceFile.line_count, SourceFile.size_bytes)
        .where(SourceFile.snapshot_id == snapshot.id).order_by(SourceFile.path).offset(offset).limit(100)
    ).mappings())


@router.get("/repositories/{repository_id}/overview", response_model=RepositoryOverview)
def repository_overview(
    repository_id: UUID, user: SignedInUser, database: Database, snapshot_id: UUID | None = None,
) -> RepositoryOverview:
    repository = require_repository(database, repository_id, user.id)
    snapshot = require_snapshot(database, repository.id, snapshot_id)
    scope = SourceFile.snapshot_id == snapshot.id
    count = func.count().label("files")
    languages = database.execute(select(SourceFile.language, count).where(scope)
        .group_by(SourceFile.language).order_by(count.desc(), SourceFile.language)).mappings()
    directory = case(
        (func.strpos(SourceFile.path, "/") > 0, func.split_part(SourceFile.path, "/", 1)),
        else_=".",
    ).label("directory")
    modules = database.scalars(select(directory).where(scope).distinct().order_by(directory).limit(30))
    manifests = database.scalars(select(SourceFile.path).where(scope, (
        (SourceFile.language == "Manifest") | SourceFile.path.regexp_match(
            r"(^|/)(pyproject\.toml|package\.json|Cargo\.toml|setup\.cfg|compose\.ya?ml)$"
        )
    )).order_by(SourceFile.path).limit(30))
    entry_points = database.scalars(select(SourceFile.path).where(scope, SourceFile.path.regexp_match(
        r"(^|/)(__main__\.py|main\.py|app\.py|manage\.py|cli\.py|main\.tsx?|index\.tsx?)$"
    )).order_by(SourceFile.path).limit(30))
    return RepositoryOverview(
        snapshot=SnapshotView.model_validate(snapshot),
        languages=[LanguageSummary.model_validate(row) for row in languages],
        modules=list(modules), manifests=list(manifests), entry_point_candidates=list(entry_points),
    )


@router.get("/repositories/{repository_id}/files", response_model=SourceView)
def read_source(
    repository_id: UUID, path: Annotated[str, Query(min_length=1, max_length=1024, pattern=r"^[^\x00]+$")],
    user: SignedInUser, database: Database, snapshot_id: UUID | None = None,
) -> SourceFile:
    repository = require_repository(database, repository_id, user.id)
    snapshot = require_snapshot(database, repository.id, snapshot_id)
    file = database.scalar(select(SourceFile).where(
        SourceFile.snapshot_id == snapshot.id, SourceFile.path == path
    ))
    if file is None:
        raise HTTPException(404, "Source file not found")
    return file
