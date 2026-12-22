from typing import Literal
from uuid import UUID

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, Field, field_validator
from sqlalchemy import case, func, literal_column, select

from app.auth import SignedInUser
from app.metrics import measure_operation
from app.chunking import INDEX_PROFILE, identifier_terms, search_terms
from app.db import Database
from app.embeddings import EMBEDDING_PROFILE, configured_model
from app.models import CodeChunk, EmbeddingGeneration, IndexGeneration, PassageEmbedding, Snapshot, SourceFile
from app.repositories import require_repository, require_snapshot

router = APIRouter(tags=["search"])


class SearchQuery(BaseModel):
    repository_id: UUID
    snapshot_id: UUID | None = None
    query: str = Field(min_length=1, max_length=300)
    limit: int = Field(default=10, ge=1, le=30)
    mode: Literal["lexical", "hybrid"] = "hybrid"

    @field_validator("query")
    @classmethod
    def validate_query(cls, value: str) -> str:
        if not search_terms(value):
            raise ValueError("Enter a name or words to search for")
        return value.strip()


class SearchHit(BaseModel):
    id: UUID
    path: str
    language: str
    start_line: int
    end_line: int
    symbol: str | None
    kind: str | None
    content: str
    score: float


class SearchResult(BaseModel):
    snapshot_id: UUID
    commit_sha: str
    mode: Literal["lexical", "hybrid"]
    hits: list[SearchHit]


def reciprocal_rank(lexical: list[SearchHit], semantic: list[SearchHit]) -> list[SearchHit]:
    candidates = {}
    for ranking in (lexical, semantic):
        for rank, hit in enumerate(ranking, start=1):
            existing = candidates.get(hit.id)
            score = (existing.score if existing else 0.0) + 1 / (60 + rank)
            candidates[hit.id] = hit.model_copy(update={"score": score})
    return sorted(candidates.values(), key=lambda hit: (-hit.score, hit.path, hit.start_line, hit.id))


@router.post("/search", response_model=SearchResult)
@measure_operation("search_source")
def search(request: SearchQuery, user: SignedInUser, database: Database) -> SearchResult:
    repository = require_repository(database, request.repository_id, user.id)
    snapshot = require_snapshot(database, repository.id, request.snapshot_id)
    return search_snapshot(database, snapshot, request.query, request.limit, request.mode)


def search_snapshot(
    database: Database, snapshot: Snapshot, phrase: str, limit: int = 10,
    search_mode: Literal["lexical", "hybrid"] = "hybrid",
    index_generation_id: UUID | None = None,
) -> SearchResult:
    generation = database.scalar(select(IndexGeneration.id).where(
        IndexGeneration.snapshot_id == snapshot.id,
        IndexGeneration.id == index_generation_id if index_generation_id
        else IndexGeneration.profile == INDEX_PROFILE,
    ))
    if generation is None:
        raise HTTPException(409, "Source search is still indexing this snapshot")

    config = literal_column("'english'::regconfig")
    terms = search_terms(phrase)[:25]
    query = func.to_tsquery(config, " | ".join(terms))
    symbol_name = func.lower(func.regexp_replace(CodeChunk.symbol, r"^.*\.", ""))
    identifiers = identifier_terms(phrase)[:30]
    exact = case(
        (func.lower(CodeChunk.symbol) == phrase.lower(), 2.0),
        (symbol_name == phrase.lower(), 1.5),
        (CodeChunk.kind.in_(("class", "function", "method", "interface", "type", "enum"))
         & symbol_name.in_(identifiers), 1.0),
        else_=0.0,
    )
    base = select(
        CodeChunk.id, SourceFile.path, SourceFile.language,
        CodeChunk.start_line, CodeChunk.end_line, CodeChunk.symbol,
        CodeChunk.kind, CodeChunk.content,
    ).join(SourceFile).where(
        CodeChunk.generation_id == generation, SourceFile.snapshot_id == snapshot.id,
    )
    lexical_score = (func.ts_rank(CodeChunk.search_vector, query) + exact).label("score")
    candidates = max(40, limit)
    lexical = database.execute(base.add_columns(lexical_score).where(
        CodeChunk.search_vector.op("@@")(query),
    ).order_by(lexical_score.desc(), SourceFile.path, CodeChunk.ordinal).limit(candidates)).mappings()
    hits = [SearchHit.model_validate(hit) for hit in lexical]
    mode = "lexical"
    if search_mode == "hybrid":
        vector_generation = database.scalar(select(EmbeddingGeneration.id).where(
            EmbeddingGeneration.index_generation_id == generation,
            EmbeddingGeneration.profile == EMBEDDING_PROFILE,
        ))
        model = configured_model() if vector_generation else None
        if model is not None:
            vector = model.query_vector(phrase)
            distance = func.min(PassageEmbedding.vector.cosine_distance(vector)).label("distance")
            closest = (
                select(PassageEmbedding.chunk_id, distance)
                .where(PassageEmbedding.generation_id == vector_generation)
                .group_by(PassageEmbedding.chunk_id)
                .order_by(distance, PassageEmbedding.chunk_id).limit(candidates).subquery()
            )
            semantic = database.execute(
                base.join(closest, closest.c.chunk_id == CodeChunk.id)
                .add_columns((1 - closest.c.distance).label("score"))
                .order_by(closest.c.distance, SourceFile.path, CodeChunk.ordinal)
            ).mappings()
            hits = reciprocal_rank(hits, [SearchHit.model_validate(hit) for hit in semantic])
            mode = "hybrid"
    return SearchResult(
        snapshot_id=snapshot.id, commit_sha=snapshot.commit_sha, mode=mode,
        hits=hits[:limit],
    )
