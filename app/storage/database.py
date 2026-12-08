"""SQLite 连接与建库。PRD 11.2.1：每次连接都必须显式打开外键开关。"""

from __future__ import annotations

import sqlite3
from contextlib import contextmanager
from pathlib import Path
from typing import Iterator

SCHEMA_PATH = Path(__file__).with_name("schema.sql")


def connect(path: Path) -> sqlite3.Connection:
    connection = sqlite3.connect(path)
    connection.row_factory = sqlite3.Row
    connection.execute("PRAGMA foreign_keys = ON")
    connection.execute("PRAGMA journal_mode = WAL")
    return connection


class Database:
    def __init__(self, path: Path):
        self.path = path

    def initialize(self) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with self.connection() as connection:
            connection.executescript(SCHEMA_PATH.read_text(encoding="utf-8"))
            self._migrate_claim_fact_links(connection)

    @staticmethod
    def _migrate_claim_fact_links(connection: sqlite3.Connection) -> None:
        """v2 迁移：claim_fact_links 历史上的复合外键会让"无效事实引用"在
        DB 层裸崩、绕过审计（C1 要求无效引用落库后由 fact_audit 判 critical）。
        检测到旧表定义则原地重建，不丢数据。"""
        row = connection.execute(
            "SELECT sql FROM sqlite_master WHERE type='table' AND name='claim_fact_links'"
        ).fetchone()
        if row is None or "FOREIGN KEY (fact_id" not in (row["sql"] or ""):
            return
        # executescript 前置自动 COMMIT 后按语句直跑（DDL 不开隐式事务），
        # 因此 PRAGMA foreign_keys 在此生效；结束后 connection() 会再 commit。
        connection.executescript(
            """PRAGMA foreign_keys = OFF;
            CREATE TABLE claim_fact_links_v2 (
                claim_id     TEXT NOT NULL REFERENCES claims(claim_id),
                fact_id      TEXT NOT NULL,
                fact_version INTEGER NOT NULL,
                PRIMARY KEY (claim_id, fact_id, fact_version)
            );
            INSERT OR IGNORE INTO claim_fact_links_v2
                SELECT claim_id, fact_id, fact_version FROM claim_fact_links;
            DROP TABLE claim_fact_links;
            ALTER TABLE claim_fact_links_v2 RENAME TO claim_fact_links;
            PRAGMA foreign_keys = ON;"""
        )

    @contextmanager
    def connection(self) -> Iterator[sqlite3.Connection]:
        connection = connect(self.path)
        try:
            yield connection
            connection.commit()
        except Exception:
            connection.rollback()
            raise
        finally:
            connection.close()
