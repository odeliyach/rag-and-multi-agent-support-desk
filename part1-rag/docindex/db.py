"""PostgreSQL + pgvector storage and similarity search."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from typing import Sequence

import psycopg
from psycopg.conninfo import conninfo_to_dict

from .config import EMBEDDING_DIM
from .errors import DatabaseError

TABLE = "document_chunks"

SCHEMA_SQL = f"""
CREATE TABLE IF NOT EXISTS {TABLE} (
    id              BIGSERIAL PRIMARY KEY,
    chunk_text      TEXT         NOT NULL,
    embedding       vector({EMBEDDING_DIM}) NOT NULL,
    filename        TEXT         NOT NULL,
    split_strategy  VARCHAR(20)  NOT NULL CHECK (split_strategy IN ('fixed', 'sentence', 'paragraph')),
    chunk_index     INTEGER      NOT NULL,
    doc_sha256      CHAR(64)     NOT NULL,
    chunk_config    VARCHAR(100) NOT NULL,
    embedding_model VARCHAR(100) NOT NULL,
    created_at      TIMESTAMPTZ  NOT NULL DEFAULT now(),
    UNIQUE (filename, split_strategy, chunk_index)
);
-- Approximate nearest-neighbour index for cosine distance (the <=> operator).
CREATE INDEX IF NOT EXISTS {TABLE}_embedding_hnsw
    ON {TABLE} USING hnsw (embedding vector_cosine_ops);
"""


@dataclass(frozen=True)
class StoredDocument:
    """What is already stored for one (filename, strategy) pair."""

    doc_sha256: str
    chunk_config: str
    chunk_count: int


@dataclass(frozen=True)
class SearchResult:
    id: int
    filename: str
    split_strategy: str
    chunk_index: int
    chunk_text: str
    similarity: float  # cosine similarity = 1 - cosine distance
    created_at: datetime


def _safe_message(exc: Exception, postgres_url: str) -> str:
    """First line of a driver error with the connection string and password removed."""
    message = (str(exc).strip().splitlines() or [type(exc).__name__])[0]
    secrets = [postgres_url]
    try:
        password = conninfo_to_dict(postgres_url).get("password")
        if password:
            secrets.append(str(password))
    except Exception:  # noqa: BLE001 - malformed URL; nothing more to redact
        pass
    for secret in secrets:
        message = message.replace(secret, "***")
    return message


class VectorStore:
    """Owns one database connection. Use as a context manager."""

    def __init__(self, conn: psycopg.Connection, postgres_url: str) -> None:
        self._conn = conn
        self._url = postgres_url

    # Lifecycle ------------------------------------------------------------- #
    @classmethod
    def connect(cls, postgres_url: str, ensure_schema: bool = True) -> "VectorStore":
        try:
            conn = psycopg.connect(postgres_url, connect_timeout=5)
        except Exception as exc:  # psycopg.Error, or ProgrammingError for a malformed URL
            raise DatabaseError(
                "Could not connect to PostgreSQL: "
                f"{_safe_message(exc, postgres_url)}. "
                "Is the database running (docker compose up -d) and is POSTGRES_URL correct?"
            ) from None
        store = cls(conn, postgres_url)
        try:
            if ensure_schema:
                store.ensure_schema()
            from pgvector.psycopg import register_vector

            register_vector(conn)
        except Exception:
            conn.close()
            raise
        return store

    def close(self) -> None:
        self._conn.close()

    def __enter__(self) -> "VectorStore":
        return self

    def __exit__(self, *exc_info) -> None:
        self.close()

    def ensure_schema(self) -> None:
        """Create the pgvector extension, the table and the index if they do not exist."""
        try:
            with self._conn.transaction():
                self._conn.execute("CREATE EXTENSION IF NOT EXISTS vector")
                self._conn.execute(SCHEMA_SQL)
        except psycopg.Error as exc:
            raise DatabaseError(
                f"Could not create the database schema: {_safe_message(exc, self._url)}"
            ) from None

    # Writes ---------------------------------------------------------------- #
    def get_stored_document(self, filename: str, strategy: str) -> StoredDocument | None:
        row = self._fetchone(
            f"""SELECT doc_sha256, chunk_config, COUNT(*) FROM {TABLE}
                WHERE filename = %s AND split_strategy = %s
                GROUP BY doc_sha256, chunk_config
                LIMIT 1""",
            (filename, strategy),
        )
        return StoredDocument(row[0], row[1], row[2]) if row else None

    def replace_document(
        self,
        *,
        filename: str,
        strategy: str,
        doc_sha256: str,
        chunk_config: str,
        embedding_model: str,
        chunks: Sequence[str],
        embeddings: Sequence[Sequence[float]],
    ) -> int:
        """Atomically replace all chunks of (filename, strategy). Returns the number of old rows removed."""
        from pgvector import Vector

        if len(chunks) != len(embeddings):
            raise ValueError("chunks and embeddings must have the same length")
        rows = [
            (text, Vector(list(vec)), filename, strategy, i, doc_sha256, chunk_config, embedding_model)
            for i, (text, vec) in enumerate(zip(chunks, embeddings))
        ]
        try:
            with self._conn.transaction():
                with self._conn.cursor() as cur:
                    cur.execute(
                        f"DELETE FROM {TABLE} WHERE filename = %s AND split_strategy = %s",
                        (filename, strategy),
                    )
                    removed = cur.rowcount
                    cur.executemany(
                        f"""INSERT INTO {TABLE}
                            (chunk_text, embedding, filename, split_strategy, chunk_index,
                             doc_sha256, chunk_config, embedding_model)
                            VALUES (%s, %s, %s, %s, %s, %s, %s, %s)""",
                        rows,
                    )
            return removed
        except psycopg.Error as exc:
            raise DatabaseError(f"Could not store chunks: {_safe_message(exc, self._url)}") from None

    # Reads ----------------------------------------------------------------- #
    def count_chunks(self, strategy: str | None = None, filename: str | None = None) -> int:
        where, params = self._filters(strategy, filename)
        row = self._fetchone(f"SELECT COUNT(*) FROM {TABLE}{where}", params)
        return int(row[0]) if row else 0

    def search(
        self,
        query_embedding: Sequence[float],
        top_k: int = 5,
        strategy: str | None = None,
        filename: str | None = None,
    ) -> list[SearchResult]:
        """Return the ``top_k`` chunks closest to the query by cosine distance."""
        from pgvector import Vector

        where, params = self._filters(strategy, filename)
        query_vec = Vector(list(query_embedding))
        sql = f"""
            SELECT id, filename, split_strategy, chunk_index, chunk_text,
                   1 - (embedding <=> %s) AS similarity, created_at
            FROM {TABLE}{where}
            ORDER BY embedding <=> %s
            LIMIT %s
        """
        try:
            with self._conn.cursor() as cur:
                cur.execute(sql, (query_vec, *params, query_vec, top_k))
                rows = cur.fetchall()
            self._conn.commit()
        except psycopg.Error as exc:
            self._conn.rollback()
            raise DatabaseError(f"Search query failed: {_safe_message(exc, self._url)}") from None
        return [
            SearchResult(
                id=r[0], filename=r[1], split_strategy=r[2], chunk_index=r[3],
                chunk_text=r[4], similarity=float(r[5]), created_at=r[6],
            )
            for r in rows
        ]

    # Helpers --------------------------------------------------------------- #
    @staticmethod
    def _filters(strategy: str | None, filename: str | None) -> tuple[str, tuple]:
        clauses, params = [], []
        if strategy:
            clauses.append("split_strategy = %s")
            params.append(strategy)
        if filename:
            clauses.append("filename = %s")
            params.append(filename)
        return (" WHERE " + " AND ".join(clauses) if clauses else ""), tuple(params)

    def _fetchone(self, sql: str, params: tuple):
        try:
            with self._conn.cursor() as cur:
                cur.execute(sql, params)
                row = cur.fetchone()
            self._conn.commit()
            return row
        except psycopg.Error as exc:
            self._conn.rollback()
            raise DatabaseError(f"Database query failed: {_safe_message(exc, self._url)}") from None
