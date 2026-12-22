from uuid import uuid4


def create_kb(client):
    response = client.post('/api/v1/knowledge-bases', json={'name': 'P1 knowledge', 'description': 'private'})
    assert response.status_code == 201, response.text
    return response.json()['id']


def test_no_implicit_admin_acl_and_feature_permission(authenticated):
    clients, _ = authenticated
    kb_id = create_kb(clients['maintainer'])
    assert clients['admin'].get(f'/api/v1/knowledge-bases/{kb_id}').status_code == 404
    assert clients['reader'].get(f'/api/v1/knowledge-bases/{kb_id}').status_code == 404
    assert clients['reader'].post('/api/v1/knowledge-bases', json={'name': 'denied'}).status_code == 403
    assert clients['admin'].get('/api/v1/knowledge-bases').json()['total'] == 0


def test_group_revocation_immediately_hides_all_content(authenticated):
    clients, users = authenticated
    maintainer, admin, reader = clients['maintainer'], clients['admin'], clients['reader']
    kb_id = create_kb(maintainer)
    group = admin.post('/api/v1/groups', json={'name': 'Readers ' + uuid4().hex}).json()
    added = admin.put(f"/api/v1/groups/{group['id']}/members", json={'revision': group['revision'], 'member_ids': [users['reader'].id]})
    assert added.status_code == 200
    assert maintainer.put(f'/api/v1/knowledge-bases/{kb_id}/grants', json={'revision': maintainer.get(f'/api/v1/knowledge-bases/{kb_id}/grants').json()['revision'], 'grants': [
        {'subject_type': 'user', 'subject_id': users['maintainer'].id, 'access': 'maintain'},
        {'subject_type': 'group', 'subject_id': group['id'], 'access': 'read'},
    ]}).status_code == 200
    uploaded = maintainer.post(f'/api/v1/knowledge-bases/{kb_id}/documents',
        files={'file': ('sample.txt', b'Private original content')},
        headers={'Idempotency-Key': uuid4().hex})
    assert uploaded.status_code == 202, uploaded.text
    payload = uploaded.json()
    version_id, job_id = payload['version_id'], payload['job_id']
    assert reader.get(f'/api/v1/versions/{version_id}/source').content == b'Private original content'
    assert reader.get(f'/api/v1/jobs/{job_id}').status_code == 200
    assert reader.get(f'/api/v1/jobs/{job_id}').json()['can_cancel'] is False
    assert reader.get(f'/api/v1/versions/{version_id}/chunks').status_code == 200
    members_url = f"/api/v1/groups/{group['id']}/members"
    assert admin.put(members_url, json={
        'revision': added.json()['revision'], 'member_ids': [],
    }).status_code == 200
    assert admin.put(members_url, json=added.json()).status_code == 409
    for path in [f'knowledge-bases/{kb_id}', f'jobs/{job_id}',
                 f'versions/{version_id}/chunks', f'versions/{version_id}/source']:
        assert reader.get('/api/v1/' + path).status_code == 404


def test_upload_idempotency_conflict_and_version_reuse(authenticated):
    clients, _ = authenticated
    client = clients['maintainer']
    kb = create_kb(client)
    key = uuid4().hex
    path = f'/api/v1/knowledge-bases/{kb}/documents'
    def upload(data, token):
        return client.post(path, files={'file': ('sample.md', data)}, headers={'Idempotency-Key': token})
    first = upload(b'# Same file', key)
    assert first.status_code == 202, first.text
    replay = upload(b'# Same file', key)
    assert replay.status_code == 202
    for field in ('document_id', 'version_id', 'job_id'):
        assert replay.json()[field] == first.json()[field]
    assert upload(b'# Different file', key).status_code == 409
    assert upload(b'# Same file', uuid4().hex).json()['version_id'] == first.json()['version_id']
    client.delete('/api/v1/documents/' + first.json()['document_id'])
    assert client.get('/api/v1/versions/' + first.json()['version_id'] + '/source').status_code == 404
    deleted_replay = upload(b'# Same file', key)
    assert deleted_replay.status_code == 409, deleted_replay.text
    assert deleted_replay.json()['error']['code'] == 'upload_document_deleted'
    replacement = upload(b'# Same file', uuid4().hex)
    assert replacement.status_code == 202, replacement.text
    assert replacement.json()['document_id'] != first.json()['document_id']
    assert client.get('/api/v1/versions/' + replacement.json()['version_id'] + '/source').content == b'# Same file'


def test_cancelled_upload_can_be_restarted_using_the_saved_version(authenticated):
    from rag_api.ingestion.service import process_job

    client = authenticated[0]['maintainer']
    reader = authenticated[0]['reader']
    kb = create_kb(client)
    path = f'/api/v1/knowledge-bases/{kb}/documents'
    original = b'# Guide\n\nThe original can be processed again.'
    key = uuid4().hex
    uploaded = client.post(path, files={'file': ('restart.md', original)}, headers={'Idempotency-Key': key})
    assert uploaded.status_code == 202
    version = uploaded.json()['version_id']
    job = '/api/v1/jobs/' + uploaded.json()['job_id']
    assert client.post(job + '/cancel').json()['status'] == 'cancelled'
    replay = client.post(path, files={'file': ('restart.md', original)}, headers={'Idempotency-Key': key})
    assert replay.json() == uploaded.json() | {'status': 'cancelled'}
    assert client.get(job).json()['can_retry']
    assert reader.post(job + '/retry').status_code == 404
    assert client.post(job + '/retry').json()['status'] == 'queued'
    assert client.post(job + '/retry').status_code == 409
    process_job(uploaded.json()['job_id'])
    assert client.get(job).json()['status'] == 'preview_ready'
    assert client.get(f'/api/v1/versions/{version}/chunks').json()['total'] == 1
    assert client.get(f'/api/v1/versions/{version}/source').content == original


def test_cross_workspace_grants_and_members_are_rejected(authenticated):
    from rag_api.db import session_scope
    from rag_api.models import User, Workspace
    clients, _ = authenticated
    with session_scope() as db:
        workspace = Workspace(name='Other workspace')
        db.add(workspace)
        db.flush()
        outsider = User(workspace_id=workspace.id, username=uuid4().hex,
                        password_hash='unusable', role='member')
        db.add(outsider)
        db.flush()
        outsider_id = outsider.id
    kb_id = create_kb(clients['maintainer'])
    response = clients['maintainer'].put(f'/api/v1/knowledge-bases/{kb_id}/grants', json={'revision': clients['maintainer'].get(f'/api/v1/knowledge-bases/{kb_id}/grants').json()['revision'], 'grants': [
        {'subject_type': 'user', 'subject_id': outsider_id, 'access': 'read'}]})
    assert response.status_code == 422
    group = clients['admin'].post('/api/v1/groups', json={'name': uuid4().hex}).json()
    response = clients['admin'].put(f"/api/v1/groups/{group['id']}/members", json={'revision': group['revision'], 'member_ids': [outsider_id]})
    assert response.status_code == 422


def test_object_store_failure_creates_no_document_or_job(authenticated):
    from sqlalchemy import func, select

    from rag_api.db import session_scope
    from rag_api.models import Document, IngestionJob
    from rag_api.settings import get_settings
    clients, _ = authenticated
    client = clients['maintainer']
    kb_id = create_kb(client)
    with session_scope() as db:
        jobs_before = db.scalar(select(func.count()).select_from(IngestionJob))
    config = get_settings().object_store
    original_bucket = config.bucket
    try:
        # Real S3 failure against a bucket that does not exist, without mocking storage.
        config.bucket = 'missing-' + uuid4().hex
        response = client.post(f'/api/v1/knowledge-bases/{kb_id}/documents',
            files={'file': ('sample.txt', b'Object write must fail')},
            headers={'Idempotency-Key': uuid4().hex})
    finally:
        config.bucket = original_bucket
    assert response.status_code == 500
    assert response.json()['error']['code'] == 'internal_error'
    with session_scope() as db:
        assert db.scalar(select(func.count()).select_from(Document).where(Document.kb_id == kb_id)) == 0
        assert db.scalar(select(func.count()).select_from(IngestionJob)) == jobs_before


def test_chunked_upload_body_limit_precedes_multipart_and_cleans_spool(authenticated, monkeypatch):
    import asyncio
    from pathlib import Path

    import httpx

    from rag_api.main import create_app
    from rag_api.settings import get_settings
    client = authenticated[0]['maintainer']
    kb_id = create_kb(client)
    monkeypatch.setattr(get_settings(), 'upload_max_bytes', 128 * 1024)
    temp_dir = Path('.local/tmp')
    before = set(temp_dir.iterdir())
    async def body():
        yield b'--upload\r\nContent-Disposition: form-data; name="file"; filename="sample.txt"\r\n\r\n'
        for _ in range(5):
            yield b'x' * 65536
        yield b'\r\n--upload--\r\n'
    async def upload():
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=create_app()),
                                    base_url='http://testserver', cookies=dict(client.cookies)) as transport:
            return await transport.post(f'/api/v1/knowledge-bases/{kb_id}/documents', content=body(),
                headers={'Content-Type': 'multipart/form-data; boundary=upload',
                         'Idempotency-Key': uuid4().hex,
                         'X-CSRF-Token': client.headers['X-CSRF-Token']})
    response = asyncio.run(upload())
    assert response.status_code == 413
    assert response.json()['error']['code'] == 'upload_too_large'
    assert response.json()['trace_id'] == response.headers['x-trace-id']
    assert set(temp_dir.iterdir()) == before


def test_upload_storage_wait_keeps_health_responsive(authenticated, monkeypatch):
    """A controlled delay wraps actual S3; stored bytes and DB result remain real."""
    import asyncio
    from threading import Event

    import httpx

    from rag_api.ingestion import storage
    from rag_api.main import create_app
    client = authenticated[0]['maintainer']
    kb_id = create_kb(client)
    real_store = storage.get_s3_client()
    started, release = Event(), Event()
    class DelayedStorage:
        def put_object(self, **kwargs):
            started.set()
            if not release.wait(timeout=5):
                raise TimeoutError('Storage gate was not released while request was active')
            return real_store.put_object(**kwargs)

        def __getattr__(self, name):
            return getattr(real_store, name)
    monkeypatch.setattr(storage, 'get_s3_client', DelayedStorage)
    async def exercise():
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=create_app()),
                                    base_url='http://testserver', cookies=dict(client.cookies)) as transport:
            pending = asyncio.create_task(transport.post(f'/api/v1/knowledge-bases/{kb_id}/documents',
                files={'file': ('latency.txt', b'Storage delay isolation')},
                headers={'Idempotency-Key': uuid4().hex, 'X-CSRF-Token': client.headers['X-CSRF-Token']}))
            try:
                assert await asyncio.to_thread(started.wait, 3)
                assert not release.is_set()
                health = await asyncio.wait_for(transport.get('/api/v1/health'), timeout=1)
                assert health.status_code == 200
                assert not pending.done(), 'Upload should still be waiting on storage'
            finally:
                release.set()
                result = await pending
            assert result.status_code == 202, result.text
    asyncio.run(exercise())


def test_empty_upload_body_returns_prompt_validation_error(authenticated):
    import asyncio
    from pathlib import Path

    import httpx

    from rag_api.main import create_app
    client = authenticated[0]['maintainer']
    kb_id = create_kb(client)
    temp_dir = Path('.local/tmp')
    before = {p.name for p in temp_dir.iterdir() if p.is_file()}
    async def exercise():
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=create_app()),
                                    base_url='http://testserver', cookies=dict(client.cookies)) as transport:
            response = await asyncio.wait_for(transport.post(
                f'/api/v1/knowledge-bases/{kb_id}/documents', content=b'',
                headers={'Content-Type': 'multipart/form-data; boundary=empty',
                         'Idempotency-Key': uuid4().hex,
                         'X-CSRF-Token': client.headers['X-CSRF-Token']}), timeout=2)
            assert response.status_code == 422
            assert response.json()['error']['code'] == 'validation_error'
    asyncio.run(exercise())
    assert {p.name for p in temp_dir.iterdir() if p.is_file()} == before


def test_stale_kb_grants_cannot_restore_access(authenticated):
    clients, users = authenticated
    owner = clients['maintainer']
    url = f'/api/v1/knowledge-bases/{create_kb(owner)}/grants'
    original = owner.get(url).json()
    assert owner.put(url, json={'grants': []}).status_code == 422
    reader = dict(subject_type='user', subject_id=users['reader'].id, access='read')
    stale = owner.put(url, json={**original, 'grants': [*original['grants'], reader]}).json()
    assert owner.put(url, json={**original, 'revision': stale['revision']}).status_code == 200
    assert owner.put(url, json=stale).status_code == 409
    assert owner.get(url).json() == original


def test_concurrent_membership_writers_only_one_commits(authenticated):
    from concurrent.futures import ThreadPoolExecutor
    from threading import Barrier

    clients, users = authenticated
    admin = clients['admin']
    group = admin.post('/api/v1/groups', json={'name': uuid4().hex}).json()
    path = f"/api/v1/groups/{group['id']}/members"
    barrier = Barrier(10, timeout=15)

    def submit(_):
        barrier.wait()
        return admin.put(path, json={
            'revision': group['revision'], 'member_ids': [users['reader'].id],
        }).status_code

    with ThreadPoolExecutor(10) as pool:
        statuses = sorted(pool.map(submit, range(10)))
    assert statuses == [200] + [409] * 9


def test_rechunk_original_guard_and_replay(authenticated):
    clients, _ = authenticated
    owner = clients['maintainer']
    kb = owner.post('/api/v1/knowledge-bases', json={'name': 'Rechunk'}).json()['id']
    path = f'/api/v1/knowledge-bases/{kb}/documents'
    files = {'file': ('manual.txt', b'Original')}
    original = owner.post(path, files=files, headers={'Idempotency-Key': 'upload'}).json()
    options = f"/api/v1/documents/{original['document_id']}/segment-settings"
    assert clients['reader'].get(options).status_code in (403, 404)
    assert owner.get(options).json()['rules'] is None
    form = {'source_version_id': original['version_id'], 'segment_rules': '{"length":100,"overlap":10}'}
    def submit(key, content=files):
        return owner.post(path, files=content, data=form, headers={'Idempotency-Key': key})
    assert submit('changed-bytes', {'file': ('manual.txt', b'Changed')}).status_code == 409
    updated = submit('rechunk')
    assert updated.status_code == 202
    assert updated.json()['version_id'] != original['version_id']
    assert submit('rechunk').json()['version_id'] == updated.json()['version_id']
    assert submit('outdated').status_code == 409
    saved = owner.get(options).json()
    assert saved['version_id'] == updated.json()['version_id']
    assert saved['rules']['length'] == 100
    owner.delete(f"/api/v1/documents/{original['document_id']}")
    assert submit('deleted').status_code == 404
    assert owner.get(path).json()['total'] == 0


def test_library_list_counts_visible_publications_and_preserves_publication_time(authenticated):
    from rag_api.db import session_scope
    from rag_api.models import Document, IndexGeneration
    from rag_api.retrieval.publication import set_publication

    clients, users = authenticated
    owner, reader = clients['maintainer'], clients['reader']
    kb = create_kb(owner)
    prefix = f'/api/v1/knowledge-bases/{kb}'
    def summary(client):
        return next(row for row in client.get('/api/v1/knowledge-bases').json()['items'] if row['id'] == kb)
    assert summary(owner)['created_at']
    assert summary(owner)['publication_status'] == 'unpublished'
    grants = [{'subject_type':'user', 'subject_id':users[role].id, 'access':access}
              for role, access in [('maintainer','maintain'), ('reader','read')]]
    assert owner.put(prefix+'/grants', json={'revision':owner.get(prefix+'/grants').json()['revision'],
                                              'grants':grants}).status_code == 200
    def upload(name):
        return owner.post(prefix+'/documents', files={'file':(name, b'example')},
                          headers={'Idempotency-Key':name}).json()
    first = upload('first.txt')
    assert summary(owner)['publication_status'] == 'publishing'
    from unittest.mock import patch

    from rag_api.retrieval import publication
    with session_scope() as db, patch.object(publication, 'configured'), patch.object(publication, 'fingerprint', return_value='library-test'):
        doc = db.get(Document, first['document_id'])
        gen = IndexGeneration(workspace_id=doc.workspace_id, version_id=first['version_id'], profile='library-test',status='ready')
        db.add(gen)
        db.flush()
        set_publication(db,doc,gen.id,None)
        stamp = doc.published_at
        set_publication(db,doc,gen.id,gen.id)
        assert doc.published_at == stamp
    assert summary(reader)['can_answer'] and summary(reader)['published_at']
    second = upload('internal.txt')
    with session_scope() as db:
        db.get(Document,second['document_id']).restricted = True
    assert summary(owner)['publication_status'] == 'partial'
    assert summary(reader)['publication_status'] == 'published'
    with session_scope() as db:
        db.get(Document,first['document_id']).disabled = True
    assert not summary(owner)['can_answer']
    assert summary(reader)['publication_status'] == 'unpublished' and summary(reader)['published_at'] is None
