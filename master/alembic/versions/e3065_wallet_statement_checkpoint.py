"""Checkpoint durable y temporal para paginar GET /statement entre ticks."""

from alembic import op
import sqlalchemy as sa


revision = "e3065walletsync"
down_revision = "e3054ssealerts"
branch_labels = None
depends_on = None


def upgrade():
    op.create_table(
        "wallet_statement_sync_state",
        sa.Column("singleton_id", sa.Integer(), primary_key=True),
        sa.Column("phase", sa.String(length=16), nullable=False),
        sa.Column("next_cursor", sa.Text(), nullable=True),
        sa.Column("full_scan", sa.Boolean(), nullable=False),
        sa.Column("pages_processed", sa.Integer(), nullable=False),
        sa.Column("entries_seen", sa.Integer(), nullable=False),
        sa.Column("entries_persisted", sa.Integer(), nullable=False),
        sa.Column("started_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint(
            "singleton_id = 1",
            name="ck_wallet_statement_sync_singleton",
        ),
        sa.CheckConstraint(
            "phase IN ('BACKFILL', 'VERIFY_HEAD')",
            name="ck_wallet_statement_sync_phase",
        ),
    )


def downgrade():
    op.drop_table("wallet_statement_sync_state")
