"""Per-client billing wallet and its ledger (Poketo).

Additive: ``clients.wallet_balance_idr`` starts at 0 and
``clients.subscription_expires_at`` starts null for every existing client.
``ledger_entries`` is the immutable journal behind the balance: top-ups and
subscription payments credit it, each AI reply debits it (kind "ai_debit",
``reference`` = "usage:<usage record id>"), and Poketo webhooks are credited
once per event (``reference`` = "poketo:<event id>", unique)."""
from alembic import op
import sqlalchemy as sa

revision = "0063_billing_ledger"
down_revision = "0062_contact_whatsapp_blocks"
branch_labels = None
depends_on = None


def upgrade():
    op.add_column(
        "clients",
        sa.Column("wallet_balance_idr", sa.BigInteger(), server_default="0", nullable=False),
    )
    op.add_column(
        "clients",
        sa.Column("subscription_expires_at", sa.DateTime(timezone=True), nullable=True),
    )
    op.create_table(
        "ledger_entries",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column("agency_id", sa.Uuid(), sa.ForeignKey("agencies.id", ondelete="CASCADE"), nullable=False),
        sa.Column("client_id", sa.Uuid(), sa.ForeignKey("clients.id", ondelete="CASCADE"), nullable=False),
        sa.Column("kind", sa.String(30), nullable=False),
        sa.Column("amount_idr", sa.BigInteger(), server_default="0", nullable=False),
        sa.Column("tokens", sa.BigInteger(), server_default="0", nullable=False),
        sa.Column("reference", sa.String(180), nullable=False),
        sa.Column("note", sa.String(300), server_default="", nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.UniqueConstraint("reference", name="uq_ledger_entries_reference"),
    )
    op.create_index("ix_ledger_entries_agency_client_created", "ledger_entries", ["agency_id", "client_id", "created_at"])


def downgrade():
    op.drop_index("ix_ledger_entries_agency_client_created", table_name="ledger_entries")
    op.drop_table("ledger_entries")
    op.drop_column("clients", "subscription_expires_at")
    op.drop_column("clients", "wallet_balance_idr")
