"""Persist a document's first publication request until its index is ready."""
import sqlalchemy as sa
from alembic import op

revision = '0011_first_publications'
down_revision = '0010_question_conversations'
branch_labels = None
depends_on = None


def upgrade():
    identifier = sa.String(36, collation='utf8mb4_bin')
    op.create_table(
        'first_publications',
        sa.Column('document_id', identifier, sa.ForeignKey('documents.id'), primary_key=True),
        sa.Column('generation_id', identifier, sa.ForeignKey('index_generations.id'), nullable=False),
        sa.Column('requested_by', identifier, sa.ForeignKey('users.id'), nullable=False),
        sa.Column('status', sa.String(20), nullable=False, index=True),
        sa.Column('error_code', sa.String(80), nullable=True),
    )


def downgrade():
    op.drop_table('first_publications')
