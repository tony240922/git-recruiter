"""Initial schema

Revision ID: 0001
Revises:
Create Date: 2026-11-25
"""

import sqlalchemy as sa
from alembic import op

revision = "0001"
down_revision = None
branch_labels = None
depends_on = None


def _ts(name: str, nullable: bool = True, index: bool = False) -> sa.Column:
    return sa.Column(name, sa.DateTime(), nullable=nullable, index=index)


def upgrade() -> None:
    op.create_table(
        "candidates",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("github_id", sa.Integer(), nullable=False, unique=True),
        sa.Column("node_id", sa.String(64)),
        sa.Column("login", sa.String(64), nullable=False, index=True),
        sa.Column("name", sa.String(200)),
        sa.Column("avatar_url", sa.String(500)),
        sa.Column("html_url", sa.String(300), nullable=False),
        sa.Column("bio", sa.Text()),
        sa.Column("company", sa.String(200)),
        sa.Column("location", sa.String(200)),
        sa.Column("country_code", sa.String(2), index=True),
        sa.Column("region", sa.String(100)),
        sa.Column("website_url", sa.String(500)),
        sa.Column("twitter_username", sa.String(100)),
        sa.Column("is_hireable", sa.Boolean(), nullable=False, server_default=sa.false()),
        sa.Column("followers", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("public_repos", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("languages", sa.JSON(), nullable=False, server_default="[]"),
        sa.Column("skills", sa.JSON(), nullable=False, server_default="[]"),
        sa.Column("recent_contributions", sa.Integer(), nullable=False, server_default="0"),
        _ts("last_active_at", index=True),
        _ts("github_created_at"),
        _ts("last_fetched_at"),
        sa.Column("primary_email", sa.String(320)),
        sa.Column("primary_phone", sa.String(50)),
        sa.Column("linkedin_url", sa.String(500)),
        sa.Column("has_email", sa.Boolean(), nullable=False, server_default=sa.false(), index=True),
        sa.Column("has_phone", sa.Boolean(), nullable=False, server_default=sa.false(), index=True),
        sa.Column("has_resume", sa.Boolean(), nullable=False, server_default=sa.false(), index=True),
        sa.Column("has_linkedin", sa.Boolean(), nullable=False, server_default=sa.false(), index=True),
        sa.Column("is_saved", sa.Boolean(), nullable=False, server_default=sa.false(), index=True),
        _ts("created_at", nullable=False),
        _ts("updated_at", nullable=False),
    )
    op.create_index("ix_candidates_updated", "candidates", ["updated_at"])

    op.create_table(
        "candidate_contacts",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column(
            "candidate_id", sa.Integer(), sa.ForeignKey("candidates.id", ondelete="CASCADE"), index=True
        ),
        sa.Column("kind", sa.String(20), nullable=False),
        sa.Column("value", sa.String(500), nullable=False),
        sa.Column("label", sa.String(100)),
        sa.Column("source", sa.String(40), nullable=False),
        sa.Column("source_detail", sa.String(300)),
        sa.Column("verification", sa.String(20), nullable=False, server_default="unverified"),
        sa.Column("permission", sa.String(20), nullable=False, server_default="unknown"),
        sa.Column("is_primary", sa.Boolean(), nullable=False, server_default=sa.false()),
        _ts("created_at", nullable=False),
        _ts("updated_at", nullable=False),
        sa.UniqueConstraint("candidate_id", "kind", "value", name="uq_contact_value"),
    )

    op.create_table(
        "candidate_resumes",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column(
            "candidate_id", sa.Integer(), sa.ForeignKey("candidates.id", ondelete="CASCADE"), index=True
        ),
        sa.Column("kind", sa.String(10), nullable=False),
        sa.Column("url", sa.String(500)),
        sa.Column("file_path", sa.String(500)),
        sa.Column("original_filename", sa.String(255)),
        sa.Column("content_type", sa.String(100)),
        sa.Column("size_bytes", sa.Integer()),
        sa.Column("source", sa.String(40), nullable=False, server_default="manual"),
        _ts("created_at", nullable=False),
    )

    op.create_table(
        "candidate_repositories",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column(
            "candidate_id", sa.Integer(), sa.ForeignKey("candidates.id", ondelete="CASCADE"), index=True
        ),
        sa.Column("name", sa.String(200), nullable=False),
        sa.Column("url", sa.String(400), nullable=False),
        sa.Column("description", sa.Text()),
        sa.Column("primary_language", sa.String(60)),
        sa.Column("languages", sa.JSON(), nullable=False, server_default="[]"),
        sa.Column("topics", sa.JSON(), nullable=False, server_default="[]"),
        sa.Column("stars", sa.Integer(), nullable=False, server_default="0"),
        _ts("pushed_at"),
        sa.UniqueConstraint("candidate_id", "name", name="uq_repo_name"),
    )

    op.create_table(
        "recruitment_records",
        sa.Column(
            "candidate_id",
            sa.Integer(),
            sa.ForeignKey("candidates.id", ondelete="CASCADE"),
            primary_key=True,
        ),
        sa.Column("status", sa.String(40), nullable=False, server_default="New", index=True),
        sa.Column("notes", sa.Text()),
        sa.Column("tags", sa.JSON(), nullable=False, server_default="[]"),
        sa.Column("do_not_contact", sa.Boolean(), nullable=False, server_default=sa.false(), index=True),
        _ts("opted_out_at"),
        _ts("updated_at", nullable=False),
    )

    op.create_table(
        "contact_events",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column(
            "candidate_id", sa.Integer(), sa.ForeignKey("candidates.id", ondelete="CASCADE"), index=True
        ),
        _ts("occurred_at", nullable=False),
        sa.Column("channel", sa.String(20), nullable=False, server_default="email"),
        sa.Column("direction", sa.String(10), nullable=False, server_default="outbound"),
        sa.Column("summary", sa.Text(), nullable=False),
    )

    op.create_table(
        "candidate_lists",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("name", sa.String(100), nullable=False, unique=True),
        sa.Column("description", sa.String(300)),
        _ts("created_at", nullable=False),
    )

    op.create_table(
        "candidate_list_members",
        sa.Column(
            "list_id", sa.Integer(), sa.ForeignKey("candidate_lists.id", ondelete="CASCADE"), primary_key=True
        ),
        sa.Column(
            "candidate_id",
            sa.Integer(),
            sa.ForeignKey("candidates.id", ondelete="CASCADE"),
            primary_key=True,
            index=True,
        ),
        _ts("added_at", nullable=False),
    )

    op.create_table(
        "search_jobs",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("status", sa.String(20), nullable=False, server_default="queued", index=True),
        sa.Column("params", sa.JSON(), nullable=False, server_default="{}"),
        sa.Column("checkpoint", sa.JSON(), nullable=False, server_default="{}"),
        sa.Column("discovered", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("processed", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("matched", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("errors", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("api_requests", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("cache_hits", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("error_log", sa.JSON(), nullable=False, server_default="[]"),
        sa.Column("message", sa.String(500)),
        sa.Column("duration_seconds", sa.Float(), nullable=False, server_default="0"),
        _ts("created_at", nullable=False, index=True),
        _ts("started_at"),
        _ts("finished_at"),
    )

    op.create_table(
        "search_job_results",
        sa.Column(
            "job_id", sa.Integer(), sa.ForeignKey("search_jobs.id", ondelete="CASCADE"), primary_key=True
        ),
        sa.Column(
            "candidate_id",
            sa.Integer(),
            sa.ForeignKey("candidates.id", ondelete="CASCADE"),
            primary_key=True,
            index=True,
        ),
        _ts("found_at", nullable=False),
        sa.Column("position", sa.Integer(), nullable=False, server_default="0"),
    )
    op.create_index("ix_job_results_job_pos", "search_job_results", ["job_id", "position"])

    op.create_table(
        "search_presets",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("name", sa.String(100), nullable=False, unique=True),
        sa.Column("params", sa.JSON(), nullable=False, server_default="{}"),
        _ts("created_at", nullable=False),
    )

    op.create_table(
        "exports",
        sa.Column("id", sa.Integer(), primary_key=True),
        _ts("created_at", nullable=False, index=True),
        sa.Column("format", sa.String(10), nullable=False),
        sa.Column("scope", sa.String(100), nullable=False),
        sa.Column("row_count", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("columns", sa.JSON(), nullable=False, server_default="[]"),
        sa.Column("file_path", sa.String(1000), nullable=False),
        sa.Column("file_name", sa.String(255), nullable=False),
    )

    op.create_table(
        "profile_cache",
        sa.Column("node_id", sa.String(64), primary_key=True),
        sa.Column("github_id", sa.Integer(), index=True),
        sa.Column("activity_days", sa.Integer(), nullable=False, server_default="90"),
        sa.Column("payload", sa.JSON(), nullable=False, server_default="{}"),
        _ts("fetched_at", nullable=False, index=True),
    )

    op.create_table(
        "app_preferences",
        sa.Column("key", sa.String(100), primary_key=True),
        sa.Column("value", sa.JSON()),
        _ts("updated_at", nullable=False),
    )


def downgrade() -> None:
    for table in (
        "app_preferences",
        "profile_cache",
        "exports",
        "search_presets",
        "search_job_results",
        "search_jobs",
        "candidate_list_members",
        "candidate_lists",
        "contact_events",
        "recruitment_records",
        "candidate_repositories",
        "candidate_resumes",
        "candidate_contacts",
        "candidates",
    ):
        op.drop_table(table)
