"""External sign-in identities (Google OAuth)."""
from alembic import op
import sqlalchemy as sa
from app.db.migration_helpers import create_table_unless_matching
revision='q61218oauth'
down_revision='p61011market'
branch_labels=None
depends_on=None

def upgrade():
    create_table_unless_matching(op,'oauth_accounts',sa.Column('id',sa.Integer(),primary_key=True),
        sa.Column('provider',sa.String(),nullable=False),sa.Column('subject',sa.String(),nullable=False),
        sa.Column('user_id',sa.Integer(),sa.ForeignKey('users.id'),nullable=False,index=True),
        sa.Column('email',sa.String(),nullable=True),sa.Column('created_at',sa.DateTime(timezone=True),server_default=sa.func.now()),
        sa.UniqueConstraint('provider','subject',name='uq_oauth_provider_subject'))

def downgrade():
    op.drop_table('oauth_accounts')
