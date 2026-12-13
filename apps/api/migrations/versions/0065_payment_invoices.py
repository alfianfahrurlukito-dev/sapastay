"""Payment invoices (Midtrans Snap orders).

Midtrans notifications echo only our ``order_id`` back — unlike the previous
provider, there is no metadata channel — so every invoice we create is
recorded here first and a settlement notification is matched to its client
by ``order_id``. The wallet/credit effects of a settled invoice are
journaled in ``ledger_entries`` as before (migration 0063)."""
from alembic import op
import sqlalchemy as sa


revision = "0065_payment_invoices"
down_revision = "0064_billing_tiers"
branch_labels = None
depends_on = None


def upgrade():
    op.create_table(
        "payment_invoices",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column("agency_id", sa.Uuid(), sa.ForeignKey("agencies.id", ondelete="CASCADE"), nullable=False),
        sa.Column("client_id", sa.Uuid(), sa.ForeignKey("clients.id", ondelete="CASCADE"), nullable=False),
        sa.Column("order_id", sa.String(60), nullable=False),
        sa.Column("kind", sa.String(30), nullable=False),
        sa.Column("tier", sa.String(20), server_default="", nullable=False),
        sa.Column("amount_idr", sa.BigInteger(), nullable=False),
        sa.Column("status", sa.String(20), server_default="pending", nullable=False),
        sa.Column("midtrans_transaction_id", sa.String(64), server_default="", nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.Column("paid_at", sa.DateTime(timezone=True), nullable=True),
        sa.UniqueConstraint("order_id", name="uq_payment_invoices_order_id"),
    )
    op.create_index("ix_payment_invoices_agency_client", "payment_invoices", ["agency_id", "client_id"])


def downgrade():
    op.drop_index("ix_payment_invoices_agency_client", table_name="payment_invoices")
    op.drop_table("payment_invoices")
