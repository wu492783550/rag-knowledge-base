"""Real-service P1 fixtures. Never create or truncate tables using application credentials."""
from pathlib import Path
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient


@pytest.fixture
def p1_config(monkeypatch):
    path = Path('.local/test-app.json').resolve()
    if not path.exists():
        pytest.skip('Real P1 test application configuration not provisioned.')
    monkeypatch.setenv('RAG_CONFIG_FILE', str(path))
    from rag_api.db import get_engine
    from rag_api.settings import get_settings
    get_settings.cache_clear()
    get_engine.cache_clear()
    assert get_settings().mysql.database == 'rag_p1_test', 'Refuse nonisolated test database'
    yield
    get_engine().dispose()
    get_engine.cache_clear()
    get_settings.cache_clear()


@pytest.fixture
def identity_data(p1_config):
    from rag_api.db import session_scope
    from rag_api.models import User, Workspace
    from rag_api.security import hash_password
    password = 'P1-test-' + uuid4().hex
    users = {}
    with session_scope() as db:
        workspace = Workspace(name='test-' + uuid4().hex)
        db.add(workspace)
        db.flush()
        for label, role in [('admin', 'admin'), ('maintainer', 'maintainer'), ('reader', 'member')]:
            user = User(workspace_id=workspace.id, username=label + '-' + uuid4().hex,
                        password_hash=hash_password(password), role=role)
            db.add(user)
            db.flush()
            users[label] = user
    return users, password


@pytest.fixture
def authenticated(identity_data):
    from rag_api.main import create_app
    from rag_api.settings import get_settings
    users, password = identity_data
    clients = {}
    for label, user in users.items():
        client = TestClient(create_app())
        response = client.post('/api/v1/auth/login', json={'username': user.username, 'password': password},
                               headers={'Origin': get_settings().allowed_origins[0]})
        assert response.status_code == 200, response.text
        client.headers['X-CSRF-Token'] = response.json()['csrf_token']
        clients[label] = client
    yield clients, users
    for client in clients.values():
        client.post('/api/v1/auth/logout')
        client.close()


def pytest_collection_modifyitems(items):
    # Include indirect users of the isolated MySQL fixture.
    for item in items:
        if 'p1_config' in getattr(item, 'fixturenames', ()):
            item.add_marker(pytest.mark.integration)
