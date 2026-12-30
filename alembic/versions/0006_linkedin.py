"""Owner-bound LinkedIn basic-profile OAuth; no retained provider tokens."""
from alembic import op
import sqlalchemy as sa
revision = "0006_linkedin"
down_revision = "0005_github"
branch_labels = None
depends_on = None

def upgrade():
    op.create_table("linkedin_authorizations",
        sa.Column("state_hash", sa.String(64), primary_key=True),
        sa.Column("user_uid", sa.String(128), sa.ForeignKey("users.uid", ondelete="CASCADE"), nullable=False, unique=True),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False))
    op.create_table("linkedin_profiles",
        sa.Column("user_uid", sa.String(128), sa.ForeignKey("users.uid", ondelete="CASCADE"), primary_key=True),
        sa.Column("subject", sa.String(255), nullable=False),
        sa.Column("name", sa.String(240), nullable=False),
        sa.Column("connected_at", sa.DateTime(timezone=True), nullable=False))

def downgrade():
    op.drop_table("linkedin_profiles")
    op.drop_table("linkedin_authorizations")
