-- Enable pgvector. The Part 1 table (document_chunks) is created by the
-- Part 1 code itself (docindex/db.py: ensure_schema), so the schema has a
-- single source of truth and works against any PostgreSQL + pgvector server.
CREATE EXTENSION IF NOT EXISTS vector;
