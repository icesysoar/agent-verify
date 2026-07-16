"""SQLite 基类 —— 消除 evidence.py + agent_memory.py 的重复样板。

提供：
  - WAL 模式 + busy_timeout 连接工厂
  - 线程锁 + 单例连接（消除重复 connect/close 开销）
  - Schema 版本迁移框架
  - 数据保留裁剪

用法：
  from .db_base import DatabaseBase
  
  class EvidenceLedger(DatabaseBase):
      def _create_tables(self, conn):
          conn.execute("CREATE TABLE IF NOT EXISTS events (...)")
      
      def _migrate(self, conn, old_version):
          if old_version < 2:
              conn.execute("ALTER TABLE events ADD COLUMN case_hash ...")
"""

import os
import sqlite3
import threading
from datetime import datetime, timedelta
from typing import Optional


class DatabaseBase:
    """SQLite 数据库基类 —— 单例连接 + WAL 模式 + 迁移框架。"""

    # 子类覆盖
    SCHEMA_VERSION = 1
    MAX_EVENTS_PER_TABLE = 500
    MAX_AGE_DAYS = 30

    def __init__(self, db_path: str):
        os.makedirs(os.path.dirname(db_path) or ".", exist_ok=True)
        self.db_path = db_path
        self._lock = threading.Lock()
        self._conn: Optional[sqlite3.Connection] = None
        self._ensure_schema()

    def _connect(self) -> sqlite3.Connection:
        """获取或创建 WAL 模式连接（连接池：单例复用）。"""
        if self._conn is not None:
            try:
                self._conn.execute("SELECT 1")
                return self._conn
            except sqlite3.ProgrammingError:
                self._conn = None

        conn = sqlite3.connect(self.db_path, check_same_thread=False)
        conn.execute("PRAGMA journal_mode=WAL")
        conn.execute("PRAGMA busy_timeout=5000")
        conn.execute("PRAGMA synchronous=NORMAL")  # WAL 模式下安全
        self._conn = conn
        return conn

    def _ensure_schema(self):
        """初始化 schema + 迁移。子类覆盖 _create_tables() 和 _migrate()。"""
        with self._lock:
            conn = self._connect()
            # 元数据表
            conn.execute(
                "CREATE TABLE IF NOT EXISTS meta (key TEXT PRIMARY KEY, value TEXT NOT NULL)"
            )
            # 读取当前版本
            row = conn.execute(
                "SELECT value FROM meta WHERE key='schema_version'"
            ).fetchone()
            old_ver = int(row[0]) if row else 0

            # 创建表
            self._create_tables(conn)

            # 迁移
            if old_ver < self.SCHEMA_VERSION:
                self._migrate(conn, old_ver)

            # 更新版本
            conn.execute(
                "INSERT OR REPLACE INTO meta(key, value) VALUES ('schema_version', ?)",
                (str(self.SCHEMA_VERSION),)
            )
            conn.commit()

    def _create_tables(self, conn: sqlite3.Connection):
        """子类覆盖：创建所有表。"""
        pass

    def _migrate(self, conn: sqlite3.Connection, old_version: int):
        """子类覆盖：从 old_version 迁移到 SCHEMA_VERSION。"""
        pass

    def _prune_by_time(self, conn: sqlite3.Connection, table: str,
                       time_col: str = "timestamp"):
        """清理超过 MAX_AGE_DAYS 的旧记录。"""
        cutoff = (datetime.now() - timedelta(days=self.MAX_AGE_DAYS)).isoformat()
        conn.execute(f"DELETE FROM {table} WHERE {time_col} < ?", (cutoff,))

    def _prune_by_count(self, conn: sqlite3.Connection, table: str,
                        group_col: str, group_val: str, id_col: str = "id",
                        max_count: int = None):
        """限制每个分组的记录数。"""
        limit = max_count or self.MAX_EVENTS_PER_TABLE
        conn.execute(
            f"""DELETE FROM {table} WHERE {group_col} = ?
            AND {id_col} NOT IN (
                SELECT {id_col} FROM {table} WHERE {group_col} = ?
                ORDER BY {id_col} DESC LIMIT ?
            )""",
            (group_val, group_val, limit),
        )

    def _row_count(self, conn: sqlite3.Connection, table: str,
                   where: str = "", params: tuple = ()) -> int:
        """快捷计数。"""
        sql = f"SELECT COUNT(*) FROM {table}"
        if where:
            sql += f" WHERE {where}"
        return conn.execute(sql, params).fetchone()[0]

    def close(self):
        """显式关闭连接。"""
        with self._lock:
            if self._conn:
                self._conn.close()
                self._conn = None

    def __del__(self):
        try:
            self.close()
        except Exception:
            pass
