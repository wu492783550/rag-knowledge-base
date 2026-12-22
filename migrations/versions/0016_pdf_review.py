"""Record a maintainer's decision on an immutable PDF preview."""
import sqlalchemy as sa
from alembic import op

revision = '0016_pdf_review'
down_revision = '0015_segment_settings'
branch_labels = None
depends_on = None


def upgrade():
    op.add_column('ingestion_jobs', sa.Column('review_decision', sa.JSON(), nullable=True))


def downgrade():
    op.drop_column('ingestion_jobs', 'review_decision')
