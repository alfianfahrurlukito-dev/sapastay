"""add nightly price range and cancellation policy to the hotel profile
Revision ID: 0069_hotel_pricing_policy
Revises: 0068_hotel_profile
Create Date: 2026-12-14 09:10:00.000000

"""
from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision = "0069_hotel_pricing_policy"
down_revision = "0068_hotel_profile"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("clients", sa.Column("price_range", sa.String(length=200), nullable=False, server_default=""))
    op.add_column("clients", sa.Column("cancellation_policy", sa.Text(), nullable=False, server_default=""))


def downgrade() -> None:
    op.drop_column("clients", "cancellation_policy")
    op.drop_column("clients", "price_range")
