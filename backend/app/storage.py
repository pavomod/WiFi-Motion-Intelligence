"""Persistence layer.

Default: SQLite (zero setup). Production: PostgreSQL + TimescaleDB, enabled by
setting ``WMI_DATABASE_URL=postgresql://user:pass@host:5432/wmi`` (requires
``psycopg``; schema + hypertables in ``db/init.sql``).

Every row carries ``source`` so demo, live and analysis data stay separated.
"""
from __future__ import annotations

import logging
import sqlite3
import threading
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional, Sequence, Tuple

log = logging.getLogger("wmi.storage")

SCHEMA = [
    """CREATE TABLE IF NOT EXISTS events (
        id INTEGER PRIMARY KEY AUTOINCREMENT, ts DOUBLE PRECISION NOT NULL, type TEXT NOT NULL,
        severity TEXT NOT NULL, zone TEXT, track_id TEXT, confidence DOUBLE PRECISION,
        message TEXT NOT NULL, source TEXT NOT NULL)""",
    "CREATE INDEX IF NOT EXISTS ix_events_src_ts ON events(source, ts)",
    """CREATE TABLE IF NOT EXISTS metrics (
        ts DOUBLE PRECISION NOT NULL, source TEXT NOT NULL, entity_count INTEGER, motion_intensity DOUBLE PRECISION,
        events_per_min DOUBLE PRECISION, quality DOUBLE PRECISION, active_links INTEGER, active_nodes INTEGER)""",
    "CREATE INDEX IF NOT EXISTS ix_metrics_src_ts ON metrics(source, ts)",
    """CREATE TABLE IF NOT EXISTS track_points (
        ts DOUBLE PRECISION NOT NULL, source TEXT NOT NULL, track_id TEXT NOT NULL, x DOUBLE PRECISION,
        y DOUBLE PRECISION, zone TEXT, speed DOUBLE PRECISION, confidence DOUBLE PRECISION)""",
    "CREATE INDEX IF NOT EXISTS ix_tp_src_ts ON track_points(source, ts)",
]


class Storage:
    def __init__(self, url: str):
        self.url = url
        self._lock = threading.RLock()
        self.backend = "sqlite"
        if url.startswith("postgres"):
            try:
                import psycopg  # type: ignore

                self.conn = psycopg.connect(url, autocommit=True)
                self.backend = "postgresql"
                self.ph = "%s"
                log.info("Storage: PostgreSQL/TimescaleDB")
            except Exception as e:  # fall back but say so loudly
                log.error("PostgreSQL non disponibile (%s): uso SQLite locale", e)
                url = "sqlite:///" + str(Path(__file__).resolve().parent.parent / "data" / "wmi.db")
        if self.backend == "sqlite":
            path = url.replace("sqlite:///", "")
            Path(path).parent.mkdir(parents=True, exist_ok=True)
            self.conn = sqlite3.connect(path, check_same_thread=False)
            self.conn.execute("PRAGMA journal_mode=WAL")
            self.ph = "?"
            for stmt in SCHEMA:
                self.conn.execute(stmt)
            self.conn.commit()

    # ---------------------------------------------------------------- core
    def _q(self, sql: str) -> str:
        return sql.replace("?", self.ph)

    def execute(self, sql: str, params: Sequence[Any] = ()) -> None:
        with self._lock:
            cur = self.conn.cursor()
            cur.execute(self._q(sql), params)
            if self.backend == "sqlite":
                self.conn.commit()

    def executemany(self, sql: str, rows: Iterable[Sequence[Any]]) -> None:
        rows = list(rows)
        if not rows:
            return
        with self._lock:
            cur = self.conn.cursor()
            cur.executemany(self._q(sql), rows)
            if self.backend == "sqlite":
                self.conn.commit()

    def query(self, sql: str, params: Sequence[Any] = ()) -> List[Tuple]:
        with self._lock:
            cur = self.conn.cursor()
            cur.execute(self._q(sql), params)
            return list(cur.fetchall())

    # -------------------------------------------------------------- writes
    def _insert_sql(self, table: str, cols: str) -> str:
        """First column must be ``ts``. On TimescaleDB the hypertable partition column
        ``time`` is filled with to_timestamp(ts)."""
        n = cols.count(",") + 1
        if self.backend == "postgresql":
            return f"INSERT INTO {table} (time,{cols}) VALUES (to_timestamp(?)," + ",".join("?" * n) + ")"
        return f"INSERT INTO {table} ({cols}) VALUES (" + ",".join("?" * n) + ")"

    _EV = "ts,type,severity,zone,track_id,confidence,message,source"
    _ME = "ts,source,entity_count,motion_intensity,events_per_min,quality,active_links,active_nodes"
    _TP = "ts,source,track_id,x,y,zone,speed,confidence"

    def _pg_rows(self, rows: List[Tuple]) -> List[Tuple]:
        return [(r[0],) + tuple(r) for r in rows] if self.backend == "postgresql" else rows

    def insert_event(self, ev) -> int:
        params = (ev.ts, ev.type, ev.severity, ev.zone, ev.track_id, ev.confidence, ev.message, ev.source)
        with self._lock:
            cur = self.conn.cursor()
            sql = self._insert_sql("events", self._EV)
            if self.backend == "postgresql":
                cur.execute(self._q(sql) + " RETURNING id", (ev.ts,) + params)
                return int(cur.fetchone()[0])
            cur.execute(sql, params)
            self.conn.commit()
            return int(cur.lastrowid)

    def insert_events_bulk(self, rows: List[Tuple]) -> None:
        self.executemany(self._insert_sql("events", self._EV), self._pg_rows(rows))

    def insert_metrics(self, rows: List[Tuple]) -> None:
        self.executemany(self._insert_sql("metrics", self._ME), self._pg_rows(rows))

    def insert_track_points(self, rows: List[Tuple]) -> None:
        self.executemany(self._insert_sql("track_points", self._TP), self._pg_rows(rows))

    def count(self, table: str, source: str) -> int:
        return int(self.query(f"SELECT COUNT(*) FROM {table} WHERE source=?", (source,))[0][0])

    def clear_source(self, source: str) -> None:
        for t in ("events", "metrics", "track_points"):
            self.execute(f"DELETE FROM {t} WHERE source=?", (source,))

    # --------------------------------------------------------------- reads
    def events(self, source: str, since: float, until: float, types: Optional[List[str]] = None, limit: int = 500) -> List[Dict]:
        sql = "SELECT id,ts,type,severity,zone,track_id,confidence,message,source FROM events WHERE source=? AND ts>=? AND ts<=?"
        params: List[Any] = [source, since, until]
        if types:
            sql += " AND type IN (" + ",".join("?" * len(types)) + ")"
            params += types
        sql += " ORDER BY ts DESC LIMIT ?"
        params.append(limit)
        cols = ["id", "ts", "type", "severity", "zone", "track_id", "confidence", "message", "source"]
        return [dict(zip(cols, r)) for r in self.query(sql, params)]

    def track_points(self, source: str, since: float, until: float, limit: int = 500000) -> List[Tuple]:
        return self.query("SELECT ts,track_id,x,y,zone,speed,confidence FROM track_points WHERE source=? AND ts>=? AND ts<=? ORDER BY ts LIMIT ?",
                          (source, since, until, limit))

    def metrics(self, source: str, since: float, until: float, limit: int = 500000) -> List[Tuple]:
        return self.query("SELECT ts,entity_count,motion_intensity,events_per_min,quality,active_links,active_nodes FROM metrics WHERE source=? AND ts>=? AND ts<=? ORDER BY ts LIMIT ?",
                          (source, since, until, limit))

    def event_rows(self, source: str, since: float, until: float) -> List[Tuple]:
        return self.query("SELECT ts,type,severity,zone,track_id,confidence FROM events WHERE source=? AND ts>=? AND ts<=? ORDER BY ts",
                          (source, since, until))
