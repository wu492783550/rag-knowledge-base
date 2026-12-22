import pytest
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError

from rag_api.db import session_scope
from rag_api.models import Workspace


def test_real_mysql_transaction_rollback(p1_config):
    identity = None
    with pytest.raises(RuntimeError), session_scope() as db:
        workspace = Workspace(name='rolled back')
        db.add(workspace)
        db.flush()
        identity = workspace.id
        raise RuntimeError('rollback')
    with session_scope() as db:
        assert db.get(Workspace, identity) is None


def test_real_mysql_unique_constraint(identity_data):
    from rag_api.models import User
    users, _ = identity_data
    existing = users['admin']
    with pytest.raises(IntegrityError), session_scope() as db:
        db.add(User(workspace_id=existing.workspace_id, username=existing.username,
                    password_hash='invalid', role='member'))
        db.flush()
    with session_scope() as db:
        assert db.scalar(select(User.id).where(User.username == existing.username)) == existing.id


def test_real_mysql_foreign_key_constraint(p1_config):
    from uuid import uuid4

    from rag_api.models import User
    with pytest.raises(IntegrityError), session_scope() as db:
        db.add(User(workspace_id=str(uuid4()), username=uuid4().hex,
                    password_hash='not-a-credential', role='member'))
        db.flush()
