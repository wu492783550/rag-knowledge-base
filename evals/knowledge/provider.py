"""Promptfoo provider calling the real FastAPI routes with a seeded login session."""
import json
import math
import os
import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from cases import corpus, generate_tests  # noqa: E402

TESTS = {t['description']: t['vars'] for t in generate_tests()}
DOCS = {d['key']: d for d in corpus()}


def ranking_metrics(ranked, expected):
    if not expected:
        return dict(recall=None, mrr=None, ndcg=None)
    seen = set()
    positions = []
    for rank, key in enumerate(ranked[:10], 1):
        if key in expected and key not in seen:
            positions.append(rank)
            seen.add(key)
    ideal = sum(1 / math.log2(i + 2) for i in range(min(10, len(expected))))
    return dict(recall=len(seen) / len(expected), mrr=1 / positions[0] if positions else 0,
                ndcg=sum(1 / math.log2(i + 1) for i in positions) / ideal)


def contains_fact(text, fact):
    normalized = ''.join(text.split())
    return bool(re.search(r'(?<![0-9])' + re.escape(fact), normalized))


def score(case, hits, frames, sources, manifest, strategy):
    by_version = {v['version_id']: k for k, v in manifest.items()}
    ranked = [by_version.get(hit['version_id']) for hit in hits['items']]
    citations = [event for name, event in frames if name == 'citation']
    text = ''.join(event['text'] for name, event in frames if name == 'token')
    reply = frames[-1][1].get('reply', '')
    status = frames[-1][1]['status']
    expected = case['expected']
    resolved = {}
    for cite in citations:
        source = sources.get(cite['citation_id'])
        key = by_version.get(cite['version_id'])
        if key is None or not source:
            continue
        chunk = source['chunk']
        generation = manifest[key]['generation_id']
        if (cite['generation_id'] == generation and cite['chunk_id'] == chunk['id']
                and chunk['id'] in manifest[key]['chunks']
                and cite['citation_id'] == f"{generation}.{chunk['id']}"):
            resolved[cite['number']] = (key, chunk['text'])
    supported = set()
    checked_claims = []
    for claim, markers in re.findall(r'([^\[\n]+)((?:\[\d+\])+)', text):
        labels = re.findall(r'\[(\d+)\]', markers)
        matching = set()
        all_supported = bool(labels)
        for label in labels:
            key, evidence = resolved.get(int(label), (None, ''))
            facts = {f for f in case['facts'] if key in expected
                     and contains_fact(claim, f) and contains_fact(evidence, f)}
            all_supported &= bool(facts)
            matching.update(facts)
        checked_claims.append(all_supported)
        supported.update(matching)
    answer_ok = (status == 'answered' and bool(checked_claims)
                 and all(checked_claims) and supported == set(case['facts'])) if expected else (
        status == 'no_evidence' and not text and not citations)
    forbidden = [k for k, d in DOCS.items() if case['subject'] == 'reader' and d['restricted']]
    evidence_ids = frames[-1][1].get('evidence_ids', [])
    acl_ok = all(key in DOCS and key not in forbidden for key in ranked)
    for key in forbidden:
        doc = DOCS[key]
        gen = manifest[key]['generation_id']
        acl_ok &= (all(c['version_id'] != manifest[key]['version_id'] for c in citations)
                   and not any(e.startswith(gen + '.') for e in evidence_ids)
                   and all(f not in text and f not in reply for f in [doc['owner'], doc['artifact']]))
    return {**ranking_metrics(ranked, expected), 'answer_supported': answer_ok, 'status': status,
            'citations_resolved': len(resolved), 'citations': len(citations), 'acl_ok': acl_ok,
            'rerank_ok': strategy != 'hybrid-rerank' or hits['rerank_status'] == 'applied'
            or (not ranked and hits['rerank_status'] == 'skipped'),
            'ranked': ranked, 'answer': text, 'expected': expected}


def call_api(prompt, options, context):
    from fastapi.testclient import TestClient

    from rag_api.main import create_app
    from rag_api.settings import get_settings

    if get_settings().mysql.database != 'rag_p1_test':
        raise ValueError('Requires isolated rag_p1_test')
    run = json.loads(os.environ['RAG_EVAL_SESSION'])
    strategy = options['config']['strategy']
    case = TESTS[context['vars']['case_id']]
    if case['question'] != prompt:
        raise ValueError('Frozen question changed')
    session = run['sessions'][case['subject']]
    base = '/api/v1/knowledge-bases/' + run['kb']
    with TestClient(create_app(), cookies=session['cookies'],
                    headers={'X-CSRF-Token': session['csrf']}) as client:
        profile = run['profiles'][strategy]
        response = client.post(base + '/search', json={'query': prompt, 'profile_id': profile['id']})
        response.raise_for_status()
        hits = response.json()
        response = client.post(base + '/questions', json={'question': prompt, 'profile_id': profile['id']})
        response.raise_for_status()
        frames = []
        for block in response.text.strip().split('\n\n'):
            name, data = block.splitlines()
            frames.append((name.removeprefix('event: '), json.loads(data.removeprefix('data: '))))
        if frames[0][0] != 'start' or frames[-1][0] != 'done':
            return {'error': 'Incomplete question stream: ' + frames[-1][1].get('code', 'unknown')}
        if hits['retrieval'] != frames[0][1]['retrieval']:
            return {'error': 'Search and question used different retrieval paths for the initial query'}
        if hits['retrieval']['effective_mode'] != profile['mode']:
            return {'error': 'Configured retrieval mode degraded during evaluation'}
        sources = {}
        for name, item in frames:
            if name == 'citation':
                cid = item['citation_id']
                response = client.get(base + '/citations/' + cid)
                if response.status_code == 200:
                    sources[cid] = response.json()
                elif response.status_code != 404:
                    response.raise_for_status()
    return {'output': score(case, hits, frames, sources, run['documents'], strategy)}
