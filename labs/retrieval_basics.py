"""Run from the configured project environment; no model or remote service required."""
import json
from dataclasses import asdict
from pathlib import Path

from rag_core.math import bm25_scores, cosine_similarity, l2_distance, reciprocal_rank_fusion
from rag_core.parsing import parse_document

ROOT = Path(__file__).resolve().parents[1]


def main():
    files = ["travel.md", "device.docx", "network.pdf"]
    blocks = {
        name: [asdict(block) for block in parse_document(ROOT / "evals/fixtures" / name)]
        for name in files
    }
    result = {
        "data_kind": "synthetic_smoke_not_product_evaluation",
        "parsed_documents": blocks,
        "cosine_3_4_vs_0_5": cosine_similarity([3, 4], [0, 5]),
        "l2_3_4_vs_0_0": l2_distance([3, 4], [0, 0]),
        "bm25_query_vpn": bm25_scores(["vpn"], [["vpn", "连接"], ["vpn", "vpn", "vpn"], ["报销"]]),
        "rrf": reciprocal_rank_fusion([["x", "y"], ["y", "z"]]),
        "learning_questions": [
            "为什么缩放向量不改变余弦，但会改变 L2？",
            "BM25 为什么不能只计算关键词出现次数？",
            "RRF 为什么使用排名而不是直接相加不同模型分数？",
            "解析成功为什么还不能代表分块或问答质量合格？",
        ],
    }
    output = ROOT / ".local/reports/retrieval-basics.json"
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(json.dumps(result, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(json.dumps({key: value for key, value in result.items() if key != "parsed_documents"},
                     ensure_ascii=False, indent=2))
    print(f"Parsed {len(blocks)} formats; detailed report: {output}")


if __name__ == "__main__":
    main()
