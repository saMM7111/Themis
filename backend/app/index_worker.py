from sqlalchemy import insert, select
from sqlalchemy.orm import Session

from app.chunking import INDEX_PROFILE, search_text, source_chunks
from app.db import get_engine
from app.models import CodeChunk, IndexGeneration, Snapshot, SourceFile


def index_next() -> bool:
    indexed = select(IndexGeneration.id).where(
        IndexGeneration.snapshot_id == Snapshot.id, IndexGeneration.profile == INDEX_PROFILE
    ).exists()
    with Session(get_engine()) as database, database.begin():
        snapshot_id = database.scalar(
            select(Snapshot.id).where(~indexed).order_by(Snapshot.id)
            .limit(1).with_for_update(skip_locked=True, key_share=True)
        )
        if snapshot_id is None:
            return False
        if database.scalar(select(IndexGeneration.id).where(
            IndexGeneration.snapshot_id == snapshot_id, IndexGeneration.profile == INDEX_PROFILE,
        )):
            return False

        generation = IndexGeneration(snapshot_id=snapshot_id, profile=INDEX_PROFILE, chunk_count=0)
        database.add(generation)
        database.flush()
        files = database.execute(select(
            SourceFile.id, SourceFile.path, SourceFile.language, SourceFile.content,
        ).where(SourceFile.snapshot_id == snapshot_id).execution_options(yield_per=25))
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
                generation.chunk_count += len(rows)
    return True
