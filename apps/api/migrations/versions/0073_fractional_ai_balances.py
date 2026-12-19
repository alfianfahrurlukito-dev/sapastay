"""Fractional rupiah balances for the SapaAI Starter per-reply charge.

SapaAI Starter costs Rp0.50 per reply, so the client's wallet, AI credit and
ledger amounts keep two decimal places instead of whole rupiah.
"""
from alembic import op
import sqlalchemy as sa


revision = "0073_fractional_ai_balances"
down_revision = "0072_payment_invoice_months"
branch_labels = None
depends_on = None


def upgrade():
    op.alter_column(
        "clients",
        "wallet_balance_idr",
        type_=sa.Numeric(16, 2),
        existing_type=sa.BigInteger(),
        existing_nullable=False,
        existing_server_default="0",
        postgresql_using="wallet_balance_idr::numeric(16, 2)",
    )
    op.alter_column(
        "clients",
        "ai_credit_balance_idr",
        type_=sa.Numeric(16, 2),
        existing_type=sa.BigInteger(),
        existing_nullable=False,
        existing_server_default="0",
        postgresql_using="ai_credit_balance_idr::numeric(16, 2)",
    )
    op.alter_column(
        "ledger_entries",
        "amount_idr",
        type_=sa.Numeric(16, 2),
        existing_type=sa.BigInteger(),
        existing_nullable=False,
        existing_server_default="0",
        postgresql_using="amount_idr::numeric(16, 2)",
    )


def downgrade():
    op.alter_column(
        "clients",
        "wallet_balance_idr",
        type_=sa.BigInteger(),
        existing_type=sa.Numeric(16, 2),
        existing_nullable=False,
        existing_server_default="0",
        postgresql_using="ROUND(wallet_balance_idr)::bigint",
    )
    op.alter_column(
        "clients",
        "ai_credit_balance_idr",
        type_=sa.BigInteger(),
        existing_type=sa.Numeric(16, 2),
        existing_nullable=False,
        existing_server_default="0",
        postgresql_using="ROUND(ai_credit_balance_idr)::bigint",
    )
    op.alter_column(
        "ledger_entries",
        "amount_idr",
        type_=sa.BigInteger(),
        existing_type=sa.Numeric(16, 2),
        existing_nullable=False,
        existing_server_default="0",
        postgresql_using="ROUND(amount_idr)::bigint",
    )
