"""Bind private repository imports to a GitHub App installation."""

import sqlalchemy as sa
from alembic import op

revision = "0010"
down_revision = "0009"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("repositories", sa.Column("github_installation_id", sa.BigInteger()))
    op.add_column("repositories", sa.Column("github_repository_id", sa.BigInteger()))
    op.create_check_constraint(
        "ck_repositories_github_binding", "repositories",
        "(github_installation_id IS NULL) = (github_repository_id IS NULL)",
    )
    op.create_index(
        "ix_repositories_github_installation", "repositories",
        ["github_installation_id", "github_repository_id"],
    )
    op.create_table(
        "github_revocations",
        sa.Column("installation_id", sa.BigInteger(), primary_key=True),
        sa.Column("repository_id", sa.BigInteger(), primary_key=True),
        sa.Column("revoked_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
    )


def downgrade() -> None:
    op.drop_table("github_revocations")
    op.drop_index("ix_repositories_github_installation", table_name="repositories")
    op.drop_constraint("ck_repositories_github_binding", "repositories", type_="check")
    op.drop_column("repositories", "github_repository_id")
    op.drop_column("repositories", "github_installation_id")
