"""Preserve the selected default independently of model revision creation."""
import sqlalchemy as sa
from alembic import op

revision = '0013_model_selection'
down_revision = '0012_upload_publication'
branch_labels = None
depends_on = None


def upgrade():
    op.add_column('model_profiles', sa.Column('is_current', sa.Boolean(), nullable=False, server_default='1'))
    op.add_column('model_profiles', sa.Column('is_default', sa.Boolean(), nullable=False, server_default='0'))
    op.execute('''
        UPDATE model_profiles p JOIN (
            SELECT id,
                ROW_NUMBER() OVER (PARTITION BY workspace_id, purpose, BINARY model
                                   ORDER BY created_at DESC, id DESC) AS model_rank,
                ROW_NUMBER() OVER (PARTITION BY workspace_id, purpose
                                   ORDER BY created_at DESC, id DESC) AS purpose_rank
            FROM model_profiles
        ) ranked ON ranked.id = p.id
        SET p.is_current = (ranked.model_rank = 1), p.is_default = (ranked.purpose_rank = 1)
    ''')


def downgrade():
    op.drop_column('model_profiles', 'is_default')
    op.drop_column('model_profiles', 'is_current')
