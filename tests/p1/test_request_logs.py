from uuid import uuid4

from fastapi.testclient import TestClient

from rag_api.main import create_app

LOGS = '/api/v1/request-logs'


def test_request_log_filters_by_trace_and_redacts_request_data(authenticated):
    clients, users = authenticated
    client = clients['admin']
    marker = uuid4().hex
    request = client.get('/api/v1/auth/session', params={'secret': marker},
                         headers={'x-trace-id': marker})
    trace = request.headers['x-trace-id']
    assert trace != marker

    result = client.get(LOGS, params={'trace_id': trace, 'method': 'GET', 'status_code': 200,
                                     'route': '/auth/session', 'user_id': users['admin'].id})
    assert result.status_code == 200
    page = result.json()
    assert page['total'] == 1
    entry, = page['items']
    assert entry['trace_id'] == trace
    assert entry['route'] == '/api/v1/auth/session'
    assert entry['user_id'] == users['admin'].id
    assert entry['duration_ms'] >= 0
    assert marker not in result.text
    assert client.get(LOGS, params={'trace_id': trace, 'status_code': 500}).json()['total'] == 0
    assert client.get(LOGS, params={'trace_id': trace, 'started_from': '2099-01-01T00:00:00Z'}).json()['total'] == 0


def test_log_query_checks_workspace_and_capability(authenticated):
    from rag_api.db import session_scope
    from rag_api.models import RequestLog, Workspace, utcnow

    clients, users = authenticated
    trace = uuid4().hex
    with session_scope() as db:
        other = Workspace(name='request-log-other-' + trace)
        db.add(other)
        db.flush()
        assert other.id != users['admin'].workspace_id
        db.add(RequestLog(trace_id=trace, workspace_id=other.id, started_at=utcnow(),
                          method='GET', route='/api/v1/health', status_code=200, duration_ms=1))

    assert clients['reader'].get(LOGS).status_code == 403
    assert clients['admin'].get(LOGS, params={'trace_id': trace}).json()['total'] == 0
    with TestClient(create_app()) as anonymous:
        assert anonymous.get(LOGS).status_code == 401


def test_logs_include_early_upload_rejection_unknown_route_and_server_error(authenticated):
    clients, _ = authenticated
    app = create_app()

    @app.get('/api/v1/log-test-error', openapi_extra={'x-access': 'public'})
    def fail():
        raise RuntimeError('secret-exception-detail')

    secret = uuid4().hex
    with TestClient(app) as anonymous:
        rejected = anonymous.post('/api/v1/knowledge-bases/' + secret + '/documents',
                                  content=secret)
        unknown = anonymous.get('/api/v1/unknown/' + secret)
        failure = anonymous.get('/api/v1/log-test-error')
    for response, status, route in (
        (rejected, 401, '/api/v1/knowledge-bases/{kb_id}/documents'),
        (unknown, 404, '(unmatched)'),
        (failure, 500, '/api/v1/log-test-error'),
    ):
        trace = response.headers['x-trace-id']
        assert response.status_code == status
        assert response.json()['trace_id'] == trace
        result = clients['admin'].get(LOGS, params={'trace_id': trace})
        entry, = result.json()['items']
        assert (entry['status_code'], entry['route'], entry['user_id']) == (status, route, None)
        assert secret not in result.text
        assert 'secret-exception-detail' not in result.text
