from fastapi.testclient import TestClient

from rag_api.main import create_app


def test_anonymous_session_is_rejected():
    with TestClient(create_app()) as client:
        response = client.get('/api/v1/auth/session')
    assert response.status_code == 401
    assert response.json()['error']['code'] == 'unauthorized'


def test_login_origin_is_required():
    with TestClient(create_app()) as client:
        response = client.post('/api/v1/auth/login', json={'username': 'nobody', 'password': 'wrong'})
    assert response.status_code == 403


def test_anonymous_chunked_upload_is_rejected_before_body_consumption():
    consumed = []
    def body():
        consumed.append(True)
        yield b'x' * (2 * 1024 * 1024)
    with TestClient(create_app()) as client:
        response = client.post('/api/v1/knowledge-bases/unknown/documents', content=body(),
                               headers={'Content-Type': 'multipart/form-data; boundary=upload'})
    assert response.status_code == 401
    assert consumed == []


def test_session_csrf_and_logout(authenticated):
    clients, _ = authenticated
    client = clients['admin']
    assert client.get('/api/v1/auth/session').status_code == 200
    token = client.headers.pop('X-CSRF-Token')
    assert client.post('/api/v1/knowledge-bases', json={'name': 'blocked'}).status_code == 403
    client.headers['X-CSRF-Token'] = token
    assert client.post('/api/v1/auth/logout').status_code == 204
    assert client.get('/api/v1/auth/session').status_code == 401


def test_expired_session_is_rejected(authenticated):
    from datetime import timedelta

    from sqlalchemy import update

    from rag_api.db import session_scope
    from rag_api.models import Session, utcnow
    clients, users = authenticated
    with session_scope() as db:
        db.execute(update(Session).where(Session.user_id == users['admin'].id)
                   .values(expires_at=utcnow() - timedelta(seconds=1)))
    assert clients['admin'].get('/api/v1/auth/session').status_code == 401


def test_login_throttle_and_wrong_password(identity_data):
    from rag_api.settings import get_settings
    users, _ = identity_data
    client = TestClient(create_app())
    for _ in range(10):
        response = client.post('/api/v1/auth/login',
            json={'username': users['reader'].username, 'password': 'incorrect'},
            headers={'Origin': get_settings().allowed_origins[0]})
        assert response.status_code == 401
        assert response.json()['error']['code'] == 'invalid_credentials'
    response = client.post('/api/v1/auth/login',
        json={'username': users['reader'].username, 'password': 'incorrect'},
        headers={'Origin': get_settings().allowed_origins[0]})
    assert response.status_code == 429
    assert response.json()['error']['code'] == 'quota_exceeded'
