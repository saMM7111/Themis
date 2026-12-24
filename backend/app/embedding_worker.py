import logging
from collections.abc import Callable
from hashlib import sha256
from itertools import batched
from struct import pack
from time import sleep
from uuid import UUID

from sqlalchemy import insert, select
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session

from app.config import get_settings
from app.db import get_engine
from app.embeddings import EMBEDDING_PROFILE, EmbeddingModel, configured_model
from app.models import CodeChunk, EmbeddingGeneration, IndexGeneration, PassageEmbedding, Snapshot, SourceFile
from app.telemetry import configure_logging
from app.worker_lifecycle import worker_shutdown

logger = logging.getLogger(__name__)


def passage_fingerprint(tokens: list[int]) -> str:
    return sha256(pack(f"!{len(tokens)}I", *tokens)).hexdigest()


def stored_vectors(database: Session, repository_id: UUID, fingerprints: list[str]) -> dict:
    return dict(database.execute(
        select(PassageEmbedding.input_sha256, PassageEmbedding.vector).select_from(PassageEmbedding)
        .join(EmbeddingGeneration, PassageEmbedding.generation_id == EmbeddingGeneration.id)
        .join(IndexGeneration, EmbeddingGeneration.index_generation_id == IndexGeneration.id)
        .join(Snapshot, IndexGeneration.snapshot_id == Snapshot.id)
        .where(
            PassageEmbedding.input_sha256.in_(fingerprints),
            EmbeddingGeneration.profile == EMBEDDING_PROFILE,
            Snapshot.repository_id == repository_id,
        ).distinct(PassageEmbedding.input_sha256)
        .order_by(PassageEmbedding.input_sha256, PassageEmbedding.generation_id, PassageEmbedding.ordinal)
    ).all())


def embed_next(model: EmbeddingModel) -> bool:
    indexed = select(EmbeddingGeneration.id).where(
        EmbeddingGeneration.index_generation_id == IndexGeneration.id,
        EmbeddingGeneration.profile == EMBEDDING_PROFILE,
    ).exists()
    with Session(get_engine()) as database, database.begin():
        index = database.scalar(
            select(IndexGeneration).where(~indexed).order_by(IndexGeneration.id)
            .limit(1).with_for_update(skip_locked=True, key_share=True)
        )
        if index is None:
            return False
        if database.scalar(select(EmbeddingGeneration.id).where(
            EmbeddingGeneration.index_generation_id == index.id,
            EmbeddingGeneration.profile == EMBEDDING_PROFILE,
        )):
            return False

        repository_id = database.scalar(select(Snapshot.repository_id).where(Snapshot.id == index.snapshot_id))
        generation = EmbeddingGeneration(
            index_generation_id=index.id, profile=EMBEDDING_PROFILE, reused_passage_count=0,
        )
        database.add(generation)
        database.flush()

        rows = database.execute(
            select(CodeChunk.id, SourceFile.path, CodeChunk.symbol, CodeChunk.content).join(SourceFile)
            .where(CodeChunk.generation_id == index.id).execution_options(yield_per=32)
        )
        passages = (
            (chunk.id, ordinal, tokens)
            for chunk in rows
            for ordinal, tokens in enumerate(model.passage_tokens(chunk.path, chunk.symbol, chunk.content))
        )
        for batch in batched(passages, 16):
            fingerprints = [passage_fingerprint(tokens) for _, _, tokens in batch]
            vectors = stored_vectors(database, repository_id, fingerprints)
            missing = {
                fingerprint: tokens for fingerprint, (_, _, tokens) in zip(fingerprints, batch, strict=True)
                if fingerprint not in vectors
            }
            if missing:
                vectors.update(zip(missing, model.encode_batch(list(missing.values())), strict=True))
            database.execute(insert(PassageEmbedding), [
                {
                    "generation_id": generation.id, "chunk_id": chunk_id,
                    "ordinal": ordinal, "input_sha256": fingerprint, "vector": vectors[fingerprint],
                }
                for (chunk_id, ordinal, _), fingerprint in zip(batch, fingerprints, strict=True)
            ])
            generation.reused_passage_count += len(batch) - len(missing)
        logger.info("Embedded index generation %s, reused %s passages", index.id, generation.reused_passage_count)
    return True


def main() -> None:
    configure_logging(get_settings().app_env)
    with worker_shutdown("embedding") as stopping:
        run(stopping)


def run(stopping: Callable[[], bool]) -> None:
    model = configured_model()
    if model is None:
        raise RuntimeError("Set EMBEDDING_MODEL_DIR before starting the embedding worker")
    while not stopping():
        try:
            if embed_next(model):
                continue
        except SQLAlchemyError as error:
            logger.warning("Embedding database operation failed with %s", type(error).__name__)
        sleep(3)


if __name__ == "__main__":
    main()
