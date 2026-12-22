"""Seed an isolated workspace through the application and run Promptfoo."""

import argparse
import io
import json
import os
import re
import subprocess
import sys
from contextlib import ExitStack
from pathlib import Path
from uuid import uuid4

from cases import corpus
from docx import Document
from fastapi.testclient import TestClient

from rag_api.db import session_scope
from rag_api.ingestion.service import process_job
from rag_api.main import create_app
from rag_api.models import User, Workspace
from rag_api.retrieval.service import build_index
from rag_api.security import hash_password
from rag_api.settings import get_settings

HERE = Path(__file__).resolve().parent
STRATEGIES = {'keyword': ('keyword', False), 'dense': ('dense', False),
              'hybrid': ('hybrid', False), 'hybrid-rerank': ('hybrid', True)}


def checked(response, status=200):
    if response.status_code != status:
        body = response.json()
        code = body.get('error', {}).get('code', 'unexpected_status')
        raise RuntimeError(f'{response.request.method} {response.request.url.path}: {response.status_code} {code}')
    return response.json()


def login(stack, settings):
    suffix = uuid4().hex
    password = uuid4().hex
    roles = {'admin': 'admin', 'maintainer': 'maintainer', 'reader': 'member'}
    with session_scope() as db:
        workspace = Workspace(name=f'knowledge-eval-{suffix}')
        db.add(workspace)
        db.flush()
        users = {label: User(workspace_id=workspace.id, username=f'eval-{label}-{suffix}',
                             role=role, password_hash=hash_password(password))
                 for label, role in roles.items()}
        db.add_all(users.values())
        db.flush()
    clients = {label: stack.enter_context(TestClient(create_app())) for label in roles}
    for label, client in clients.items():
        payload = checked(client.post('/api/v1/auth/login',
                         json={'username': users[label].username, 'password': password},
                         headers={'Origin': settings.allowed_origins[0]}))
        client.headers['X-CSRF-Token'] = payload['csrf_token']
        stack.callback(client.post, '/api/v1/auth/logout')
    return users, clients


def source_bytes(doc):
    if doc['format'] == 'md':
        return doc['text'].encode()
    output = io.BytesIO()
    office = Document()
    office.add_paragraph(doc['text'])
    office.save(output)
    return output.getvalue()


def publish(owner, base, doc):
    item = checked(owner.post(base + '/documents',
                   files={'file': (doc['key'] + '.' + doc['format'], source_bytes(doc))},
                   headers={'Idempotency-Key': doc['key']}), 202)
    process_job(item['job_id'])
    job = checked(owner.get('/api/v1/jobs/' + item['job_id']))
    if job['status'] != 'preview_ready':
        raise RuntimeError(f"{doc['key']} processing failed: {job['error_code']}")
    version = '/api/v1/versions/' + item['version_id']
    generation = checked(owner.post(version + '/index-generations'), 202)['id']
    build_index(generation)
    index = checked(owner.get('/api/v1/index-generations/' + generation))
    if index['status'] != 'ready':
        raise RuntimeError(f"{doc['key']} indexing failed: {index['error_code']}")
    document = '/api/v1/documents/' + item['document_id']
    checked(owner.put(document + '/publication', json={
        'generation_id': generation, 'expected_generation_id': None,
    }))
    if doc['restricted']:
        checked(owner.put(document + '/grants', json={'revision': owner.get(document + '/grants').json()['revision'], 'restricted': True, 'grants': []}))
    chunks = checked(owner.get(version + '/chunks'))['items']
    return {'version_id': item['version_id'], 'generation_id': generation,
            'chunks': [row['id'] for row in chunks]}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--promptfoo-entry', required=True, type=Path)
    parser.add_argument('--output', required=True, type=Path)
    groups = json.loads((HERE / 'regression-groups.json').read_text(encoding='utf-8'))
    selection = parser.add_mutually_exclusive_group()
    selection.add_argument('--filter-pattern')
    selection.add_argument('--regression-group', choices=groups)
    parser.add_argument('--strategy', choices=STRATEGIES)
    parser.add_argument('--concurrency', type=int, default=4)
    args = parser.parse_args()
    settings = get_settings()
    if (settings.mysql.database != 'rag_p1_test' or not settings.retrieval
            or not settings.retrieval.collection.startswith('p1_eval_')):
        parser.error('requires rag_p1_test and a dedicated p1_eval_ Qdrant collection')
    models = json.loads(os.environ['RAG_EVAL_MODELS'])
    with ExitStack() as stack:
        users, clients = login(stack, settings)
        owner = clients['maintainer']
        for purpose in ('generation', 'rerank'):
            config = checked(clients['admin'].post('/api/v1/model-configs',
                             json={**models[purpose], 'purpose': purpose}), 201)
            checked(clients['admin'].post(f"/api/v1/model-configs/{config['id']}/test"))
        kb = checked(owner.post('/api/v1/knowledge-bases', json={'name': '检索策略评测'}), 201)['id']
        base = '/api/v1/knowledge-bases/' + kb
        checked(owner.put(base + '/grants', json={'revision': owner.get(base + '/grants').json()['revision'], 'grants': [
            {'subject_type': 'user', 'subject_id': users['maintainer'].id, 'access': 'maintain'},
            {'subject_type': 'user', 'subject_id': users['reader'].id, 'access': 'read'},
        ]}))
        profiles = {label: checked(owner.post(base + '/retrieval-profiles', json={
            'name': label, 'mode': mode, 'rerank': rerank, 'limit': 10, 'allow_fallback': False,
        }), 201) for label, (mode, rerank) in STRATEGIES.items()}
        manifest = {}
        for doc in corpus():
            manifest[doc['key']] = publish(owner, base, doc)
            print(f"Published {doc['key']}", flush=True)
        sessions = {label: {'cookies': dict(clients[label].cookies),
                            'csrf': clients[label].headers['X-CSRF-Token']}
                    for label in ('maintainer', 'reader')}
        env = dict(os.environ)
        env.pop('RAG_EVAL_MODELS')
        env.update(RAG_EVAL_SESSION=json.dumps({'kb': kb, 'profiles': profiles,
                                               'documents': manifest, 'sessions': sessions}),
                   PROMPTFOO_PYTHON=sys.executable, PROMPTFOO_DISABLE_TELEMETRY='1')
        command = ['node', str(args.promptfoo_entry.resolve()), 'eval',
                   '-c', str(HERE / 'promptfooconfig.yaml'), '-o', str(args.output.resolve()),
                   '--no-cache', '--no-share', '-j', str(args.concurrency)]
        if args.filter_pattern:
            command.extend(['--filter-pattern', args.filter_pattern])
        if args.regression_group:
            pattern = '|'.join(map(re.escape, groups[args.regression_group]))
            command.extend(['--filter-pattern', f'^({pattern})$'])
        if args.strategy:
            command.extend(['--filter-providers', f'^{re.escape(args.strategy)}$'])
        return subprocess.run(command, env=env, check=False).returncode


if __name__ == '__main__':
    raise SystemExit(main())
