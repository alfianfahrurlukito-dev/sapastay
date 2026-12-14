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


# contract: reviewed. Only the constraint goes: no column, type or row changes,
# and every user_id already stored is an agency user id that still exists, so
# the previous release keeps reading and writing the same values unchanged. It
# never needed the FK to resolve the actor (it looked the user up itself), and
# the portal writes portal-user ids only on installations that ran this.
def upgrade() -> None:
    # 0035 created the FK without an explicit name, so Postgres named it
    # `social_oauth_states_user_id_fkey`. Look the real name up instead of
    # assuming one: a wrong name here aborts the whole migration.
    bind = op.get_bind()
    names = bind.execute(
        sa.text(
            "SELECT c.conname FROM pg_constraint c "
            "JOIN pg_class t ON t.oid = c.conrelid "
            "JOIN pg_namespace n ON n.oid = t.relnamespace "
            "WHERE c.contype = 'f' AND t.relname = 'social_oauth_states' "
            "AND n.nspname = current_schema() "
            "AND c.confrelid = 'users'::regclass"
        )
    ).scalars().all()
    for name in names:
        op.drop_constraint(name, "social_oauth_states", type_="foreignkey")


def downgrade() -> None:
    op.create_foreign_key(
        "fk_social_oauth_states_user_id",
        "social_oauth_states",
        "users",
        ["user_id"],
        ["id"],
        ondelete="CASCADE",
    )
