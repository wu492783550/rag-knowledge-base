"""Document availability and durable retention state."""
import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.mysql import DATETIME

revision = '0006_document_lifecycle'
down_revision = '0005_model_connection_fields'
branch_labels = None
depends_on = None


def upgrade():
    op.add_column('documents', sa.Column('disabled', sa.Boolean(), server_default='0', nullable=False))
    op.add_column('document_versions', sa.Column('dedupe_active', sa.Boolean(), server_default='1'))
    op.create_unique_constraint('uq_version_live_content', 'document_versions',
                                ['document_id', 'content_hash', 'parser_version', 'chunker_version', 'dedupe_active'])
    old = sa.inspect(op.get_bind()).get_unique_constraints('document_versions')
    original = ['document_id', 'content_hash', 'parser_version', 'chunker_version']
    op.drop_constraint(next(item['name'] for item in old if item['column_names'] == original),
                       'document_versions', type_='unique')
    for table in ('document_versions', 'index_generations'):
        op.add_column(table, sa.Column('retired_at', DATETIME(fsp=6)))
        op.add_column(table, sa.Column('cleanup_retry_at', DATETIME(fsp=6)))
        op.create_index(f'ix_{table}_retired_at', table, ['retired_at'])
    op.add_column('index_generations', sa.Column('collection', sa.String(255)))
    op.add_column('index_generations', sa.Column('qdrant_url', sa.String(500)))
    op.execute("""
        UPDATE document_versions v JOIN documents d ON v.document_id = d.id
        JOIN knowledge_bases k ON d.kb_id = k.id SET v.retired_at = UTC_TIMESTAMP(6)
        WHERE d.deleted_at IS NOT NULL OR k.deleted_at IS NOT NULL
    """)
    op.execute("""
        UPDATE index_generations g JOIN document_versions v ON g.version_id = v.id
        JOIN documents d ON v.document_id = d.id SET g.retired_at = UTC_TIMESTAMP(6)
        WHERE g.status IN ('ready', 'failed')
          AND (d.active_generation_id IS NULL OR d.active_generation_id <> g.id)
    """)


def downgrade():
    # Keep tombstones and their idempotency references. Multiple retired copies can now exist.
    raise RuntimeError('Restore a pre-lifecycle backup to downgrade this migration.')
