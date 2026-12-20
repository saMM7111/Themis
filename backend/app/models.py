from datetime import datetime
from uuid import UUID, uuid4

from pgvector.sqlalchemy import Vector
from sqlalchemy import BigInteger, CheckConstraint, Computed, DateTime, ForeignKey, Index, String, Text, UniqueConstraint, func
from sqlalchemy.dialects.postgresql import JSONB, TSVECTOR
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column

RUNNING_IMPORT_STATES = ("resolving", "fetching", "saving")
PENDING_IMPORT_STATES = ("queued", *RUNNING_IMPORT_STATES)


class Base(DeclarativeBase):
    pass


class User(Base):
    __tablename__ = "users"

    id: Mapped[UUID] = mapped_column(primary_key=True, default=uuid4)
    email: Mapped[str] = mapped_column(String(254), unique=True)
    password_hash: Mapped[str] = mapped_column(Text)


class Workspace(Base):
    __tablename__ = "workspaces"

    id: Mapped[UUID] = mapped_column(primary_key=True, default=uuid4)
    name: Mapped[str] = mapped_column(String(100))
    owner_id: Mapped[UUID] = mapped_column(
        ForeignKey("users.id", ondelete="CASCADE"), index=True
    )


class Repository(Base):
    __tablename__ = "repositories"
    __table_args__ = (
        UniqueConstraint("workspace_id", "slug", "branch"),
        CheckConstraint("(github_installation_id IS NULL) = (github_repository_id IS NULL)",
                        name="ck_repositories_github_binding"),
        Index("ix_repositories_github_installation", "github_installation_id", "github_repository_id"),
    )

    id: Mapped[UUID] = mapped_column(primary_key=True, default=uuid4)
    workspace_id: Mapped[UUID] = mapped_column(ForeignKey("workspaces.id", ondelete="CASCADE"))
    slug: Mapped[str] = mapped_column(String(140))
    branch: Mapped[str] = mapped_column(String(255))
    github_installation_id: Mapped[int | None] = mapped_column(BigInteger)
    github_repository_id: Mapped[int | None] = mapped_column(BigInteger)


class Snapshot(Base):
    __tablename__ = "snapshots"
    __table_args__ = (UniqueConstraint("repository_id", "commit_sha"),)

    id: Mapped[UUID] = mapped_column(primary_key=True, default=uuid4)
    repository_id: Mapped[UUID] = mapped_column(ForeignKey("repositories.id", ondelete="CASCADE"))
    commit_sha: Mapped[str] = mapped_column(String(40))
    file_count: Mapped[int]
    skipped_count: Mapped[int]
    failed_count: Mapped[int]
    size_bytes: Mapped[int]


class SourceFile(Base):
    __tablename__ = "files"
    __table_args__ = (UniqueConstraint("snapshot_id", "path"),)

    id: Mapped[UUID] = mapped_column(primary_key=True, default=uuid4)
    snapshot_id: Mapped[UUID] = mapped_column(ForeignKey("snapshots.id", ondelete="CASCADE"))
    path: Mapped[str] = mapped_column(String(1024))
    language: Mapped[str] = mapped_column(String(30))
    sha256: Mapped[str] = mapped_column(String(64))
    line_count: Mapped[int]
    size_bytes: Mapped[int]
    content: Mapped[str] = mapped_column(Text)


class ImportJob(Base):
    __tablename__ = "jobs"
    __table_args__ = (
        Index("ix_jobs_repository_created", "repository_id", "created_at"),
        Index("ix_jobs_status_created", "status", "created_at"),
    )

    id: Mapped[UUID] = mapped_column(primary_key=True, default=uuid4)
    repository_id: Mapped[UUID] = mapped_column(ForeignKey("repositories.id", ondelete="CASCADE"))
    snapshot_id: Mapped[UUID | None] = mapped_column(ForeignKey("snapshots.id", ondelete="CASCADE"))
    status: Mapped[str] = mapped_column(String(16), default="queued")
    attempts: Mapped[int] = mapped_column(default=0)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    lease_until: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    branch: Mapped[str | None] = mapped_column(String(255))
    commit_sha: Mapped[str | None] = mapped_column(String(40))
    error: Mapped[str | None] = mapped_column(Text)


class IndexGeneration(Base):
    __tablename__ = "index_generations"
    __table_args__ = (UniqueConstraint("snapshot_id", "profile"),)

    id: Mapped[UUID] = mapped_column(primary_key=True, default=uuid4)
    snapshot_id: Mapped[UUID] = mapped_column(ForeignKey("snapshots.id", ondelete="CASCADE"))
    profile: Mapped[str] = mapped_column(String(80))
    chunk_count: Mapped[int]
    reused_file_count: Mapped[int] = mapped_column(server_default="0")


class CodeChunk(Base):
    __tablename__ = "chunks"
    __table_args__ = (
        UniqueConstraint("generation_id", "file_id", "ordinal"),
        Index("ix_chunks_search_vector", "search_vector", postgresql_using="gin"),
    )

    id: Mapped[UUID] = mapped_column(primary_key=True, default=uuid4)
    generation_id: Mapped[UUID] = mapped_column(ForeignKey("index_generations.id", ondelete="CASCADE"))
    file_id: Mapped[UUID] = mapped_column(ForeignKey("files.id", ondelete="CASCADE"))
    ordinal: Mapped[int]
    start_line: Mapped[int]
    end_line: Mapped[int]
    symbol: Mapped[str | None] = mapped_column(String(500))
    kind: Mapped[str | None] = mapped_column(String(20))
    content: Mapped[str] = mapped_column(Text)
    search_text: Mapped[str] = mapped_column(Text)
    search_vector: Mapped[str] = mapped_column(
        TSVECTOR, Computed("to_tsvector('english'::regconfig, search_text)", persisted=True)
    )


class EmbeddingGeneration(Base):
    __tablename__ = "embedding_generations"
    __table_args__ = (UniqueConstraint("index_generation_id", "profile"),)

    id: Mapped[UUID] = mapped_column(primary_key=True, default=uuid4)
    index_generation_id: Mapped[UUID] = mapped_column(ForeignKey("index_generations.id", ondelete="CASCADE"))
    profile: Mapped[str] = mapped_column(String(120))
    reused_passage_count: Mapped[int] = mapped_column(server_default="0")


class PassageEmbedding(Base):
    __tablename__ = "embeddings"
    __table_args__ = (Index("ix_embeddings_input_sha256", "input_sha256"),)

    generation_id: Mapped[UUID] = mapped_column(
        ForeignKey("embedding_generations.id", ondelete="CASCADE"), primary_key=True
    )
    chunk_id: Mapped[UUID] = mapped_column(ForeignKey("chunks.id", ondelete="CASCADE"), primary_key=True)
    ordinal: Mapped[int] = mapped_column(primary_key=True)
    vector: Mapped[list[float]] = mapped_column(Vector(384))
    input_sha256: Mapped[str | None] = mapped_column(String(64))


class Conversation(Base):
    __tablename__ = "conversations"
    __table_args__ = (Index("ix_conversations_user_snapshot", "user_id", "snapshot_id"),)

    id: Mapped[UUID] = mapped_column(primary_key=True, default=uuid4)
    user_id: Mapped[UUID] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"))
    snapshot_id: Mapped[UUID] = mapped_column(ForeignKey("snapshots.id", ondelete="CASCADE"))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class ConversationTurn(Base):
    __tablename__ = "conversation_turns"
    __table_args__ = (
        UniqueConstraint("conversation_id", "request_id"),
        Index("ix_conversation_turns_created", "conversation_id", "created_at"),
    )

    id: Mapped[UUID] = mapped_column(primary_key=True, default=uuid4)
    conversation_id: Mapped[UUID] = mapped_column(ForeignKey("conversations.id", ondelete="CASCADE"))
    request_id: Mapped[UUID]
    question: Mapped[str] = mapped_column(Text)
    answer: Mapped[dict] = mapped_column(JSONB)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class DocumentRun(Base):
    __tablename__ = "documents"
    __table_args__ = (
        UniqueConstraint("snapshot_id", "request_id"),
        Index("ix_documents_status_created", "status", "created_at"),
        Index("ix_documents_snapshot_created", "snapshot_id", "created_at"),
    )

    id: Mapped[UUID] = mapped_column(primary_key=True, default=uuid4)
    snapshot_id: Mapped[UUID] = mapped_column(ForeignKey("snapshots.id", ondelete="CASCADE"))
    index_generation_id: Mapped[UUID] = mapped_column(ForeignKey("index_generations.id", ondelete="CASCADE"))
    request_id: Mapped[UUID]
    audience: Mapped[str] = mapped_column(String(20))
    template_version: Mapped[str] = mapped_column(String(40))
    model: Mapped[str] = mapped_column(String(120))
    status: Mapped[str] = mapped_column(String(16), default="queued")
    stage: Mapped[str] = mapped_column(String(20), default="retrieve")
    attempts: Mapped[int] = mapped_column(default=0)
    lease_until: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    checkpoint: Mapped[dict | None] = mapped_column(JSONB(none_as_null=True))
    sections: Mapped[list | None] = mapped_column(JSONB(none_as_null=True))
    error: Mapped[str | None] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    completed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class WebhookEvent(Base):
    __tablename__ = "webhook_events"

    delivery_id: Mapped[UUID] = mapped_column(primary_key=True)
    event: Mapped[str] = mapped_column(String(40))
    received_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class GitHubRevocation(Base):
    __tablename__ = "github_revocations"

    installation_id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    repository_id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    revoked_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
