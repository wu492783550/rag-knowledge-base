"""Name and configure model connections without rewriting pinned profiles."""
import sqlalchemy as sa
from alembic import op

revision = '0005_model_connection_fields'
down_revision = '0004_document_grants'
branch_labels = None
depends_on = None


def upgrade():
    op.add_column('model_profiles', sa.Column('display_name', sa.String(255)))
    op.add_column('model_profiles', sa.Column('provider', sa.String(24), nullable=False,
                                             server_default='custom'))
    op.add_column('model_profiles', sa.Column('timeout_seconds', sa.Integer()))
    op.add_column('model_profiles', sa.Column('generation_max_tokens', sa.Integer()))


def downgrade():
    op.drop_column('model_profiles', 'generation_max_tokens')
    op.drop_column('model_profiles', 'timeout_seconds')
    op.drop_column('model_profiles', 'provider')
    op.drop_column('model_profiles', 'display_name')
