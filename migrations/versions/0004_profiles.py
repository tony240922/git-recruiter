"""Profiles: every GitHub profile a search fetched (qualified, review or rejected), kept until archived

Revision ID: 0004
Revises: 0003
Create Date: 2026-11-25
"""

import sqlalchemy as sa
from alembic import op

revision = "0004"
down_revision = "0003"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "profiles",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("github_id", sa.Integer(), nullable=False, unique=True),
        sa.Column("login", sa.String(64), nullable=False, index=True),
        sa.Column("name", sa.String(200)),
        sa.Column("avatar_url", sa.String(500)),
        sa.Column("html_url", sa.String(300)),
        sa.Column("location", sa.String(200)),
        sa.Column("country_code", sa.String(2), index=True),
        sa.Column("region", sa.String(100)),
        sa.Column("company", sa.String(200)),
        sa.Column("bio", sa.Text()),
        sa.Column("email", sa.String(320)),
        sa.Column("linkedin_url", sa.String(500)),
        sa.Column("website_url", sa.String(500)),
        sa.Column("portfolio_url", sa.String(500)),
        sa.Column("twitter_username", sa.String(100)),
        sa.Column("is_hireable", sa.Boolean(), nullable=False, server_default=sa.false()),
        sa.Column("followers", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("public_repos", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("languages", sa.JSON()),
        sa.Column("skills", sa.JSON()),
        sa.Column("recent_contributions", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("last_active_at", sa.DateTime()),
        sa.Column("github_created_at", sa.DateTime()),
        sa.Column("outcome", sa.String(10), index=True),  # qualified | review | rejected (latest search)
        sa.Column("qualification", sa.JSON()),
        sa.Column("source", sa.String(10)),  # direct | seed | network
        sa.Column("via_login", sa.String(64)),
        sa.Column("job_id", sa.Integer()),
        sa.Column("first_seen_at", sa.DateTime(), nullable=False),
        sa.Column("last_seen_at", sa.DateTime(), nullable=False, index=True),
        sa.Column("raw", sa.JSON()),  # the full GitHub response for this profile
    )


def downgrade() -> None:
    op.drop_table("profiles")
