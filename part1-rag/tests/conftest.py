"""Shared test fixtures: offline fakes for the embedder and the vector store, and sample files."""

from __future__ import annotations

import hashlib
import math
import re
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path

import pytest

from docindex.config import EMBEDDING_DIM
from docindex.db import SearchResult, StoredDocument


class FakeEmbedder:
    """Deterministic bag-of-words embedder: texts sharing words get similar vectors. No network."""

    model_name = "fake-embedding"

    def __init__(self, dim: int = EMBEDDING_DIM) -> None:
        self.dim = dim
        self.calls = 0

    def _vector(self, text: str) -> list[float]:
        vec = [0.0] * self.dim
        for word in re.findall(r"[a-z0-9]+", text.lower()):
            vec[int(hashlib.md5(word.encode()).hexdigest(), 16) % self.dim] += 1.0
        norm = math.sqrt(sum(v * v for v in vec)) or 1.0
        return [v / norm for v in vec]

    def embed_documents(self, texts):
        self.calls += 1
        return [self._vector(t) for t in texts]

    def embed_query(self, text):
        self.calls += 1
        return self._vector(text)


@dataclass
class FakeStore:
    """In-memory stand-in for VectorStore with the same method contract."""

    rows: list[dict] = field(default_factory=list)

    def get_stored_document(self, filename, strategy):
        mine = [r for r in self.rows if r["filename"] == filename and r["split_strategy"] == strategy]
        if not mine:
            return None
        return StoredDocument(mine[0]["doc_sha256"], mine[0]["chunk_config"], len(mine))

    def replace_document(self, *, filename, strategy, doc_sha256, chunk_config, embedding_model, chunks, embeddings):
        before = len(self.rows)
        self.rows = [r for r in self.rows if not (r["filename"] == filename and r["split_strategy"] == strategy)]
        removed = before - len(self.rows)
        for i, (text, vec) in enumerate(zip(chunks, embeddings)):
            self.rows.append(dict(
                id=len(self.rows) + 1, chunk_text=text, embedding=vec, filename=filename,
                split_strategy=strategy, chunk_index=i, doc_sha256=doc_sha256,
                chunk_config=chunk_config, embedding_model=embedding_model,
            ))
        return removed

    def _filtered(self, strategy=None, filename=None):
        return [r for r in self.rows
                if (not strategy or r["split_strategy"] == strategy)
                and (not filename or r["filename"] == filename)]

    def count_chunks(self, strategy=None, filename=None):
        return len(self._filtered(strategy, filename))

    def search(self, query_embedding, top_k=5, strategy=None, filename=None):
        scored = sorted(
            ((sum(a * b for a, b in zip(query_embedding, r["embedding"])), r)
             for r in self._filtered(strategy, filename)),
            key=lambda pair: pair[0], reverse=True,
        )[:top_k]
        now = datetime.now(timezone.utc)
        return [SearchResult(r["id"], r["filename"], r["split_strategy"], r["chunk_index"],
                             r["chunk_text"], score, now) for score, r in scored]


@pytest.fixture
def fake_embedder() -> FakeEmbedder:
    return FakeEmbedder()


@pytest.fixture
def fake_store() -> FakeStore:
    return FakeStore()


# --------------------------------------------------------------------------- #
# Sample files built on the fly
# --------------------------------------------------------------------------- #
LOGIN_TEXT = (
    "Customers who cannot log in usually see an invalid password message. "
    "Ask them to reset the password from the sign-in page."
)
BILLING_TEXT = "Annual plans can be refunded in full within 14 days of purchase."


def build_pdf(path: Path, paragraphs: list[str]) -> Path:
    from fpdf import FPDF

    pdf = FPDF()
    pdf.add_page()
    pdf.set_font("Helvetica", size=11)
    for paragraph in paragraphs:
        pdf.multi_cell(0, 6, paragraph)
        pdf.ln(4)
    pdf.output(str(path))
    return path


def build_docx(path: Path, paragraphs: list[str], table: list[tuple[str, ...]] | None = None) -> Path:
    import docx

    document = docx.Document()
    for paragraph in paragraphs:
        document.add_paragraph(paragraph)
    if table:
        t = document.add_table(rows=0, cols=len(table[0]))
        for row in table:
            for cell, value in zip(t.add_row().cells, row):
                cell.text = value
    document.save(str(path))
    return path


@pytest.fixture
def sample_pdf(tmp_path) -> Path:
    return build_pdf(tmp_path / "kb.pdf", ["Login issues", LOGIN_TEXT, "Refunds", BILLING_TEXT])


@pytest.fixture
def sample_docx(tmp_path) -> Path:
    return build_docx(
        tmp_path / "policy.docx",
        ["Billing", BILLING_TEXT],
        table=[("Plan", "Price", "Users"), ("Starter", "19 USD", "3"), ("Enterprise", "Custom", "Custom")],
    )
