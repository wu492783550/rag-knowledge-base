"""LangChain embeddings and the project-owned Qdrant payload contract."""
from math import isfinite

import httpx
from langchain_core.embeddings import Embeddings


class EmbeddingInputTooLong(ValueError):
    pass


class NativeEmbeddings(Embeddings):
    def __init__(self, settings):
        self.settings = settings

    def embed_documents(self, texts: list[str]) -> list[list[float]]:
        settings = self.settings
        headers = {}
        if settings.embedding_api_key:
            headers['Authorization'] = f'Bearer {settings.embedding_api_key.get_secret_value()}'
        endpoint = settings.embedding_url.rstrip('/')
        token_count = 0
        with httpx.Client(headers=headers, timeout=settings.embedding_timeout_seconds, trust_env=False) as client:
            if getattr(settings, 'embedding_ollama', False):
                vectors = []
                for text in texts:
                    response = client.post(endpoint.removesuffix('/v1') + '/api/embed', json={
                        'model': settings.model, 'input': text, 'truncate': False,
                    })
                    response.raise_for_status()
                    body = response.json()
                    vector, = body['embeddings']
                    count = body['prompt_eval_count']
                    if type(count) is not int or count < 0 or body['model'] != settings.model:
                        raise ValueError('invalid_embedding_response')
                    if count > settings.max_tokens:
                        raise EmbeddingInputTooLong
                    if len(vector) != settings.dimensions or not all(isfinite(v) for v in vector):
                        raise ValueError('invalid_embedding_response')
                    vectors.append(vector)
                return vectors
            for text in texts:
                response = client.post(endpoint.removesuffix('/v1') + '/tokenize',
                                       json={'model': settings.model, 'prompt': text})
                response.raise_for_status()
                native = response.json()
                count, native_limit = native['count'], native['max_model_len']
                if type(count) is not int or count < 0 or type(native_limit) is not int:
                    raise ValueError('invalid_native_token_count')
                if count > min(native_limit, settings.max_tokens):
                    raise EmbeddingInputTooLong
                token_count += count
            response = client.post(endpoint + '/embeddings',
                                   json={'model': settings.model, 'input': texts})
            response.raise_for_status()
            body = response.json()
        data = sorted(body['data'], key=lambda item: item['index'])
        vectors = [item['embedding'] for item in data]
        if (body['model'] != settings.model or body['usage']['prompt_tokens'] != token_count
                or [item['index'] for item in data] != list(range(len(texts)))
                or any(len(row) != settings.dimensions or not all(isfinite(v) for v in row)
                       for row in vectors)):
            raise ValueError('invalid_embedding_response')
        return vectors

    def embed_query(self, text: str) -> list[float]:
        return self.embed_documents([text])[0]


class VectorIndex:
    def __init__(self, settings):
        self.settings = settings
        self.base = '/collections/' + settings.collection

    def request(self, method, path='', body=None):
        key = self.settings.qdrant_api_key
        headers = {'api-key': key.get_secret_value()} if key else {}
        with httpx.Client(base_url=self.settings.qdrant_url, headers=headers,
                          timeout=20, trust_env=False) as client:
            response = client.request(method, self.base + path, json=body)
            response.raise_for_status()
            return response.json()['result']

    def ensure_collection(self):
        try:
            info = self.request('GET')
        except httpx.HTTPStatusError as exc:
            if exc.response.status_code != 404:
                raise
            try:
                self.request('PUT', body={
                    'vectors': {'size': self.settings.dimensions, 'distance': 'Cosine'},
                })
            except httpx.HTTPStatusError as conflict:
                if conflict.response.status_code != 409:
                    raise
            info = self.request('GET')
        vectors = info['config']['params']['vectors']
        if vectors['size'] != self.settings.dimensions or vectors['distance'] != 'Cosine':
            raise ValueError('index_configuration_mismatch')

    def upsert(self, points):
        self.request('PUT', '/points?wait=true&ordering=strong', {'points': points})

    def delete_generation(self, workspace_id, generation_id):
        scope = {'must': [
            {'key': 'workspace_id', 'match': {'value': workspace_id}},
            {'key': 'generation_id', 'match': {'value': generation_id}},
        ]}
        try:
            self.request('POST', '/points/delete?wait=true&ordering=strong', {'filter': scope})
        except httpx.HTTPStatusError as exc:
            if exc.response.status_code != 404:
                raise

    def verify(self, generation_id, point_ids):
        scope = {'must': [{'key': 'generation_id', 'match': {'value': generation_id}}]}
        count = self.request('POST', '/points/count', {'filter': scope, 'exact': True})['count']
        if count != len(point_ids):
            raise ValueError('index_incomplete')
        for start in range(0, len(point_ids), 128):
            batch = point_ids[start:start + 128]
            rows = self.request('POST', '/points', {
                'ids': batch, 'with_payload': True, 'with_vector': False,
            })
            if {row['id'] for row in rows if row['payload']['generation_id'] == generation_id} != set(batch):
                raise ValueError('index_incomplete')

    def query(self, vector, workspace_id, kb_id, generations, limit):
        return self.request('POST', '/points/query', {
            'query': vector, 'limit': limit, 'with_payload': True,
            'filter': {'must': [
                {'key': 'workspace_id', 'match': {'value': workspace_id}},
                {'key': 'kb_id', 'match': {'value': kb_id}},
                {'key': 'generation_id', 'match': {'any': generations}},
            ]},
        })['points']
