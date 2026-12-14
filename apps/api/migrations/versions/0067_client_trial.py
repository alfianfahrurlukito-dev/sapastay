"""Add the free-trial end date to clients.

Self-service hotel sign-ups start with a free trial (default 14 days plus a
small AI credit) instead of paying on day one. Agency-created clients keep a
null value and are never on a trial.
"""
import sqlalchemy as sa
from alembic import op


revision = "0067_client_trial"
down_revision = "0066_provider_transaction_id"
branch_labels = None
depends_on = None


def upgrade():
    op.add_column(
        "clients",
        sa.Column("trial_ends_at", sa.DateTime(timezone=True), nullable=True),
    )


def downgrade():
    op.drop_column("clients", "trial_ends_at")
