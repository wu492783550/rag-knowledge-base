"""Durable index builds and atomic publication pointers."""
import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.mysql import DATETIME

revision = '0002_index_generations'
down_revision = '0001_p1'
branch_labels = None
depends_on = None


def upgrade():
    identifier = sa.String(36, collation='utf8mb4_bin')
    op.create_table(
        'index_generations',
        sa.Column('id', identifier, primary_key=True),
        sa.Column('workspace_id', identifier, sa.ForeignKey('workspaces.id'), nullable=False),
        sa.Column('version_id', identifier, sa.ForeignKey('document_versions.id'), nullable=False),
        sa.Column('profile', sa.String(64), nullable=False),
        sa.Column('status', sa.String(20), nullable=False),
        sa.Column('attempts', sa.Integer(), nullable=False),
        sa.Column('indexed_chunks', sa.Integer(), nullable=False),
        sa.Column('error_code', sa.String(80)),
        sa.Column('lease_token', sa.String(36)),
        sa.Column('lease_until', DATETIME(fsp=6)),
        sa.Column('dispatched_at', DATETIME(fsp=6)),
        mysql_engine='InnoDB', mysql_charset='utf8mb4',
    )
    for column in ('workspace_id', 'version_id', 'status'):
        op.create_index(f'ix_index_generations_{column}', 'index_generations', [column])
    op.add_column('documents', sa.Column('active_generation_id', identifier))
    op.create_foreign_key(
        'fk_documents_active_generation', 'documents', 'index_generations',
        ['active_generation_id'], ['id'],
    )


def downgrade():
    op.drop_constraint('fk_documents_active_generation', 'documents', type_='foreignkey')
    op.drop_column('documents', 'active_generation_id')
    op.drop_table('index_generations')
