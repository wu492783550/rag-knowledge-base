"""Probe boundaries: never infer credentials or fall back to a shared database."""
import json
import os

import pytest
from scripts.probe_mysql import load_config, probe


def test_missing_config_does_not_fall_back_to_default_credentials(tmp_path):
    with pytest.raises(ValueError, match="configuration"):
        load_config(tmp_path / "missing.json")


@pytest.mark.parametrize("database", ["mysql", "sys", "other_business", "rag_kb`; DROP TABLE x"])
def test_rejects_non_project_database_before_connection(tmp_path, database):
    path = tmp_path / "mysql.json"
    path.write_text(json.dumps({
        "host": "localhost", "port": 3306, "user": "rag_app", "password": "secret",
        "database": database,
    }), encoding="utf-8")
    with pytest.raises(ValueError, match="project database"):
        load_config(path)


@pytest.mark.integration
def test_real_mysql_commit_rollback_and_constraint_recovery():
    path = os.environ.get("RAG_MYSQL_CONFIG")
    if not path:
        pytest.skip("Set RAG_MYSQL_CONFIG to a private project MySQL JSON configuration")
    report = probe(load_config(path))
    assert report["checks"] == {
        "commit": True, "rollback": True, "unique_constraint": True,
        "constraint_failure_rollback": True, "unicode_round_trip": True,
        "utc_microseconds": True,
    }
