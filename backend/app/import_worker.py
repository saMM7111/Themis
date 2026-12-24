import logging
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from time import sleep
from uuid import UUID

import httpx
from sqlalchemy import insert, select
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session, aliased

from app.config import get_settings
from app.db import get_engine
from app.github_app import installation_headers, private_archive, repository_accessible, repository_metadata, workspace_binding
from app.github_source import ArchiveContents, ImportErrorDetail, fetch_archive, resolve_commit
from app.index_worker import index_next
from app.models import RUNNING_IMPORT_STATES, ImportJob, Repository, Snapshot, SourceFile
from app.telemetry import configure_logging
from app.worker_lifecycle import worker_shutdown

logger = logging.getLogger(__name__)
LEASE = timedelta(minutes=5)
MAX_ATTEMPTS = 3


@dataclass(frozen=True)
class Claim:
    job_id: UUID
    repository_id: UUID
    attempt: int
    slug: str
    requested_branch: str


def now() -> datetime:
    return datetime.now(timezone.utc)


def claim_next() -> Claim | None:
    running = aliased(ImportJob)
    has_running = select(running.id).where(
        running.repository_id == ImportJob.repository_id, running.status.in_(RUNNING_IMPORT_STATES),
    ).exists()
    with Session(get_engine()) as database, database.begin():
        job = database.scalar(
            select(ImportJob).join(Repository).where(
                ((ImportJob.status == "queued") & ~has_running)
                | (ImportJob.status.in_(RUNNING_IMPORT_STATES) & (ImportJob.lease_until < now()))
            ).order_by(ImportJob.created_at, ImportJob.id).limit(1)
            .with_for_update(of=(ImportJob, Repository), skip_locked=True)
        )
        if job is None:
            return None
        if job.attempts >= MAX_ATTEMPTS:
            job.status = "failed"
            job.lease_until = None
            job.error = "Import was interrupted repeatedly. Retry the import."
            return None
        repository = database.get(Repository, job.repository_id)
        if repository is None:
            return None
        job.status = "resolving"
        job.attempts += 1
        job.lease_until = now() + LEASE
        return Claim(job.id, repository.id, job.attempts, repository.slug, repository.branch)


def leased_job(database: Session, claim: Claim) -> ImportJob | None:
    return database.scalar(select(ImportJob).where(
        ImportJob.id == claim.job_id, ImportJob.attempts == claim.attempt,
        ImportJob.status.in_(RUNNING_IMPORT_STATES), ImportJob.lease_until >= now(),
    ).with_for_update())


def known_snapshot(database: Session, job: ImportJob) -> Snapshot | None:
    return database.scalar(select(Snapshot).where(
        Snapshot.repository_id == job.repository_id, Snapshot.commit_sha == job.commit_sha
    ))


def complete(job: ImportJob, snapshot: Snapshot) -> None:
    job.snapshot_id = snapshot.id
    job.status = "completed"
    job.lease_until = None
    job.error = None


def prepare_fetch(
    client: httpx.Client, claim: Claim, *, headers: dict[str, str] | None = None,
    metadata: dict | None = None,
) -> str | None:
    with Session(get_engine()) as database:
        job = database.get(ImportJob, claim.job_id)
        if job is None:
            return None
        branch, commit = job.branch, job.commit_sha

    if branch is None or commit is None:
        branch, commit = resolve_commit(
            client, claim.slug, claim.requested_branch, headers=headers, repository=metadata,
        )

    with Session(get_engine()) as database, database.begin():
        job = leased_job(database, claim)
        if job is None:
            return None
        if not repository_accessible(database, database.get(Repository, claim.repository_id)):
            raise ImportErrorDetail("GitHub App access has been revoked for this repository")
        job.branch, job.commit_sha = branch, commit
        snapshot = known_snapshot(database, job)
        if snapshot is not None:
            complete(job, snapshot)
            return None
        job.status = "fetching"
        job.lease_until = now() + LEASE
        return commit


def publish(claim: Claim, contents: ArchiveContents) -> None:
    with Session(get_engine()) as database, database.begin():
        job = leased_job(database, claim)
        if job is None:
            return
        job.status = "saving"
        job.lease_until = now() + LEASE

    with Session(get_engine()) as database, database.begin():
        job = leased_job(database, claim)
        if job is None:
            return
        if not repository_accessible(database, database.get(Repository, claim.repository_id)):
            raise ImportErrorDetail("GitHub App access has been revoked for this repository")
        snapshot = Snapshot(
            repository_id=job.repository_id,
            commit_sha=job.commit_sha,
            file_count=len(contents.files),
            skipped_count=contents.skipped_count,
            failed_count=contents.failed_count,
            size_bytes=contents.size_bytes,
        )
        database.add(snapshot)
        database.flush()
        database.execute(insert(SourceFile), [
            {
                "snapshot_id": snapshot.id,
                "path": file.path,
                "language": file.language,
                "sha256": file.sha256,
                "line_count": file.line_count,
                "size_bytes": file.size_bytes,
                "content": file.content,
            }
            for file in contents.files
        ])
        complete(job, snapshot)


def fail(claim: Claim, message: str) -> None:
    with Session(get_engine()) as database, database.begin():
        job = leased_job(database, claim)
        if job is not None:
            job.status = "failed"
            job.error = message
            job.lease_until = None


def run_import(client: httpx.Client, claim: Claim) -> None:
    try:
        with Session(get_engine()) as database:
            repository = database.get(Repository, claim.repository_id)
            if repository is None:
                return
            if not repository_accessible(database, repository):
                raise ImportErrorDetail("GitHub App access has been revoked for this repository")
            binding = (workspace_binding(repository.workspace_id, repository.slug)
                       if repository.github_installation_id else None)
        headers = installation_headers(client, binding) if binding else None
        metadata = repository_metadata(client, binding, headers) if headers else None
        commit = prepare_fetch(client, claim, headers=headers, metadata=metadata)
        if commit is not None:
            contents = (private_archive(client, claim.slug, commit, headers)
                        if headers else fetch_archive(client, claim.slug, commit))
            publish(claim, contents)
    except ImportErrorDetail as error:
        fail(claim, str(error))
        logger.warning("GitHub import failed", extra={"fields": {
            "event": "import_failed", "operation": "repository_import", "jobId": str(claim.job_id),
            "attempt": claim.attempt, "failureType": type(error).__name__,
        }})
    except SQLAlchemyError:
        raise
    except Exception as error:
        logger.exception("Import failed", extra={"fields": {
            "event": "import_failed", "operation": "repository_import", "jobId": str(claim.job_id),
            "failureType": type(error).__name__,
        }})
        fail(claim, "Could not process the repository archive. Retry the import.")


def main() -> None:
    configure_logging(get_settings().app_env)
    with (
        worker_shutdown("import") as stopping,
        httpx.Client(timeout=10, headers={"User-Agent": "Themis repository importer"}) as client,
    ):
        while not stopping():
            try:
                claim = claim_next()
                if claim is not None:
                    logger.info("Import claimed", extra={"fields": {
                        "event": "import_claimed", "operation": "repository_import",
                        "jobId": str(claim.job_id), "attempt": claim.attempt,
                    }})
                    run_import(client, claim)
                if stopping():
                    break
                if index_next() or claim is not None:
                    continue
            except SQLAlchemyError as error:
                logger.warning("Import database operation failed", extra={"fields": {
                    "event": "dependency_failed", "dependency": "database", "failureType": type(error).__name__,
                }})
            sleep(2)


if __name__ == "__main__":
    main()
