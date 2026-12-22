"""P0 MySQL probe: session-local synthetic tables; no application schema migrations."""
import argparse
import json
import re
from datetime import UTC, datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def load_config(path):
    try:
        config = json.loads(Path(path).read_text(encoding="utf-8-sig"))
    except (OSError, ValueError) as from_error:
        raise ValueError("MySQL configuration is missing or invalid") from from_error
    if not isinstance(config, dict):
        raise ValueError("MySQL configuration must be an object")
    database = config.get("database", "")
    if not isinstance(database, str) or not re.fullmatch(r"rag_[a-z0-9_]{1,60}", database):
        raise ValueError("Use a dedicated project database named rag_<name>")
    for key in ("host", "user", "password"):
        if not isinstance(config.get(key), str) or (key != "password" and not config[key]):
            raise ValueError("MySQL configuration requires host, user and password")
    port = config.get("port", 3306)
    if type(port) is not int or not 1 <= port <= 65535:
        raise ValueError("MySQL configuration has an invalid port")
    return {key: config[key] for key in ("host", "user", "password", "database")} | {
        "port": port,
    }


def probe(config):
    import pymysql

    report = {"timestamp": datetime.now(UTC).isoformat(), "data": "synthetic", "checks": {}}
    with pymysql.connect(
        **config, charset="utf8mb4", autocommit=False,
        connect_timeout=5, read_timeout=10, write_timeout=10,
    ) as connection:
        with connection.cursor() as cursor:
            cursor.execute("SELECT VERSION(), @@datadir, @@session.sql_mode")
            version, datadir, sql_mode = cursor.fetchone()
            match = re.match(r"(\d+)\.(\d+)\.(\d+)", version)
            if (not match or "mariadb" in version.lower()
                    or tuple(map(int, match.groups())) < (8, 0, 16)):
                raise ValueError("This project requires MySQL 8.0.16 or newer")
            report.update(server=version, datadir=datadir, sql_mode=sql_mode)
            cursor.execute("SET SESSION time_zone = '+00:00'")
            cursor.execute("SET SESSION TRANSACTION ISOLATION LEVEL READ COMMITTED")
            # Temporary DDL is session-local and is not part of the rollback assertion.
            cursor.execute("""
                CREATE TEMPORARY TABLE rag_p0_probe (
                    id INT PRIMARY KEY,
                    text VARCHAR(128) NOT NULL,
                    created_at DATETIME(6) NOT NULL
                ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4
            """)
            value = "知识库 ZX-42 中文 😀"
            moment = datetime(2026, 11, 11, 0, 0, 0, 123456)
            insert = "INSERT INTO rag_p0_probe VALUES (%s, %s, %s)"
            cursor.execute(insert, (1, value, moment))
            connection.commit()
            cursor.execute("SELECT text, created_at FROM rag_p0_probe WHERE id = 1")
            row = cursor.fetchone()
            if row != (value, moment):
                raise RuntimeError("Committed Unicode or timestamp did not round-trip")
            report["checks"].update(commit=True, unicode_round_trip=True, utc_microseconds=True)
            cursor.execute(insert, (2, "rolled back", moment))
            connection.rollback()
            cursor.execute("SELECT COUNT(*) FROM rag_p0_probe WHERE id = 2")
            if cursor.fetchone()[0] != 0:
                raise RuntimeError("Transaction rollback failed")
            report["checks"]["rollback"] = True
            try:
                cursor.execute(insert, (3, "must also roll back", moment))
                cursor.execute(insert, (1, "duplicate", moment))
            except pymysql.err.IntegrityError as error:
                if error.args[0] != 1062:
                    raise
                report["checks"]["unique_constraint"] = True
                connection.rollback()
            else:
                raise RuntimeError("Duplicate primary key was accepted")
            cursor.execute("SELECT id FROM rag_p0_probe ORDER BY id")
            if cursor.fetchall() != ((1,),):
                raise RuntimeError("Constraint failure rollback lost atomicity")
            report["checks"]["constraint_failure_rollback"] = True
    report["limits"] = [
        "Session-local InnoDB temporary table only; no persistent schema or migration evidence.",
        "No application ACL, publication, concurrent outbox or recovery verification.",
        "datadir is a server path; physical D: storage must be checked on the host separately.",
    ]
    return report


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--config", type=Path, default=ROOT / ".local/mysql.json")
    args = parser.parse_args()
    try:
        report = probe(load_config(args.config))
    except Exception as error:
        # Driver messages can contain credentials or server details. Never print them.
        code = error.args[0] if error.args and type(error.args[0]) is int else None
        print(json.dumps({"status": "failed", "error_type": type(error).__name__,
                          "mysql_code": code, "hint": "Check private MySQL configuration/service"}))
        return 1
    output = ROOT / ".local/reports/mysql-probe.json"
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(json.dumps(report, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
