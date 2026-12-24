import logging
from collections.abc import Callable
from datetime import datetime, timedelta, timezone
from time import sleep
from uuid import UUID

from fastapi import HTTPException
from sqlalchemy import select, update
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session

from app.config import get_settings
from app.db import get_engine
from app.document_graph import GraphState, build_graph
from app.generation import GenerationUnavailable
from app.models import DocumentRun, Snapshot
from app.telemetry import configure_logging
from app.worker_lifecycle import worker_shutdown

logger = logging.getLogger(__name__)
LEASE = timedelta(minutes=5)


def now() -> datetime:
    return datetime.now(timezone.utc)


def claim() -> tuple[UUID, int, GraphState] | None:
    with Session(get_engine()) as database, database.begin():
        job = database.scalar(select(DocumentRun).where(
            (DocumentRun.status == "queued")
            | ((DocumentRun.status == "running") & (DocumentRun.lease_until < now()))
        ).order_by(DocumentRun.created_at, DocumentRun.id).limit(1).with_for_update(skip_locked=True))
        if job is None:
            return None
        if job.attempts >= 3:
            job.status = "failed"
            job.lease_until = None
            job.error = "Documentation was interrupted repeatedly. Start a new run to retry."
            return None
        snapshot = database.get(Snapshot, job.snapshot_id)
        job.attempts += 1
        job.status = "running"
        job.lease_until = now() + LEASE
        return job.id, job.attempts, {
            **(job.checkpoint or {}), "snapshot_id": str(job.snapshot_id),
            "index_generation_id": str(job.index_generation_id),
            "commit_sha": snapshot.commit_sha, "audience": job.audience, "model": job.model,
            "next_step": job.stage,
        }


def update_claim(identity: UUID, attempt: int, **changes) -> bool:
    with Session(get_engine()) as database, database.begin():
        result = database.execute(update(DocumentRun).where(
            DocumentRun.id == identity, DocumentRun.attempts == attempt,
            DocumentRun.status == "running", DocumentRun.lease_until >= now(),
        ).values(**changes))
        return result.rowcount == 1


def process(graph, identity: UUID, attempt: int, state: GraphState) -> None:
    try:
        for update_set in graph.stream(state, stream_mode="updates"):
            for changes in update_set.values():
                state.update(changes)
            step = state["next_step"]
            if step == "complete":
                published = update_claim(
                    identity, attempt, status="completed", stage=step, completed_at=now(),
                    sections=state["sections"], checkpoint=None, lease_until=None, error=None,
                )
                if published:
                    logger.info("Guide published", extra={"fields": {
                        "event": "guide_published", "operation": "generate_guide",
                        "jobId": str(identity), "attempt": attempt,
                    }})
                return
            if not update_claim(
                identity, attempt, stage=step, checkpoint=state, lease_until=now() + LEASE,
            ):
                return
    except (GenerationUnavailable, HTTPException) as error:
        message = error.detail if isinstance(error, HTTPException) else str(error)
        update_claim(identity, attempt, status="failed", error=message, lease_until=None, checkpoint=None)


def main() -> None:
    configure_logging(get_settings().app_env)
    with worker_shutdown("document") as stopping:
        run(stopping)


def run(stopping: Callable[[], bool]) -> None:
    graph = build_graph()
    while not stopping():
        try:
            job = claim()
            if job:
                try:
                    process(graph, *job)
                except SQLAlchemyError:
                    raise
                except Exception as error:
                    logger.exception("Guide generation failed", extra={"fields": {
                        "event": "guide_failed", "operation": "generate_guide",
                        "jobId": str(job[0]), "failureType": type(error).__name__,
                    }})
                    update_claim(job[0], job[1], status="failed",
                        error="Documentation could not be generated.", lease_until=None, checkpoint=None)
                continue
        except SQLAlchemyError as error:
            logger.warning("Documentation database operation failed", extra={"fields": {
                "event": "dependency_failed", "dependency": "database", "failureType": type(error).__name__,
            }})
        sleep(2)


if __name__ == "__main__":
    main()
