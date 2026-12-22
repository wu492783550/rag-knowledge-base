"""Immutable retrieval strategies and per-request execution metadata."""
import sqlalchemy as sa
from alembic import op

revision = '0008_retrieval_profiles'
down_revision = '0007_request_logs'
branch_labels = None
depends_on = None


def upgrade():
    op.create_table(
        'retrieval_profiles',
        sa.Column('id', sa.String(36, collation='utf8mb4_bin'), primary_key=True),
        sa.Column('kb_id', sa.String(36, collation='utf8mb4_bin'),
                  sa.ForeignKey('knowledge_bases.id'), nullable=False),
        sa.Column('revision', sa.Integer, nullable=False),
        sa.Column('name', sa.String(80), nullable=False),
        sa.Column('mode', sa.String(12), nullable=False),
        sa.Column('rerank', sa.Boolean, nullable=False),
        sa.Column('limit', sa.Integer, nullable=False),
        sa.Column('context_tokens', sa.Integer, nullable=False),
        sa.Column('allow_fallback', sa.Boolean, nullable=False),
        sa.Column('max_rounds', sa.Integer, nullable=False),
        sa.UniqueConstraint('kb_id', 'revision', name='uq_retrieval_profile_version'),
    )
    op.add_column('request_logs', sa.Column('retrieval', sa.JSON(), nullable=True))


def downgrade():
    op.drop_column('request_logs', 'retrieval')
    op.drop_table('retrieval_profiles')
