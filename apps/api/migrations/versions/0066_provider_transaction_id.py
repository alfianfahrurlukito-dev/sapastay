"""Rename the payment invoice's provider transaction column.

Billing ran on Midtrans Snap briefly (migration 0065 named the column
``midtrans_transaction_id``) and is back on Poketo, whose invoice id this
column now stores. Name only — no data change."""
from alembic import op


revision = "0066_provider_transaction_id"
down_revision = "0065_payment_invoices"
branch_labels = None
depends_on = None


def upgrade():
    op.alter_column(
        "payment_invoices", "midtrans_transaction_id",
        new_column_name="provider_transaction_id",
    )


def downgrade():
    op.alter_column(
        "payment_invoices", "provider_transaction_id",
        new_column_name="midtrans_transaction_id",
    )
