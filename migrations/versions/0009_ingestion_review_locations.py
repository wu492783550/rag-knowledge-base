"""Keep bounded review locations on failed ingestion jobs."""
import sqlalchemy as sa
from alembic import op

revision = '0009_ingestion_review_locations'
down_revision = '0008_retrieval_profiles'
branch_labels = None
depends_on = None


def upgrade():
    op.add_column('ingestion_jobs', sa.Column('review_locations', sa.JSON(), nullable=True))


def downgrade():
    op.drop_column('ingestion_jobs', 'review_locations')
