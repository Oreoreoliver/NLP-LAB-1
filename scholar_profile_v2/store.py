from __future__ import annotations

import hashlib
import json
import sqlite3
import threading
import time
import uuid
from contextlib import contextmanager
from pathlib import Path
from typing import Any, Iterator

from .utils import atomic_write_bytes


_INITIALIZE_LOCK = threading.Lock()


class StateStore:
    """Process-safe SQLite HTTP cache and host leases.

    Connections are short lived so worker threads and batch workers can share the
    same WAL database without sharing sqlite connection objects.
    """

    def __init__(self, path: Path):
        self.path = path
        self.blob_dir = path.parent / "http_blobs"
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self._initialize()

    @contextmanager
    def connection(self) -> Iterator[sqlite3.Connection]:
        connection = sqlite3.connect(self.path, timeout=60)
        connection.row_factory = sqlite3.Row
        connection.execute("PRAGMA busy_timeout=60000")
        try:
            yield connection
            connection.commit()
        finally:
            connection.close()

    def _initialize(self) -> None:
        with _INITIALIZE_LOCK:
            for attempt in range(8):
                try:
                    self._initialize_once()
                    return
                except sqlite3.OperationalError as error:
                    if "locked" not in str(error).casefold() or attempt == 7:
                        raise
                    time.sleep(min(2.0, 0.05 * (2**attempt)))

    def _initialize_once(self) -> None:
        with self.connection() as connection:
            journal_mode = str(connection.execute("PRAGMA journal_mode").fetchone()[0]).casefold()
            if journal_mode != "wal":
                connection.execute("PRAGMA journal_mode=WAL")
            connection.execute("PRAGMA synchronous=NORMAL")
            connection.executescript(
                """
                CREATE TABLE IF NOT EXISTS http_cache (
                    cache_key TEXT PRIMARY KEY,
                    url TEXT NOT NULL,
                    status INTEGER NOT NULL,
                    headers_json TEXT NOT NULL,
                    body BLOB NOT NULL,
                    body_path TEXT,
                    fetched_at REAL NOT NULL,
                    expires_at REAL NOT NULL
                );
                CREATE INDEX IF NOT EXISTS http_cache_expiry_idx
                    ON http_cache(expires_at);

                CREATE TABLE IF NOT EXISTS host_leases (
                    host TEXT NOT NULL,
                    token TEXT NOT NULL,
                    expires_at REAL NOT NULL,
                    PRIMARY KEY (host, token)
                );
                CREATE INDEX IF NOT EXISTS host_leases_expiry_idx
                    ON host_leases(host, expires_at);

                CREATE TABLE IF NOT EXISTS host_rate_state (
                    host TEXT PRIMARY KEY,
                    next_request_at REAL NOT NULL
                );
                """
            )
            columns = {
                row["name"]
                for row in connection.execute("PRAGMA table_info(http_cache)").fetchall()
            }
            if "body_path" not in columns:
                connection.execute("ALTER TABLE http_cache ADD COLUMN body_path TEXT")

    @contextmanager
    def host_slot(
        self,
        host: str,
        concurrency: int,
        requests_per_second: float,
        lease_seconds: float = 180.0,
    ) -> Iterator[None]:
        """Coordinate request starts across every process sharing this cache DB."""
        token = uuid.uuid4().hex
        interval = 1.0 / requests_per_second if requests_per_second else 0.0
        acquired = False
        while not acquired:
            wait_for = 0.1
            connection = sqlite3.connect(self.path, timeout=60, isolation_level=None)
            connection.row_factory = sqlite3.Row
            try:
                connection.execute("PRAGMA busy_timeout=60000")
                connection.execute("BEGIN IMMEDIATE")
                now = time.time()
                connection.execute("DELETE FROM host_leases WHERE expires_at <= ?", (now,))
                active = connection.execute(
                    "SELECT COUNT(*) AS count FROM host_leases WHERE host=?", (host,)
                ).fetchone()["count"]
                rate_row = connection.execute(
                    "SELECT next_request_at FROM host_rate_state WHERE host=?", (host,)
                ).fetchone()
                next_at = float(rate_row["next_request_at"]) if rate_row else 0.0
                if active < concurrency and now >= next_at:
                    connection.execute(
                        "INSERT INTO host_leases(host, token, expires_at) VALUES (?, ?, ?)",
                        (host, token, now + lease_seconds),
                    )
                    connection.execute(
                        """
                        INSERT INTO host_rate_state(host, next_request_at) VALUES (?, ?)
                        ON CONFLICT(host) DO UPDATE SET next_request_at=excluded.next_request_at
                        """,
                        (host, now + interval),
                    )
                    connection.execute("COMMIT")
                    acquired = True
                else:
                    connection.execute("ROLLBACK")
                    wait_for = min(0.5, max(0.05, next_at - now)) if now < next_at else 0.1
            except BaseException:
                try:
                    connection.execute("ROLLBACK")
                except sqlite3.Error:
                    pass
                raise
            finally:
                connection.close()
            if not acquired:
                time.sleep(wait_for)
        try:
            yield
        finally:
            with self.connection() as connection:
                connection.execute(
                    "DELETE FROM host_leases WHERE host=? AND token=?", (host, token)
                )

    def get_http(self, cache_key: str, allow_stale: bool = False) -> dict[str, Any] | None:
        now = time.time()
        with self.connection() as connection:
            row = connection.execute(
                "SELECT * FROM http_cache WHERE cache_key = ?", (cache_key,)
            ).fetchone()
        if row is None or (not allow_stale and row["expires_at"] < now):
            return None
        body = bytes(row["body"])
        if row["body_path"]:
            try:
                path = Path(row["body_path"])
                if not path.is_absolute():
                    path = self.path.parent / path
                body = path.read_bytes()
            except OSError:
                return None
        return {
            "url": row["url"],
            "status": row["status"],
            "headers": json.loads(row["headers_json"]),
            "body": body,
            "fetched_at": row["fetched_at"],
            "stale": row["expires_at"] < now,
        }

    def put_http(
        self,
        cache_key: str,
        url: str,
        status: int,
        headers: dict[str, str],
        body: bytes,
        ttl_seconds: int,
        fetched_at: float | None = None,
    ) -> None:
        now = fetched_at or time.time()
        body_path: str | None = None
        database_body = body
        if len(body) >= 2 * 1024 * 1024:
            digest = hashlib.sha256(body).hexdigest()
            path = self.blob_dir / digest[:2] / f"{digest}.bin"
            if not path.exists():
                atomic_write_bytes(path, body)
            body_path = str(path.relative_to(self.path.parent))
            database_body = b""
        with self.connection() as connection:
            connection.execute(
                """
                INSERT INTO http_cache
                    (cache_key, url, status, headers_json, body, body_path, fetched_at, expires_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(cache_key) DO UPDATE SET
                    url=excluded.url,
                    status=excluded.status,
                    headers_json=excluded.headers_json,
                    body=excluded.body,
                    body_path=excluded.body_path,
                    fetched_at=excluded.fetched_at,
                    expires_at=excluded.expires_at
                """,
                (
                    cache_key,
                    url,
                    status,
                    json.dumps(headers, ensure_ascii=False),
                    sqlite3.Binary(database_body),
                    body_path,
                    now,
                    now + ttl_seconds,
                ),
            )
