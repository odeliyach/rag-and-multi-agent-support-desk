"""Compare chunking strategies and sizes on a small labeled query set.

    python experiments/evaluate_chunking.py

For every configuration, both sample documents are chunked and embedded, and each
labeled question is matched against the chunks by cosine similarity, in memory
(nothing is written to the database). A question counts as answered at rank r when
the r-th closest chunk contains the phrase that answers it.

Metrics:
    hit@1  share of questions whose best chunk contains the answer
    hit@3  share of questions with the answer in the top 3
    MRR    mean reciprocal rank (1 = always first, 0.5 = always second, ...)

Uses about 200 embeddings of the Gemini quota (free tier: 1,000 per day).
Results are printed and saved to experiments/results/chunking_eval.md.
"""

from __future__ import annotations

import re
import sys
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from docindex.chunkers import chunk_text, default_overlap  # noqa: E402
from docindex.config import load_settings  # noqa: E402
from docindex.embeddings import GeminiEmbedder  # noqa: E402
from docindex.extractors import extract_document  # noqa: E402

DOCS = [ROOT / "sample_docs" / "support_kb.pdf", ROOT / "sample_docs" / "billing_policy.docx"]
RESULTS = Path(__file__).resolve().parent / "results" / "chunking_eval.md"

# (question, phrase that appears in the passage that answers it)
QUERIES = [
    ("login issue", "Invalid email or password"),
    ("my account is locked after too many attempts", "locked for 15 minutes"),
    ("the password reset link expired", "valid for 30 minutes"),
    ("I lost my phone and can't get the 2FA code", "backup codes"),
    ("the dashboard is very slow", "slow dashboards"),
    ("the API keeps returning 503", "500 or 503"),
    ("how fast do you answer an urgent ticket", "within 4 hours"),
    ("can I get my money back on a yearly plan", "refunded in full within 14 days"),
    ("what happens if my card payment fails", "retry automatically"),
    ("price of the Business plan", "Business - Monthly price: 49 USD"),
    ("what happens to my data if I cancel", "kept for 30 days"),
    ("I no longer have access to my registered email", "proof of ownership"),
    ("who approves a refund of 800 dollars", "billing team lead"),
    ("where can I download my invoices", "Invoices are emailed"),
]

CONFIGS = [
    ("fixed", 300), ("fixed", 500), ("fixed", 1000),
    ("sentence", 300), ("sentence", 500), ("sentence", 1000),
    ("paragraph", 500), ("paragraph", 1000),
]


def _norm(text: str) -> str:
    return re.sub(r"\s+", " ", text)


def _dot(a, b) -> float:
    return sum(x * y for x, y in zip(a, b))  # vectors are unit length, so dot = cosine


def main() -> None:
    embedder = GeminiEmbedder(load_settings().gemini_api_key)
    texts = [extract_document(p).text for p in DOCS]
    query_vectors = [embedder.embed_query(q) for q, _ in QUERIES]

    header = f"| {'Configuration':<16} | Chunks | Avg length | hit@1 | hit@3 | MRR  |"
    lines = [header, "|" + "|".join("-" * (len(c)) for c in header.split("|")[1:-1]) + "|"]
    print(header)
    for strategy, size in CONFIGS:
        chunks = [c for t in texts for c in chunk_text(t, strategy, size, default_overlap(size))]
        vectors = embedder.embed_documents(chunks)
        hit1 = hit3 = rr = 0.0
        for (_, phrase), qv in zip(QUERIES, query_vectors):
            ranked = sorted(range(len(chunks)), key=lambda i: -_dot(qv, vectors[i]))
            rank = next((r for r, i in enumerate(ranked, 1) if phrase in _norm(chunks[i])), None)
            if rank:
                hit1 += rank == 1
                hit3 += rank <= 3
                rr += 1 / rank
        n = len(QUERIES)
        avg = sum(map(len, chunks)) // len(chunks)
        row = (f"| {strategy + ' ' + str(size):<16} | {len(chunks):>6} | {avg:>10} | "
               f"{hit1 / n:>5.0%} | {hit3 / n:>5.0%} | {rr / n:.2f} |")
        print(row, flush=True)
        lines.append(row)

    RESULTS.parent.mkdir(parents=True, exist_ok=True)
    RESULTS.write_text(
        f"# Chunking evaluation\n\nRun: {datetime.now():%Y-%m-%d %H:%M}, model {embedder.model_name}, "
        f"{len(QUERIES)} labeled questions over {', '.join(p.name for p in DOCS)}.\n\n"
        + "\n".join(lines) + "\n",
        encoding="utf-8",
    )
    print(f"\nSaved to {RESULTS.relative_to(ROOT)}")


if __name__ == "__main__":
    main()
