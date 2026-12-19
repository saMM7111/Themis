from sqlalchemy import Uuid, func, insert, literal, select
from sqlalchemy.orm import Session, aliased

from app.chunking import INDEX_PROFILE, search_text, source_chunks
from app.db import get_engine
from app.models import CodeChunk, ImportJob, IndexGeneration, Snapshot, SourceFile


def reuse_unchanged(database: Session, snapshot: Snapshot, generation: IndexGeneration):
    prior = database.execute(
        select(IndexGeneration.id, IndexGeneration.snapshot_id)
        .join(ImportJob, ImportJob.snapshot_id == IndexGeneration.snapshot_id)
        .where(
            ImportJob.repository_id == snapshot.repository_id, ImportJob.status == "completed",
            IndexGeneration.snapshot_id != snapshot.id, IndexGeneration.profile == INDEX_PROFILE,
        ).order_by(ImportJob.created_at.desc(), ImportJob.id.desc()).limit(1)
    ).one_or_none()
    if prior is None:
        return None

    previous = aliased(SourceFile)
    pairs = select(SourceFile.id.label("current_id"), previous.id.label("previous_id")).join(
        previous,
        (SourceFile.path == previous.path) & (SourceFile.sha256 == previous.sha256)
        & (SourceFile.language == previous.language),
    ).where(
        SourceFile.snapshot_id == snapshot.id, previous.snapshot_id == prior.snapshot_id,
    ).subquery()

    table = CodeChunk.__table__
    fields = ("ordinal", "start_line", "end_line", "symbol", "kind", "content", "search_text")
    copied = select(
        func.gen_random_uuid(), literal(generation.id, type_=Uuid()), pairs.c.current_id,
        *(table.c[name] for name in fields),
    ).select_from(pairs).join(table, table.c.file_id == pairs.c.previous_id).where(
        table.c.generation_id == prior.id,
    )
    database.execute(insert(table).from_select(("id", "generation_id", "file_id", *fields), copied))
    generation.reused_file_count = database.scalar(select(func.count()).select_from(pairs))
    return select(pairs.c.current_id)


def index_next() -> bool:
    indexed = select(IndexGeneration.id).where(
        IndexGeneration.snapshot_id == Snapshot.id, IndexGeneration.profile == INDEX_PROFILE
    ).exists()
    with Session(get_engine()) as database, database.begin():
        snapshot = database.scalar(
            select(Snapshot).where(~indexed).order_by(Snapshot.id)
            .limit(1).with_for_update(skip_locked=True, key_share=True)
        )
        if snapshot is None:
            return False
        if database.scalar(select(IndexGeneration.id).where(
            IndexGeneration.snapshot_id == snapshot.id, IndexGeneration.profile == INDEX_PROFILE,
        )):
            return False

        generation = IndexGeneration(snapshot_id=snapshot.id, profile=INDEX_PROFILE, chunk_count=0)
        database.add(generation)
        database.flush()
        reused = reuse_unchanged(database, snapshot, generation)
        files_to_parse = select(
            SourceFile.id, SourceFile.path, SourceFile.language, SourceFile.content,
        ).where(SourceFile.snapshot_id == snapshot.id)
        if reused is not None:
            files_to_parse = files_to_parse.where(SourceFile.id.not_in(reused))
        files = database.execute(files_to_parse.execution_options(yield_per=25))
        for file in files:
            rows = [
                {
                    "generation_id": generation.id,
                    "file_id": file.id,
                    "ordinal": ordinal,
                    "start_line": chunk.start_line,
                    "end_line": chunk.end_line,
                    "content": chunk.content,
                    "symbol": chunk.symbol,
                    "kind": chunk.kind,
                    "search_text": search_text(file.path, chunk),
                }
                for ordinal, chunk in enumerate(source_chunks(file.path, file.language, file.content))
            ]
            if rows:
                database.execute(insert(CodeChunk), rows)
        generation.chunk_count = database.scalar(select(func.count()).select_from(CodeChunk).where(
            CodeChunk.generation_id == generation.id,
        ))
    return True
