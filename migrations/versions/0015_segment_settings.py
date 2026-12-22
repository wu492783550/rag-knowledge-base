"""Freeze document segmentation and knowledge retrieval controls."""
import sqlalchemy as sa
from alembic import op

revision = '0015_segment_settings'
down_revision = '0014_kb_models'
branch_labels = None
depends_on = None


def upgrade():
    op.add_column('document_versions', sa.Column('segment_rules', sa.JSON()))
    for name in ('semantic_weight', 'score_threshold'):
        op.add_column('retrieval_profiles', sa.Column(name, sa.Float()))


def downgrade():
    for name in ('semantic_weight', 'score_threshold'):
        op.drop_column('retrieval_profiles', name)
    op.drop_column('document_versions', 'segment_rules')
