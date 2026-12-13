"""Billing tiers and the per-period AI credit bucket (Poketo).

Additive: every existing client starts on the complete tier with an empty
AI credit bucket and no recorded PMS setup payment. The wallet keeps its
pre-0064 meaning (top-up money that never expires); subscription payments
no longer credit it — they grant the tier's AI credit instead, which
expires with the paid period."""
from alembic import op
import sqlalchemy as sa


revision = "0064_billing_tiers"
down_revision = "0063_billing_ledger"
branch_labels = None
depends_on = None


def upgrade():
    op.add_column(
        "clients",
        sa.Column("billing_tier", sa.String(20), server_default="complete", nullable=False),
    )
    op.add_column(
        "clients",
        sa.Column("ai_credit_balance_idr", sa.BigInteger(), server_default="0", nullable=False),
    )
    op.add_column(
        "clients",
        sa.Column("ai_credit_expires_at", sa.DateTime(timezone=True), nullable=True),
    )
    op.add_column(
        "clients",
        sa.Column("pms_setup_paid_at", sa.DateTime(timezone=True), nullable=True),
    )


def downgrade():
    op.drop_column("clients", "pms_setup_paid_at")
    op.drop_column("clients", "ai_credit_expires_at")
    op.drop_column("clients", "ai_credit_balance_idr")
    op.drop_column("clients", "billing_tier")
