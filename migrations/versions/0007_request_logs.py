"""Store normalized HTTP request metadata for trace lookup."""
import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.mysql import DATETIME

revision = '0007_request_logs'
down_revision = '0006_document_lifecycle'
branch_labels = None
depends_on = None


def upgrade():
    op.create_table(
        'request_logs',
        sa.Column('trace_id', sa.String(32), primary_key=True),
        sa.Column('workspace_id', sa.String(36, collation='utf8mb4_bin')),
        sa.Column('user_id', sa.String(36, collation='utf8mb4_bin')),
        sa.Column('started_at', DATETIME(fsp=6), nullable=False),
        sa.Column('method', sa.String(8), nullable=False),
        sa.Column('route', sa.String(255), nullable=False),
        sa.Column('status_code', sa.Integer(), nullable=False),
        sa.Column('duration_ms', sa.Integer(), nullable=False),
        sa.Column('error_code', sa.String(64)),
    )
    op.create_index('ix_request_logs_workspace_time', 'request_logs',
                    ['workspace_id', 'started_at', 'trace_id'])
    op.create_index('ix_request_logs_workspace_user_time', 'request_logs',
                    ['workspace_id', 'user_id', 'started_at'])


def downgrade():
    op.drop_table('request_logs')
