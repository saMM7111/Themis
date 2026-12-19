"""Track reusable file work and fingerprints of embedding inputs."""

import sqlalchemy as sa
from alembic import op

revision = "0008"
down_revision = "0007"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("index_generations", sa.Column(
        "reused_file_count", sa.Integer(), nullable=False, server_default="0",
    ))
    op.add_column("embedding_generations", sa.Column(
        "reused_passage_count", sa.Integer(), nullable=False, server_default="0",
    ))
    op.add_column("embeddings", sa.Column("input_sha256", sa.String(64)))
    op.create_index("ix_embeddings_input_sha256", "embeddings", ["input_sha256"])


def downgrade() -> None:
    op.drop_index("ix_embeddings_input_sha256", table_name="embeddings")
    op.drop_column("embeddings", "input_sha256")
    op.drop_column("embedding_generations", "reused_passage_count")
    op.drop_column("index_generations", "reused_file_count")
