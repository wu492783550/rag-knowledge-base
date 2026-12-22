"""Export or verify the canonical API contract without running a server."""
import argparse
import json
from pathlib import Path

from rag_api.main import app

ROOT = Path(__file__).resolve().parents[1]
TARGET = ROOT / "packages/contracts/openapi.json"


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--check", action="store_true")
    args = parser.parse_args()
    content = json.dumps(app.openapi(), indent=2, ensure_ascii=False, sort_keys=True) + "\n"
    if args.check:
        if not TARGET.exists() or TARGET.read_text(encoding="utf-8") != content:
            raise SystemExit("OpenAPI contract is stale; run scripts/export_openapi.py.")
        print("OpenAPI contract matches the application.")
    else:
        TARGET.parent.mkdir(parents=True, exist_ok=True)
        TARGET.write_text(content, encoding="utf-8")
        print("Exported packages/contracts/openapi.json")


if __name__ == "__main__":
    main()
