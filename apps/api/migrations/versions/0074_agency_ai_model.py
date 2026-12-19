"""Add an agency-level global AI model selection (replaces per-agent SapaAI tiers).

SapaAI Starter/Pro/Max tier system is replaced by a single Coins model:
1 AI reply = 1 coin (Rp50 / chat). The agency owner/superadmin chooses one
global model via ``Agency.ai_model``. Portal-facing plans/top-ups become Coins
only; admin legacy subscription endpoints remain reconcilable.

Revision ID: 0074_agency_ai_model
Revises: 0073_fractional_ai_balances
"""
from alembic import op
import sqlalchemy as sa
from sqlalchemy import String


# revision identifiers, used by Alembic.
revision = "0074_agency_ai_model"
down_revision = "0073_fractional_ai_balances"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "agencies",
        sa.Column("ai_model", String(180), nullable=False, server_default="deepseek/deepseek-v4.1-flash"),
    )
    # Backfill existing rows to the default model (handled by server_default
    # on most dialects, but explicit UPDATE ensures it on all).
    op.execute(
        sa.text("UPDATE agencies SET ai_model = 'deepseek/deepseek-v4.1-flash' WHERE ai_model IS NULL OR ai_model = ''")
    )


def downgrade() -> None:
    op.drop_column("agencies", "ai_model")
