"""Portfolio: website link and showcased (pinned) projects per candidate

Revision ID: 0003
Revises: 0002
Create Date: 2026-11-25
"""

import sqlalchemy as sa
from alembic import op

revision = "0003"
down_revision = "0002"
branch_labels = None
depends_on = None


def upgrade() -> None:
    with op.batch_alter_table("candidates") as t:
        t.add_column(sa.Column("portfolio_url", sa.String(500)))
        t.add_column(sa.Column("portfolio", sa.JSON()))  # {"source": "pinned" | "top", "projects": [...]}
        t.add_column(sa.Column("has_portfolio", sa.Boolean(), nullable=False, server_default=sa.false()))
        t.create_index("ix_candidates_has_portfolio", ["has_portfolio"])


def downgrade() -> None:
    with op.batch_alter_table("candidates") as t:
        t.drop_index("ix_candidates_has_portfolio")
        t.drop_column("has_portfolio")
        t.drop_column("portfolio")
        t.drop_column("portfolio_url")
