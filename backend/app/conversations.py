from datetime import datetime
from uuid import UUID

from fastapi import APIRouter, HTTPException, Query
from pydantic import BaseModel, Field, field_validator
from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert

from app.auth import SignedInUser
from app.metrics import measure_operation
from app.telemetry import identify
from app.chunking import identifier_terms, search_terms
from app.db import Database
from app.evidence import (
    EVIDENCE_RULES, INSUFFICIENT, Answer, DraftAnswer, evidence_payload, evidence_pool,
    local_answer, review_support, validate_draft,
)
from app.generation import GenerationUnavailable, hosted_enabled, structured_response
from app.github_app import repository_accessible
from app.models import Conversation, ConversationTurn, Repository, Snapshot, Workspace
from app.repositories import require_repository, require_snapshot
from app.search import search_snapshot

router = APIRouter(prefix="/conversations", tags=["conversations"])


class ConversationInput(BaseModel):
    repository_id: UUID
    snapshot_id: UUID | None = None
    request_id: UUID | None = None


class ConversationView(BaseModel):
    id: UUID
    repository_id: UUID
    snapshot_id: UUID
    commit_sha: str
    created_at: datetime


class Question(BaseModel):
    request_id: UUID
    text: str = Field(min_length=1, max_length=300)

    @field_validator("text")
    @classmethod
    def has_words(cls, value: str) -> str:
        if not search_terms(value):
            raise ValueError("Enter a question about the repository")
        return value.strip()


class TurnView(BaseModel):
    id: UUID
    question: str
    answer: Answer
    created_at: datetime


def conversation_view(conversation: Conversation, snapshot: Snapshot) -> ConversationView:
    return ConversationView(
        id=conversation.id, repository_id=snapshot.repository_id, snapshot_id=snapshot.id,
        commit_sha=snapshot.commit_sha, created_at=conversation.created_at,
    )


def turn_view(turn: ConversationTurn) -> TurnView:
    return TurnView(
        id=turn.id, question=turn.question, answer=Answer.model_validate(turn.answer),
        created_at=turn.created_at,
    )


def owned_conversation(
    database: Database, identity: UUID, user_id: UUID, *, lock: bool = False,
) -> tuple[Conversation, Snapshot, Repository]:
    statement = (
        select(Conversation, Snapshot, Repository).select_from(Conversation)
        .join(Snapshot, Conversation.snapshot_id == Snapshot.id)
        .join(Repository, Snapshot.repository_id == Repository.id)
        .join(Workspace, Repository.workspace_id == Workspace.id)
        .where(Conversation.id == identity, Conversation.user_id == user_id, Workspace.owner_id == user_id)
    )
    if lock:
        statement = statement.with_for_update(of=Conversation)
    row = database.execute(statement).one_or_none()
    if row is None or not repository_accessible(database, row[2]):
        raise HTTPException(404, "Conversation not found")
    identify(workspace_id=row[2].workspace_id)
    return row[0], row[1], row[2]


@router.post("", response_model=ConversationView, status_code=201)
def create_conversation(
    request: ConversationInput, user: SignedInUser, database: Database,
) -> ConversationView:
    repository = require_repository(database, request.repository_id, user.id)
    snapshot = require_snapshot(database, repository.id, request.snapshot_id)
    if request.request_id is None:
        conversation = Conversation(user_id=user.id, snapshot_id=snapshot.id)
        database.add(conversation)
        database.flush()
    else:
        database.execute(insert(Conversation).values(
            id=request.request_id, user_id=user.id, snapshot_id=snapshot.id,
        ).on_conflict_do_nothing(index_elements=["id"]))
        conversation = database.get(Conversation, request.request_id)
        if conversation.user_id != user.id or conversation.snapshot_id != snapshot.id:
            raise HTTPException(409, "Request ID was already used for another conversation")
    view = conversation_view(conversation, snapshot)
    database.commit()
    return view


@router.get("", response_model=list[ConversationView])
def list_conversations(
    repository_id: UUID, user: SignedInUser, database: Database,
    snapshot_id: UUID | None = None, offset: int = Query(0, ge=0),
) -> list[ConversationView]:
    repository = require_repository(database, repository_id, user.id)
    snapshot = require_snapshot(database, repository.id, snapshot_id)
    rows = database.scalars(select(Conversation).where(
        Conversation.user_id == user.id, Conversation.snapshot_id == snapshot.id,
    ).order_by(Conversation.created_at.desc(), Conversation.id.desc()).offset(offset).limit(30))
    return [conversation_view(item, snapshot) for item in rows]


def turns_query(conversation_id: UUID):
    return select(ConversationTurn).where(ConversationTurn.conversation_id == conversation_id)


@router.get("/{conversation_id}/messages", response_model=list[TurnView])
def list_messages(
    conversation_id: UUID, user: SignedInUser, database: Database,
    offset: int = Query(0, ge=0),
) -> list[TurnView]:
    conversation, _, _ = owned_conversation(database, conversation_id, user.id)
    rows = database.scalars(turns_query(conversation.id).order_by(
        ConversationTurn.created_at.desc(), ConversationTurn.id.desc(),
    ).offset(offset).limit(30))
    return [turn_view(row) for row in reversed(list(rows))]


@router.post("/{conversation_id}/messages", response_model=TurnView)
@measure_operation("answer_question")
def ask_question(
    conversation_id: UUID, request: Question, user: SignedInUser, database: Database,
) -> TurnView:
    conversation, snapshot, repository = owned_conversation(database, conversation_id, user.id, lock=True)
    existing = database.scalar(turns_query(conversation.id).where(
        ConversationTurn.request_id == request.request_id,
    ))
    if existing:
        if existing.question != request.text:
            raise HTTPException(409, "Request ID was already used for another question")
        return turn_view(existing)

    previous = list(database.scalars(select(ConversationTurn.question).where(
        ConversationTurn.conversation_id == conversation.id,
    ).order_by(ConversationTurn.created_at.desc(), ConversationTurn.id.desc()).limit(2)))
    phrase = request.text
    if previous and len(search_terms(phrase)) < 8:
        phrase = f"{phrase} {previous[0]}"[:300]

    results = search_snapshot(database, snapshot, phrase, limit=20)
    names = set(identifier_terms(request.text))
    ranked = sorted(results.hits, key=lambda hit: not (
        hit.symbol and hit.kind != "heading" and hit.symbol.rsplit(".", 1)[-1].lower() in names
    ))
    hits = evidence_pool(database, snapshot, ranked)
    if repository.github_installation_id is None and hosted_enabled() and hits:
        try:
            draft = structured_response(
                EVIDENCE_RULES + " Answer the question with short claims. Each claim must include a "
                "source number and its exact supporting quote. Use prior questions only to resolve "
                "references. Return an empty claims list when the source does not answer.",
                {"question": request.text, "previous_questions": list(reversed(previous)),
                 "evidence": evidence_payload(hits)},
                DraftAnswer,
            )
            claims = review_support(validate_draft(draft, hits, snapshot.commit_sha))
        except GenerationUnavailable as error:
            raise HTTPException(502, str(error)) from error
        answer = Answer(mode="model", claims=claims, limitations=[] if claims else [INSUFFICIENT])
    else:
        answer = local_answer(request.text, hits, snapshot.commit_sha)

    turn = ConversationTurn(
        conversation_id=conversation.id, request_id=request.request_id, question=request.text,
        answer=answer.model_dump(mode="json"),
    )
    database.add(turn)
    database.flush()
    view = turn_view(turn)
    database.commit()
    return view
