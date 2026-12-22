"""Real Qdrant capability probe using synthetic data, never product ACL evidence."""
import json
from datetime import UTC, datetime
from pathlib import Path
from uuid import uuid4

import httpx

ROOT = Path(__file__).resolve().parents[1]


def main():
    collection = f"p0_probe_{uuid4().hex}"
    report = {"timestamp": datetime.now(UTC).isoformat(), "data": "synthetic", "checks": {}}
    created = False
    with httpx.Client(base_url="http://127.0.0.1:56333", timeout=30, trust_env=False) as client:
        def request(method, path, body=None):
            response = client.request(method, path, json=body)
            response.raise_for_status()
            return response.json()

        report["server"] = request("GET", "/")["version"]
        base = f"/collections/{collection}"
        try:
            request("PUT", base, {"vectors": {"dense": {"size": 3, "distance": "Cosine"}}})
            created = True
            request("PUT", f"{base}/index?wait=true", {
                "field_name": "text",
                "field_schema": {"type": "text", "tokenizer": "multilingual", "scoring": True},
            })
            for field in ("workspace_id", "knowledge_base_id"):
                request("PUT", f"{base}/index?wait=true", {
                    "field_name": field, "field_schema": "keyword",
                })
            documents = [
                (1, "出差报销需在返回后30天内提交。", "team-a", "public", [1, 0, 0]),
                (2, "ZX-42 设备仅支持 USB-C 供电，保修期24个月。", "team-a", "public", [0, 1, 0]),
                (3, "出差报销需附保密审批记录。", "team-a", "restricted", [1, 0, 0]),
                (4, "出差报销属于另一个工作区。", "team-b", "public", [1, 0, 0]),
            ]
            request("PUT", f"{base}/points?wait=true", {"points": [
                {"id": key, "vector": {"dense": vector},
                 "payload": {"text": text, "workspace_id": workspace, "knowledge_base_id": kb}}
                for key, text, workspace, kb, vector in documents
            ]})
            scope = {"must": [
                {"key": "workspace_id", "match": {"value": "team-a"}},
                {"key": "knowledge_base_id", "match": {"value": "public"}},
            ]}

            def query(value, using):
                return request("POST", f"{base}/points/query", {
                    "query": value, "using": using, "filter": scope,
                    "limit": 10, "with_payload": True,
                })["result"]["points"]

            chinese = query({"text": "报销"}, "text")
            assert [point["id"] for point in chinese] == [1], chinese
            model_number = query({"text": "ZX-42"}, "text")
            assert model_number and model_number[0]["id"] == 2, model_number
            dense = query([1, 0, 0], "dense")
            assert dense and dense[0]["id"] == 1, dense
            assert all(point["id"] in {1, 2} for point in dense), dense
            none = query({"text": "火星殖民预算"}, "text")
            assert none == [], none
            report["checks"] = {
                "native_bm25_chinese": [point["id"] for point in chinese],
                "model_number_top1": model_number[0]["id"],
                "workspace_and_kb_prefilter": True,
                "synthetic_dense_top1": dense[0]["id"],
                "no_matching_terms": True,
            }
            report["limits"] = [
                "Only synthetic payload prefilter behavior; no application auth or revocation proof.",
                "Handwritten 3D vectors; no embedding model or semantic quality claim.",
                "Four points; no capacity or production latency claim.",
            ]
        finally:
            if created:
                request("DELETE", base)
    output = ROOT / ".local/reports/qdrant-probe.json"
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(json.dumps(report, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
