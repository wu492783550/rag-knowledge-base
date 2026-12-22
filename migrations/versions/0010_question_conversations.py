"""Persist private knowledge-base conversations and their evidence links."""
import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.mysql import DATETIME, TEXT

revision = '0010_question_conversations'
down_revision = '0009_ingestion_review_locations'
branch_labels = None
depends_on = None


def upgrade():
    op.create_table(
        'question_conversations',
        sa.Column('id', sa.String(36, collation='utf8mb4_bin'), primary_key=True),
        sa.Column('workspace_id', sa.String(36, collation='utf8mb4_bin'),
                  sa.ForeignKey('workspaces.id'), nullable=False, index=True),
        sa.Column('owner_id', sa.String(36, collation='utf8mb4_bin'), sa.ForeignKey('users.id'), nullable=False),
        sa.Column('kb_id', sa.String(36, collation='utf8mb4_bin'), sa.ForeignKey('knowledge_bases.id'), nullable=False),
        sa.Column('title', sa.String(100), nullable=False),
        sa.Column('updated_at', DATETIME(fsp=6), nullable=False),
        sa.Column('turn_count', sa.Integer(), nullable=False),
        sa.Index('ix_question_conversations_owner', 'owner_id', 'kb_id', 'updated_at', 'id'),
    )
    op.create_table(
        'question_turns',
        sa.Column('id', sa.String(36, collation='utf8mb4_bin'), primary_key=True),
        sa.Column('conversation_id', sa.String(36, collation='utf8mb4_bin'),
                  sa.ForeignKey('question_conversations.id', ondelete='CASCADE'), nullable=False),
        sa.Column('ordinal', sa.Integer(), nullable=False),
        sa.Column('question', TEXT(), nullable=False),
        sa.Column('answer', TEXT(), nullable=True),
        sa.Column('evidence_ids', sa.JSON(), nullable=False),
        sa.Column('citations', sa.JSON(), nullable=False),
        sa.Column('retrieval', sa.JSON(), nullable=False),
        sa.Column('trace_id', sa.String(32), nullable=False),
        sa.UniqueConstraint('conversation_id', 'ordinal', name='uq_question_turn_ordinal'),
    )


def downgrade():
    op.drop_table('question_turns')
    op.drop_table('question_conversations')
