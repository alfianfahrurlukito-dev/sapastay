"""add hotel profile fields to clients (property type, address, description,
check-in/out, room count, category, facilities, parking, maps, OTA links)
Revision ID: 0068_hotel_profile
Revises: 0067_client_trial
Create Date: 2026-12-14 08:30:00.000000

"""
from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision = "0068_hotel_profile"
down_revision = "0067_client_trial"
branch_labels = None
depends_on = None


def upgrade() -> None:
    # Add new columns with defaults so existing clients don't break.
    op.add_column("clients", sa.Column("property_type", sa.String(length=60), nullable=False, server_default=""))
    op.add_column("clients", sa.Column("address", sa.String(length=512), nullable=False, server_default=""))
    op.add_column("clients", sa.Column("description", sa.Text(), nullable=False, server_default=""))
    op.add_column("clients", sa.Column("check_in_time", sa.String(length=10), nullable=False, server_default=""))
    op.add_column("clients", sa.Column("check_out_time", sa.String(length=10), nullable=False, server_default=""))
    op.add_column("clients", sa.Column("room_count", sa.Integer(), nullable=False, server_default="0"))
    op.add_column("clients", sa.Column("room_category", sa.String(length=120), nullable=False, server_default=""))
    op.add_column("clients", sa.Column("facilities", sa.JSON(), nullable=False, server_default="[]"))
    op.add_column("clients", sa.Column("has_parking", sa.Boolean(), nullable=False, server_default="false"))
    op.add_column("clients", sa.Column("google_maps_url", sa.String(length=512), nullable=True))
    op.add_column("clients", sa.Column("ota_links", sa.JSON(), nullable=False, server_default="{}"))


def downgrade() -> None:
    op.drop_column("clients", "ota_links")
    op.drop_column("clients", "google_maps_url")
    op.drop_column("clients", "has_parking")
    op.drop_column("clients", "facilities")
    op.drop_column("clients", "room_category")
    op.drop_column("clients", "room_count")
    op.drop_column("clients", "check_out_time")
    op.drop_column("clients", "check_in_time")
    op.drop_column("clients", "description")
    op.drop_column("clients", "address")
    op.drop_column("clients", "property_type")
