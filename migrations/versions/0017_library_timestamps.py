"""Record knowledge-base creation and document publication times in UTC."""
import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.mysql import DATETIME

revision = '0017_library_timestamps'
down_revision = '0016_pdf_review'
branch_labels = None
depends_on = None


def upgrade():
    op.add_column('knowledge_bases', sa.Column('created_at', DATETIME(fsp=6), nullable=True))
    op.add_column('documents', sa.Column('published_at', DATETIME(fsp=6), nullable=True))


def downgrade():
    op.drop_column('documents', 'published_at')
    op.drop_column('knowledge_bases', 'created_at')
