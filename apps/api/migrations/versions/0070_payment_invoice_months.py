"""Prepaid term length on payment invoices.

Additive: ``payment_invoices.months`` records how many months a subscription
invoice prepaid for (1 = the historical monthly invoice), so a settled
webhook extends the client's access and grants its AI credit for the whole
term regardless of the deployment's current dials."""
from alembic import op
import sqlalchemy as sa


revision = "0070_payment_invoice_months"
down_revision = "0069_hotel_pricing_policy"
branch_labels = None
depends_on = None


def upgrade():
    op.add_column(
        "payment_invoices",
        sa.Column("months", sa.Integer(), server_default="1", nullable=False),
    )


def downgrade():
    op.drop_column("payment_invoices", "months")
