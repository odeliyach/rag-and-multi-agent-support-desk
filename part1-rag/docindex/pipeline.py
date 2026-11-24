"""High-level indexing and search workflows, independent of the command line."""

from __future__ import annotations

import time
from dataclasses import dataclass
from pathlib import Path
from typing import Callable, Protocol, Sequence

from .chunkers import chunk_text, validate_chunk_params
from .db import SearchResult, StoredDocument
from .embeddings import BATCH_SIZE as EMBED_PROGRESS_STEP
from .embeddings import Embedder
from .errors import ConfigError, NoExtractableTextError, NoResultsError
from .extractors import ExtractedDocument, extract_document

Logger = Callable[[str], None]


class Store(Protocol):
    """The subset of ``VectorStore`` the pipeline needs (lets tests use an in-memory fake)."""

    def get_stored_document(self, filename: str, strategy: str) -> StoredDocument | None: ...

    def replace_document(self, **kwargs) -> int: ...

    def count_chunks(self, strategy: str | None = None, filename: str | None = None) -> int: ...

    def search(self, query_embedding: Sequence[float], top_k: int = 5,
               strategy: str | None = None, filename: str | None = None) -> list[SearchResult]: ...


@dataclass(frozen=True)
class IndexReport:
    filename: str
    strategy: str
    chunk_count: int
    replaced: int  # rows removed from a previous run of the same file + strategy
    skipped: bool  # True when the stored copy was already up to date
    seconds: float


def describe_chunk_config(strategy: str, chunk_size: int, overlap: int) -> str:
    """Stable text form of the chunking parameters, stored with every row."""
    if strategy == "fixed":
        return f"chunk_size={chunk_size},overlap={overlap}"
    return f"max_chunk_size={chunk_size}"


def prepare_chunks(
    path: str | Path, strategy: str, chunk_size: int, overlap: int
) -> tuple[ExtractedDocument, list[str]]:
    """Extract and chunk a document. No network or database access (used by --dry-run)."""
    try:
        validate_chunk_params(chunk_size, overlap if strategy == "fixed" else 0)
    except ValueError as exc:
        raise ConfigError(str(exc)) from None
    document = extract_document(path)
    chunks = chunk_text(document.text, strategy, chunk_size, overlap)
    if not chunks:  # defensive: clean text is non-empty, so this should not happen
        raise NoExtractableTextError(f"No chunks could be created from {document.filename}.")
    return document, chunks


def index_file(
    path: str | Path,
    strategy: str,
    chunk_size: int,
    overlap: int,
    *,
    embedder: Embedder,
    store: Store,
    force: bool = False,
    log: Logger = print,
) -> IndexReport:
    """Extract, chunk, embed and store one document.

    The database is checked *before* calling the embedding API: if the same file was
    already indexed with the same strategy and parameters, nothing is re-embedded.
    """
    started = time.perf_counter()
    document, chunks = prepare_chunks(path, strategy, chunk_size, overlap)
    pages = f", {document.page_count} pages" if document.page_count else ""
    log(f"  Extracted {len(document.text):,} characters ({document.file_type.upper()}{pages})")
    avg = sum(map(len, chunks)) // len(chunks)
    log(f"  Created {len(chunks)} chunks (avg {avg} chars)")

    config = describe_chunk_config(strategy, chunk_size, overlap)
    stored = store.get_stored_document(document.filename, strategy)
    if (
        not force
        and stored is not None
        and stored.doc_sha256 == document.sha256
        and stored.chunk_config == config
    ):
        log(f"  Already indexed and unchanged ({stored.chunk_count} chunks); skipping. Use --force to re-index.")
        return IndexReport(document.filename, strategy, stored.chunk_count, 0, True,
                           time.perf_counter() - started)

    log(f"  Embedding {len(chunks)} chunks with {embedder.model_name}...")
    embeddings: list[list[float]] = []
    for i in range(0, len(chunks), EMBED_PROGRESS_STEP):
        embeddings.extend(embedder.embed_documents(chunks[i : i + EMBED_PROGRESS_STEP]))
        if len(chunks) > EMBED_PROGRESS_STEP:  # progress only matters for large documents
            log(f"    {len(embeddings)}/{len(chunks)} chunks embedded")

    replaced = store.replace_document(
        filename=document.filename,
        strategy=strategy,
        doc_sha256=document.sha256,
        chunk_config=config,
        embedding_model=embedder.model_name,
        chunks=chunks,
        embeddings=embeddings,
    )
    log(f"  Stored {len(chunks)} chunks in document_chunks"
        + (f" (replaced {replaced} rows from a previous run)" if replaced else ""))
    return IndexReport(document.filename, strategy, len(chunks), replaced, False,
                       time.perf_counter() - started)


def search(
    query: str,
    *,
    embedder: Embedder,
    store: Store,
    top_k: int = 5,
    strategy: str | None = None,
    filename: str | None = None,
    min_score: float | None = None,
) -> list[SearchResult]:
    """Semantic search. Raises ``NoResultsError`` with a reason when nothing is found."""
    query = query.strip()
    if not query:
        raise ConfigError("The search query is empty.")
    if top_k < 1:
        raise ConfigError("--top-k must be at least 1.")

    # Check for an empty table first: no point spending an API call on it.
    if store.count_chunks(strategy, filename) == 0:
        scope = _describe_scope(strategy, filename)
        raise NoResultsError(
            f"No indexed chunks found{scope}. Index a document first, e.g.: "
            "python index_documents.py --file ./sample_docs/support_kb.pdf --strategy paragraph"
        )

    query_embedding = embedder.embed_query(query)
    results = store.search(query_embedding, top_k=top_k, strategy=strategy, filename=filename)
    if min_score is not None:
        results = [r for r in results if r.similarity >= min_score]
    if not results:
        raise NoResultsError(
            f'No results for "{query}"'
            + (f" with similarity >= {min_score}" if min_score is not None else "")
            + ". Try a broader query or a lower --min-score."
        )
    return results


def _describe_scope(strategy: str | None, filename: str | None) -> str:
    parts = []
    if strategy:
        parts.append(f"strategy '{strategy}'")
    if filename:
        parts.append(f"file '{filename}'")
    return f" for {' and '.join(parts)}" if parts else " in the database"
