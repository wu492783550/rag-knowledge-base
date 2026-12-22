"""Pin optional embedding and rerank configuration revisions per knowledge base."""
import sqlalchemy as sa
from alembic import op

revision = '0014_kb_models'
down_revision = '0013_model_selection'
branch_labels = None
depends_on = None


def upgrade():
    for purpose in ('embedding', 'rerank'):
        field = purpose + '_model_id'
        op.add_column('knowledge_bases', sa.Column(field, sa.String(36, collation='utf8mb4_bin')))
        op.create_foreign_key('fk_kb_' + purpose, 'knowledge_bases', 'model_profiles', [field], ['id'])


def downgrade():
    for purpose in ('embedding', 'rerank'):
        op.drop_constraint('fk_kb_' + purpose, 'knowledge_bases', type_='foreignkey')
        op.drop_column('knowledge_bases', purpose + '_model_id')
