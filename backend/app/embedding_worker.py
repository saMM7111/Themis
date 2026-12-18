import logging
from itertools import batched
from time import sleep

from sqlalchemy import insert, select
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session

from app.db import get_engine
from app.embeddings import EMBEDDING_PROFILE, EmbeddingModel, configured_model
from app.models import CodeChunk, EmbeddingGeneration, IndexGeneration, PassageEmbedding, SourceFile

logger = logging.getLogger(__name__)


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

        generation = EmbeddingGeneration(index_generation_id=index.id, profile=EMBEDDING_PROFILE)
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
            vectors = model.encode_batch([parts[2] for parts in batch])
            database.execute(insert(PassageEmbedding), [
                {
                    "generation_id": generation.id, "chunk_id": chunk_id,
                    "ordinal": ordinal, "vector": vector,
                }
                for (chunk_id, ordinal, _), vector in zip(batch, vectors, strict=True)
            ])
        logger.info("Embedded index generation %s", index.id)
    return True


def main() -> None:
    logging.basicConfig(level=logging.INFO)
    model = configured_model()
    if model is None:
        raise RuntimeError("Set EMBEDDING_MODEL_DIR before starting the embedding worker")
    while True:
        try:
            if embed_next(model):
                continue
        except SQLAlchemyError as error:
            logger.warning("Embedding database operation failed with %s", type(error).__name__)
        sleep(3)


if __name__ == "__main__":
    main()
