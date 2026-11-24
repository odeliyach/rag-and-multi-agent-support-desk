"""Index a PDF or DOCX file into PostgreSQL + pgvector.

Examples:
    python index_documents.py --file ./sample_docs/support_kb.pdf --strategy paragraph
    python index_documents.py --file ./sample_docs/billing_policy.docx --strategy fixed --chunk-size 800 --overlap 150
    python index_documents.py --file ./sample_docs/support_kb.pdf --strategy sentence --dry-run
"""

from __future__ import annotations

import argparse
import sys
import textwrap

from docindex.chunkers import DEFAULT_CHUNK_SIZE, MAX_CHUNK_SIZE, STRATEGIES, default_overlap
from docindex.cli_support import run_cli, setup_console


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Extract text from a PDF/DOCX file, chunk it, embed it with Gemini and store it in pgvector.",
    )
    parser.add_argument("--file", required=True, help="Path to a .pdf or .docx file.")
    parser.add_argument("--strategy", required=True, choices=STRATEGIES, help="Chunking strategy.")
    parser.add_argument(
        "--chunk-size", type=int, default=DEFAULT_CHUNK_SIZE,
        help=f"Max characters per chunk (all strategies), 50 to {MAX_CHUNK_SIZE}. Default: {DEFAULT_CHUNK_SIZE}.",
    )
    parser.add_argument(
        "--overlap", type=int, default=None,
        help="Characters shared between consecutive chunks ('fixed' only), at most half of "
             "--chunk-size. Default: 20%% of --chunk-size (200 for 1000).",
    )
    parser.add_argument("--force", action="store_true", help="Re-index even if the document is unchanged.")
    parser.add_argument(
        "--dry-run", action="store_true",
        help="Only extract and chunk, then preview the chunks. No API key or database needed.",
    )
    parser.add_argument("--verbose", action="store_true", help="Show debug logs and tracebacks.")
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    setup_console(args.verbose)

    def run() -> int:
        if args.overlap is not None and args.strategy != "fixed":
            print("Note: --overlap only applies to the 'fixed' strategy and is ignored.", file=sys.stderr)
        overlap = default_overlap(args.chunk_size) if args.overlap is None else args.overlap

        if args.dry_run:
            return _dry_run(args.file, args.strategy, args.chunk_size, overlap)

        # Imported lazily so --dry-run and --help work without the full dependency stack.
        from docindex.config import load_settings
        from docindex.db import VectorStore
        from docindex.embeddings import GeminiEmbedder
        from docindex.pipeline import index_file

        settings = load_settings()
        print(f"Indexing {args.file} (strategy={args.strategy})")
        # Connect before embedding: a DB problem should fail fast, before spending API quota.
        with VectorStore.connect(settings.postgres_url) as store:
            report = index_file(
                args.file, args.strategy, args.chunk_size, overlap,
                embedder=GeminiEmbedder(settings.gemini_api_key),
                store=store,
                force=args.force,
            )
        status = "unchanged" if report.skipped else "indexed"
        print(f"Done: {report.filename} {status}, {report.chunk_count} chunks, {report.seconds:.1f}s")
        return 0

    return run_cli(run, args.verbose)


def _dry_run(path: str, strategy: str, chunk_size: int, overlap: int) -> int:
    from docindex.pipeline import prepare_chunks

    document, chunks = prepare_chunks(path, strategy, chunk_size, overlap)
    print(f"Dry run: {document.filename} ({document.file_type.upper()}), strategy={strategy}")
    print(f"Extracted {len(document.text):,} characters -> {len(chunks)} chunks\n")
    for i, chunk in enumerate(chunks):
        preview = textwrap.shorten(chunk.replace("\n", " "), width=110, placeholder=" ...")
        print(f"[{i:>3}] {len(chunk):>4} chars | {preview}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
