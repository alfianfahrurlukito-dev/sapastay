"""add facility operating hours to the hotel profile
Revision ID: 0070_facility_hours
Revises: 0069_hotel_pricing_policy
Create Date: 2026-12-14 09:40:00.000000

"""
from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision = "0070_facility_hours"
down_revision = "0069_hotel_pricing_policy"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("clients", sa.Column("facility_hours", sa.Text(), nullable=False, server_default=""))


def downgrade() -> None:
    op.drop_column("clients", "facility_hours")
