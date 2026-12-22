"""Persist immutable provider profiles and the selected document mode."""
import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.mysql import DATETIME

revision = '0003_management_modes'
down_revision = '0002_index_generations'
branch_labels = None
depends_on = None


def upgrade():
    ident = sa.String(36, collation='utf8mb4_bin')
    op.create_table(
        'model_profiles',
        sa.Column('id', ident, primary_key=True),
        sa.Column('workspace_id', ident, sa.ForeignKey('workspaces.id'), nullable=False),
        sa.Column('purpose', sa.String(20), nullable=False),
        sa.Column('endpoint', sa.String(500), nullable=False),
        sa.Column('model', sa.String(255), nullable=False),
        sa.Column('revision', sa.String(100), nullable=False),
        sa.Column('dimensions', sa.Integer()),
        sa.Column('max_tokens', sa.Integer()),
        sa.Column('credentials', sa.Text()),
        sa.Column('created_at', DATETIME(fsp=6), nullable=False),
        mysql_engine='InnoDB', mysql_charset='utf8mb4',
    )
    op.create_index('ix_model_profiles_workspace_id', 'model_profiles', ['workspace_id'])
    op.add_column('document_versions', sa.Column('mode', sa.String(20), nullable=False,
                                                server_default='general'))
    for table, column, name in (
        ('document_versions', 'generation_model_id', 'fk_versions_generation_model'),
        ('index_generations', 'embedding_model_id', 'fk_indexes_embedding_model'),
    ):
        op.add_column(table, sa.Column(column, ident))
        op.create_foreign_key(name, table, 'model_profiles', [column], ['id'])


def downgrade():
    for table, column, name in (
        ('document_versions', 'generation_model_id', 'fk_versions_generation_model'),
        ('index_generations', 'embedding_model_id', 'fk_indexes_embedding_model'),
    ):
        op.drop_constraint(name, table, type_='foreignkey')
        op.drop_column(table, column)
    op.drop_column('document_versions', 'mode')
    op.drop_table('model_profiles')
