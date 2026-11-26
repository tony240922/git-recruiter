"""Network / hybrid discovery: qualification verdicts, provenance, traversal state

Revision ID: 0002
Revises: 0001
Create Date: 2026-11-25
"""

import sqlalchemy as sa
from alembic import op

revision = "0002"
down_revision = "0001"
branch_labels = None
depends_on = None


def upgrade() -> None:
    with op.batch_alter_table("candidates") as t:
        # latest qualification: "qualified" | "review" | "rejected" (rejected only by a manual review decision)
        t.add_column(sa.Column("qualification_status", sa.String(10)))
        t.add_column(sa.Column("qualification", sa.JSON()))
        t.create_index("ix_candidates_qualification_status", ["qualification_status"])

    with op.batch_alter_table("search_jobs") as t:
        t.add_column(sa.Column("mode", sa.String(10), nullable=False, server_default="direct"))
        t.add_column(sa.Column("review", sa.Integer(), nullable=False, server_default="0"))
        t.add_column(sa.Column("rejected", sa.Integer(), nullable=False, server_default="0"))
        t.add_column(sa.Column("duplicates", sa.Integer(), nullable=False, server_default="0"))

    with op.batch_alter_table("search_job_results") as t:
        t.add_column(sa.Column("outcome", sa.String(10), nullable=False, server_default="qualified"))
        t.add_column(sa.Column("qualification", sa.JSON()))
        t.add_column(sa.Column("source", sa.String(10)))  # direct | seed | network
        t.add_column(sa.Column("depth", sa.Integer()))
        t.add_column(sa.Column("via_login", sa.String(64)))
        t.add_column(sa.Column("relation", sa.String(10)))  # follower | following

    # Per-job traversal state: every GitHub account the job has seen (dedupe + BFS frontier + resume).
    # Rows for finished jobs are deleted; only results (qualified / review) are kept.
    op.create_table(
        "search_job_profiles",
        sa.Column(
            "job_id", sa.Integer(), sa.ForeignKey("search_jobs.id", ondelete="CASCADE"), primary_key=True
        ),
        sa.Column("github_id", sa.Integer(), primary_key=True),
        sa.Column("node_id", sa.String(64)),
        sa.Column("login", sa.String(64)),
        sa.Column("seq", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("depth", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("source", sa.String(10), nullable=False, server_default="direct"),
        sa.Column("via_login", sa.String(64)),
        sa.Column("relation", sa.String(10)),
        sa.Column("status", sa.String(10), nullable=False, server_default="pending"),
        sa.Column("expanded", sa.Boolean(), nullable=False, server_default=sa.false()),
    )
    op.create_index("ix_job_profiles_status", "search_job_profiles", ["job_id", "status"])
    op.create_index("ix_job_profiles_frontier", "search_job_profiles", ["job_id", "expanded", "depth", "seq"])


def downgrade() -> None:
    op.drop_table("search_job_profiles")
    with op.batch_alter_table("search_job_results") as t:
        for col in ("relation", "via_login", "depth", "source", "qualification", "outcome"):
            t.drop_column(col)
    with op.batch_alter_table("search_jobs") as t:
        for col in ("duplicates", "rejected", "review", "mode"):
            t.drop_column(col)
    with op.batch_alter_table("candidates") as t:
        t.drop_index("ix_candidates_qualification_status")
        t.drop_column("qualification")
        t.drop_column("qualification_status")
