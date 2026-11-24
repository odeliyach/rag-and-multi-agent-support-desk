"""Generate a large DOCX (~65,000 characters) for load and rate-limit testing.

    python experiments/make_large_doc.py

It repeats the paragraphs of sample_docs/support_kb.pdf 20 times, each prefixed with a
section number, and writes experiments/data/large_support_kb.docx.
"""

from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from docindex.extractors import extract_document  # noqa: E402

SOURCE = ROOT / "sample_docs" / "support_kb.pdf"
OUT = Path(__file__).resolve().parent / "data" / "large_support_kb.docx"
REPEATS = 20


def main() -> None:
    import docx

    paragraphs = extract_document(SOURCE).text.split("\n\n")
    document = docx.Document()
    for i in range(REPEATS):
        for paragraph in paragraphs:
            document.add_paragraph(f"Section {i + 1}. {paragraph}")
    OUT.parent.mkdir(parents=True, exist_ok=True)
    document.save(str(OUT))
    print(f"wrote {OUT.relative_to(ROOT)} ({len(paragraphs) * REPEATS} paragraphs)")


if __name__ == "__main__":
    main()
