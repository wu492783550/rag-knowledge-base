"""Isolated keyword search baseline with synthetic, pre-indexed MySQL rows."""
import hashlib
import json
import time
from concurrent.futures import ThreadPoolExecutor
from contextlib import ExitStack
from threading import Barrier, Thread
from uuid import uuid4

import httpx
import uvicorn
from sqlalchemy import insert, update

from rag_api.db import session_scope
from rag_api.main import create_app
from rag_api.models import (
    Chunk,
    ChunkTerm,
    Document,
    DocumentVersion,
    IndexGeneration,
    KBGrant,
    KnowledgeBase,
    User,
    Workspace,
)
from rag_api.retrieval.modes import term_keys_v1
from rag_api.security import hash_password
from rag_api.settings import get_settings


def seed():
    if get_settings().mysql.database != 'rag_p1_test':
        raise RuntimeError('Requires isolated rag_p1_test')
    password = uuid4().hex
    hashed = hash_password(password)
    with session_scope() as db:
        workspace = Workspace(name='capacity-' + uuid4().hex)
        db.add(workspace)
        db.flush()
        scope = dict(workspace_id=workspace.id)
        kb = KnowledgeBase(**scope, name='容量测试')
        users = [User(**scope, username=uuid4().hex, password_hash=hashed) for _ in range(100)]
        db.add_all([kb, *users])
        db.flush()
        db.add_all([KBGrant(**scope, kb_id=kb.id, subject_type='user',
                            subject_id=u.id, access='read') for u in users])
        for start in range(0, 10000, 250):
            docs, versions, gens, chunks, terms, active = [], [], [], [], [], []
            for i in range(start, start + 250):
                doc, version, gen = (str(uuid4()) for _ in range(3))
                docs.append(dict(**scope, id=doc, kb_id=kb.id, filename=f'{i}.txt'))
                versions.append(dict(**scope, id=version, document_id=doc, original_key=doc,
                                     content_hash=hashlib.sha256(doc.encode()).hexdigest(),
                                     status='preview_ready'))
                gens.append(dict(**scope, id=gen, version_id=version, profile='capacity',
                                 indexed_chunks=10, status='ready'))
                active.append(dict(id=doc, active_generation_id=gen))
                for n in range(11):
                    key = str(uuid4())
                    text = f'policy{i} clause{n}'
                    chunks.append(dict(**scope, id=key, version_id=version, ordinal=n,
                                       text=text, text_hash=hashlib.sha256(text.encode()).hexdigest()))
                    terms.extend(dict(term=t, chunk_id=key) for t in term_keys_v1(text))
            for table, values in [(Document, docs), (DocumentVersion, versions),
                                  (IndexGeneration, gens), (Chunk, chunks), (ChunkTerm, terms)]:
                db.execute(insert(table), values)
            db.execute(update(Document), active)
        return kb.id, [u.username for u in users], password


def main():
    kb, names, password = seed()
    print('Seeded', kb, flush=True)
    barrier = Barrier(10, timeout=30)
    with ExitStack() as stack:
        server = uvicorn.Server(uvicorn.Config(
            create_app(), host='127.0.0.1', port=0, access_log=False, log_level='error',
        ))
        thread = Thread(target=server.run, daemon=True)
        thread.start()
        stack.callback(thread.join, 10)
        stack.callback(setattr, server, 'should_exit', True)
        deadline = time.monotonic() + 30
        while not server.started:
            if not thread.is_alive() or time.monotonic() > deadline:
                raise RuntimeError('Isolated API startup failed')
            time.sleep(0.05)
        port = server.servers[0].sockets[0].getsockname()[1]
        clients = []
        for name in names[:10]:
            client = stack.enter_context(httpx.Client(
                base_url=f'http://127.0.0.1:{port}', trust_env=False, timeout=30,
            ))
            login = client.post('/api/v1/auth/login', json=dict(username=name, password=password),
                                headers={'Origin': get_settings().allowed_origins[0]})
            login.raise_for_status()
            client.headers['X-CSRF-Token'] = login.json()['csrf_token']
            stack.callback(client.post, '/api/v1/auth/logout')
            clients.append(client)

        def run(worker):
            samples = []
            barrier.wait()
            for n in range(11):
                query = f'policy{(worker * 11 + n) * 89}'
                start = time.perf_counter()
                result = clients[worker].post(f'/api/v1/knowledge-bases/{kb}/search',
                                              json=dict(query=query, mode='keyword', limit=10))
                elapsed = time.perf_counter() - start
                items = result.json().get('items', [])
                ok = len(items) == 10 and all(i['text'].split()[0] == query for i in items)
                samples.append((elapsed, result.status_code == 200 and ok))
            return samples

        with ThreadPoolExecutor(10) as pool:
            batches = list(pool.map(run, range(10)))
        initial = [batch[0] for batch in batches]
        samples = sorted(s for batch in batches for s in batch[1:])
        combined = sorted(initial + samples)
        print(json.dumps(dict(first_wave=[round(t, 4) for t, _ in initial],
                              total_requests=len(combined), combined_p95=combined[104][0])))
        errors = sum(not ok for _, ok in combined)
        print(json.dumps(dict(requests=len(samples), errors=errors, p50=samples[49][0],
                              p95=samples[94][0], max=samples[-1][0])))
        return int(errors > 0 or samples[94][0] > 2 or combined[104][0] > 2)


if __name__ == '__main__':
    raise SystemExit(main())
