"""Store upload publication intent before the index exists."""
import sqlalchemy as sa
from alembic import op

revision = '0012_upload_publication'
down_revision = '0011_first_publications'
branch_labels = None
depends_on = None


def upgrade():
    identifier = sa.String(36, collation='utf8mb4_bin')
    op.alter_column('first_publications', 'generation_id', existing_type=identifier, nullable=True)
    op.add_column('first_publications', sa.Column('target_version_id', identifier, nullable=True))
    op.add_column('first_publications', sa.Column('expected_generation_id', identifier, nullable=True))
    op.create_foreign_key('fk_publication_target_version', 'first_publications',
                          'document_versions', ['target_version_id'], ['id'])
    op.create_foreign_key('fk_publication_expected_index', 'first_publications',
                          'index_generations', ['expected_generation_id'], ['id'])


def downgrade():
    # Older workers cannot consume intents without an index or switch an existing version.
    op.execute('DELETE FROM first_publications WHERE generation_id IS NULL '
               'OR expected_generation_id IS NOT NULL')
    op.drop_constraint('fk_publication_expected_index', 'first_publications', type_='foreignkey')
    op.drop_constraint('fk_publication_target_version', 'first_publications', type_='foreignkey')
    op.drop_column('first_publications', 'expected_generation_id')
    op.drop_column('first_publications', 'target_version_id')
    op.alter_column('first_publications', 'generation_id',
                    existing_type=sa.String(36, collation='utf8mb4_bin'), nullable=False)
