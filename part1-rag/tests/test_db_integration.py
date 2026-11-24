"""Real PostgreSQL + pgvector round trip with fake embeddings (no Gemini API needed).

Runs only when POSTGRES_URL points to a reachable database, e.g. the docker-compose one.
Rows are written under a unique test filename and removed afterwards.
"""

import os
import uuid

import pytest

from docindex.config import ENV_FILE
from docindex.errors import DatabaseError

pytestmark = pytest.mark.integration


@pytest.fixture
def store():
    from dotenv import load_dotenv

    from docindex.db import VectorStore

    load_dotenv(ENV_FILE, override=False)
    url = os.environ.get("POSTGRES_URL")
    if not url:
        pytest.skip("POSTGRES_URL not set")
    try:
        vs = VectorStore.connect(url)
    except DatabaseError as exc:
        pytest.skip(f"database not reachable: {exc}")
    yield vs
    vs.close()


def test_round_trip_replace_and_search(store, fake_embedder):
    filename = f"pytest-{uuid.uuid4().hex[:8]}.pdf"
    chunks = ["How to reset a forgotten password", "Refunds for annual plans", "Slow dashboard performance"]
    try:
        removed = store.replace_document(
            filename=filename, strategy="paragraph", doc_sha256="a" * 64, chunk_config="max_chunk_size=1000",
            embedding_model=fake_embedder.model_name, chunks=chunks, embeddings=fake_embedder.embed_documents(chunks),
        )
        assert removed == 0
        assert store.count_chunks("paragraph", filename) == 3
        stored = store.get_stored_document(filename, "paragraph")
        assert stored.doc_sha256 == "a" * 64 and stored.chunk_count == 3

        results = store.search(fake_embedder.embed_query("reset password"), top_k=2, filename=filename)
        assert results[0].chunk_text == chunks[0]
        assert results[0].similarity > results[1].similarity

        # Re-index with fewer chunks: old rows are replaced, not duplicated.
        removed = store.replace_document(
            filename=filename, strategy="paragraph", doc_sha256="b" * 64, chunk_config="max_chunk_size=1000",
            embedding_model=fake_embedder.model_name, chunks=chunks[:1],
            embeddings=fake_embedder.embed_documents(chunks[:1]),
        )
        assert removed == 3 and store.count_chunks("paragraph", filename) == 1
    finally:
        store._conn.execute("DELETE FROM document_chunks WHERE filename = %s", (filename,))
        store._conn.commit()
