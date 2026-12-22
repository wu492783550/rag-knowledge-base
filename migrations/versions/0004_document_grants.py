"""Document-specific read access within an authorized knowledge base."""
import sqlalchemy as sa
from alembic import op

from rag_api.retrieval.modes import term_keys_v1

revision = '0004_document_grants'
down_revision = '0003_management_modes'
branch_labels = None
depends_on = None


def upgrade():
    ident = sa.String(36, collation='utf8mb4_bin')
    op.add_column('documents', sa.Column('restricted', sa.Boolean(), server_default='0', nullable=False))
    op.create_table(
        'document_grants',
        sa.Column('id', ident, primary_key=True),
        sa.Column('workspace_id', ident, sa.ForeignKey('workspaces.id'), nullable=False),
        sa.Column('document_id', ident, sa.ForeignKey('documents.id'), nullable=False),
        sa.Column('subject_type', sa.String(10), nullable=False),
        sa.Column('subject_id', sa.String(36), nullable=False),
        sa.UniqueConstraint('document_id', 'subject_type', 'subject_id'),
        mysql_engine='InnoDB', mysql_charset='utf8mb4',
    )
    op.create_index('ix_document_grants_workspace_id', 'document_grants', ['workspace_id'])
    terms = op.create_table(
        'chunk_terms',
        sa.Column('term', sa.BINARY(32), primary_key=True),
        sa.Column('chunk_id', ident, sa.ForeignKey('chunks.id', ondelete='CASCADE'), primary_key=True),
        mysql_engine='InnoDB', mysql_charset='utf8mb4',
    )
    op.create_index('ix_chunk_terms_chunk_id', 'chunk_terms', ['chunk_id'])
    chunks = sa.table('chunks', sa.column('id'), sa.column('text'), sa.column('location', sa.JSON()))
    conn = op.get_bind()
    cursor = ''
    while True:
        rows = conn.execute(sa.select(chunks).where(chunks.c.id > cursor)
                            .order_by(chunks.c.id).limit(50)).all()
        if not rows:
            break
        postings = [{'term': term, 'chunk_id': row.id} for row in rows
                    for term in term_keys_v1((row.location or {}).get('qa', {}).get('question', '') +
                                             ' ' + row.text)]
        if postings:
            conn.execute(terms.insert(), postings)
        cursor = rows[-1].id


def downgrade():
    op.drop_table('chunk_terms')
    op.drop_table('document_grants')
    op.drop_column('documents', 'restricted')
