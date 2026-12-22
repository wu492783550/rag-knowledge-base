import re

import pytest
from fastapi.testclient import TestClient

from rag_api.main import app


def test_liveness_is_public_and_not_a_readiness_claim():
    with TestClient(app) as client:
        response = client.get("/api/v1/health")
    assert response.status_code == 200
    assert response.json() == {"status": "ok", "service": "rag-api", "stage": "p0"}
    assert re.fullmatch(r"[0-9a-f]{32}", response.headers["x-trace-id"])


def test_unknown_resource_returns_safe_error_with_trace():
    with TestClient(app) as client:
        response = client.get("/missing?password=do-not-echo")
    assert response.status_code == 404
    body = response.json()
    assert body["error"]["code"] == "not_found"
    assert body["trace_id"] == response.headers["x-trace-id"]
    assert "do-not-echo" not in response.text


def test_method_not_allowed_preserves_http_semantics():
    with TestClient(app) as client:
        response = client.post("/api/v1/health")
    assert response.status_code == 405
    assert "GET" in response.headers["allow"]
    assert response.json()["error"]["code"] == "method_not_allowed"


def test_undeclared_route_cannot_start_serving():
    from rag_api.main import create_app

    unsafe = create_app()

    @unsafe.get("/api/v1/accidental-data")
    def accidental():
        return {"content": "must not become publicly available"}

    with pytest.raises(RuntimeError, match="access policy"):
        with TestClient(unsafe):
            pass
