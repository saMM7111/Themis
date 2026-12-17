"""Store pgvector passages for each versioned embedding generation."""

import sqlalchemy as sa
from alembic import op
from pgvector.sqlalchemy import Vector

revision = "0005"
down_revision = "0004"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "embedding_generations",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column(
            "index_generation_id", sa.Uuid(), sa.ForeignKey("index_generations.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("profile", sa.String(120), nullable=False),
        sa.UniqueConstraint("index_generation_id", "profile"),
    )
    op.create_table(
        "embeddings",
        sa.Column(
            "generation_id", sa.Uuid(), sa.ForeignKey("embedding_generations.id", ondelete="CASCADE"),
            primary_key=True,
        ),
        sa.Column("chunk_id", sa.Uuid(), sa.ForeignKey("chunks.id", ondelete="CASCADE"), primary_key=True),
        sa.Column("ordinal", sa.Integer(), primary_key=True),
        sa.Column("vector", Vector(384), nullable=False),
    )


def downgrade() -> None:
    op.drop_table("embeddings")
    op.drop_table("embedding_generations")
