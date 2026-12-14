"""let a portal user be the actor of a social OAuth state

social_oauth_states.user_id pointed at users.id, so only an agency user could
start an Instagram/Messenger connection. The portal now connects channels
itself (0071), and its sessions name a PortalUser, not a User. The column
stays an indexed actor id — agency user or portal user — and the state row
still binds agency, client and agent, which is what scopes the flow.
Revision ID: 0071_oauth_state_portal_actor
Revises: 0070_facility_hours
Create Date: 2026-12-14 10:15:00.000000

"""
from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision = "0071_oauth_state_portal_actor"
down_revision = "0070_facility_hours"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.drop_constraint("fk_social_oauth_states_user_id", "social_oauth_states", type_="foreignkey")


def downgrade() -> None:
    op.create_foreign_key(
        "fk_social_oauth_states_user_id",
        "social_oauth_states",
        "users",
        ["user_id"],
        ["id"],
        ondelete="CASCADE",
    )
