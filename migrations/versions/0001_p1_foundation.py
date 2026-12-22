"""P1 identity, content, sessions, durable jobs and upload idempotency.

Revision ID: 0001_p1
Revises:
"""
import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.mysql import DATETIME

revision = '0001_p1'
down_revision = None
branch_labels = None
depends_on = None


def upgrade():
    # Frozen P1 schema: future model edits must never change an existing revision.
    def table(name, *columns, scoped=True, constraints=()):
        base = [sa.Column('id', sa.String(36, collation='utf8mb4_bin'), primary_key=True)]
        if scoped:
            base.append(sa.Column('workspace_id', sa.String(36, collation='utf8mb4_bin'),
                                  sa.ForeignKey('workspaces.id'), nullable=False))
        op.create_table(name, *base, *columns, *constraints,
                        mysql_engine='InnoDB', mysql_charset='utf8mb4')
        if scoped:
            op.create_index(f'ix_{name}_workspace_id', name, ['workspace_id'])

    def text(name, length=255, nullable=False, unique=False):
        return sa.Column(name, sa.String(length), nullable=nullable, unique=unique)

    def ref(name, target, unique=False):
        return sa.Column(name, sa.String(36, collation='utf8mb4_bin'),
                         sa.ForeignKey(target), nullable=False, unique=unique)

    def date(name, nullable=True):
        return sa.Column(name, DATETIME(fsp=6), nullable=nullable)

    table('workspaces', text('name', 200), scoped=False)
    table('users', sa.Column('username', sa.String(100, collation='utf8mb4_bin'), nullable=False, unique=True),
          text('password_hash'), text('role', 30), sa.Column('active', sa.Boolean(), nullable=False),
          constraints=[sa.CheckConstraint("role IN ('admin','maintainer','member','evaluator')", name='ck_user_role')])
    table('groups', text('name', 200), constraints=[sa.UniqueConstraint('workspace_id', 'name')])
    table('group_members', ref('group_id', 'groups.id'), ref('user_id', 'users.id'),
          constraints=[sa.UniqueConstraint('group_id', 'user_id')])
    table('sessions', ref('user_id', 'users.id'), text('token_hash', 64, unique=True),
          text('csrf_token', 64), date('expires_at', False))
    table('knowledge_bases', text('name', 200), sa.Column('description', sa.Text(), nullable=False), date('deleted_at'))
    table('kb_grants', ref('kb_id', 'knowledge_bases.id'), text('subject_type', 10),
          text('subject_id', 36), text('access', 10), constraints=[
              sa.UniqueConstraint('kb_id', 'subject_type', 'subject_id'),
              sa.CheckConstraint("subject_type IN ('user','group')", name='ck_grant_subject'),
              sa.CheckConstraint("access IN ('read','maintain')", name='ck_grant_access')])
    table('documents', ref('kb_id', 'knowledge_bases.id'), text('filename'), date('deleted_at'))
    table('document_versions', ref('document_id', 'documents.id'), text('content_hash', 64),
          text('original_key'), text('parser_version', 80), text('chunker_version', 80),
          text('status', 30), date('created_at', False), constraints=[
              sa.UniqueConstraint('document_id', 'content_hash', 'parser_version', 'chunker_version')])
    table('chunks', ref('version_id', 'document_versions.id'), sa.Column('ordinal', sa.Integer(), nullable=False),
          sa.Column('text', sa.Text(), nullable=False), sa.Column('location', sa.JSON(), nullable=False),
          sa.Column('heading_path', sa.JSON(), nullable=False), text('text_hash', 64),
          constraints=[sa.UniqueConstraint('version_id', 'ordinal')])
    table('ingestion_jobs', ref('version_id', 'document_versions.id', unique=True), text('status', 30),
          sa.Column('attempts', sa.Integer(), nullable=False), text('error_code', 80, nullable=True),
          text('lease_token', 64, nullable=True), date('lease_until'), text('trace_id', 64),
          sa.Column('retryable', sa.Boolean(), nullable=False), date('next_attempt_at'))
    table('outbox_events', ref('job_id', 'ingestion_jobs.id'), date('published_at'),
          sa.Column('publish_attempts', sa.Integer(), nullable=False), text('last_error', 80, nullable=True))
    table('upload_requests', ref('user_id', 'users.id'), ref('kb_id', 'knowledge_bases.id'),
          sa.Column('key', sa.String(128, collation='utf8mb4_bin'), nullable=False), text('fingerprint', 64),
          ref('document_id', 'documents.id'), ref('version_id', 'document_versions.id'),
          ref('job_id', 'ingestion_jobs.id'), constraints=[sa.UniqueConstraint('workspace_id', 'user_id', 'kb_id', 'key')])


def downgrade():
    for name in ('upload_requests', 'outbox_events', 'ingestion_jobs', 'chunks', 'document_versions',
                 'documents', 'kb_grants', 'knowledge_bases', 'sessions', 'group_members', 'groups',
                 'users', 'workspaces'):
        op.drop_table(name)
