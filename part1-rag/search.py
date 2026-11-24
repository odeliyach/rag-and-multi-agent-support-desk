"""Semantic search over indexed document chunks.

Examples:
    python search.py --query "login issue"
    python search.py --query "how do I get a refund?" --top-k 3 --strategy paragraph
    python search.py --query "two-factor authentication" --file support_kb.pdf --full
"""

from __future__ import annotations

import argparse
import sys
import textwrap

from docindex.chunkers import STRATEGIES
from docindex.cli_support import run_cli, setup_console


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="Search indexed documents by meaning (cosine similarity).")
    parser.add_argument("--query", required=True, help="Natural-language search query.")
    parser.add_argument("--top-k", type=int, default=5, help="Number of results to return. Default: 5.")
    parser.add_argument("--strategy", choices=STRATEGIES, help="Only search chunks made with this strategy.")
    parser.add_argument("--file", dest="filename", help="Only search chunks from this file name (e.g. support_kb.pdf).")
    parser.add_argument("--min-score", type=float, help="Hide results with cosine similarity below this value (0-1).")
    parser.add_argument("--full", action="store_true", help="Print the full chunk text instead of a snippet.")
    parser.add_argument("--verbose", action="store_true", help="Show debug logs and tracebacks.")
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    setup_console(args.verbose)

    def run() -> int:
        from docindex.config import load_settings
        from docindex.db import VectorStore
        from docindex.embeddings import GeminiEmbedder
        from docindex.pipeline import search

        settings = load_settings()
        with VectorStore.connect(settings.postgres_url) as store:
            results = search(
                args.query,
                embedder=GeminiEmbedder(settings.gemini_api_key),
                store=store,
                top_k=args.top_k,
                strategy=args.strategy,
                filename=args.filename,
                min_score=args.min_score,
            )

        print(f'Top {len(results)} results for "{args.query}"\n')
        for rank, r in enumerate(results, start=1):
            print(f"#{rank}  score={r.similarity:.4f}  {r.filename}  [{r.split_strategy}, chunk {r.chunk_index}]")
            text = r.chunk_text if args.full else textwrap.shorten(
                r.chunk_text.replace("\n", " "), width=300, placeholder=" ..."
            )
            print(textwrap.indent(textwrap.fill(text, width=100), "    "))
            print()
        return 0

    return run_cli(run, args.verbose)


if __name__ == "__main__":
    sys.exit(main())
