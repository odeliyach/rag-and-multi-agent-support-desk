"""Three chunking strategies: fixed-size with overlap, sentence-based, paragraph-based.

All functions take *cleaned* text (see ``extractors.clean_text``): paragraphs are
separated by a blank line and lines inside a paragraph are already joined.
Every strategy guarantees that no chunk is longer than ``chunk_size`` characters,
so a chunk always fits the embedding model's input limit.
"""

from __future__ import annotations

import re

STRATEGIES = ("fixed", "sentence", "paragraph")

DEFAULT_CHUNK_SIZE = 1000
DEFAULT_OVERLAP = 200
#: Paragraphs shorter than this (typically headings) are merged into the next paragraph.
MIN_PARAGRAPH_CHARS = 80

_PARAGRAPH_BREAK = re.compile(r"\n\s*\n")


def chunk_text(
    text: str,
    strategy: str,
    chunk_size: int = DEFAULT_CHUNK_SIZE,
    overlap: int = DEFAULT_OVERLAP,
) -> list[str]:
    """Split ``text`` with the given strategy. ``overlap`` only applies to ``fixed``."""
    if strategy == "fixed":
        return fixed_size_chunks(text, chunk_size, overlap)
    if strategy == "sentence":
        return sentence_chunks(text, chunk_size)
    if strategy == "paragraph":
        return paragraph_chunks(text, chunk_size)
    raise ValueError(f"Unknown strategy '{strategy}'. Choose one of: {', '.join(STRATEGIES)}.")


def validate_chunk_params(chunk_size: int, overlap: int) -> None:
    """Raise ``ValueError`` with a readable message for invalid parameters."""
    if chunk_size < 50:
        raise ValueError("--chunk-size must be at least 50 characters.")
    if overlap < 0:
        raise ValueError("--overlap cannot be negative.")
    if overlap >= chunk_size:
        raise ValueError("--overlap must be smaller than --chunk-size.")


# --------------------------------------------------------------------------- #
# 1. Fixed size with overlap
# --------------------------------------------------------------------------- #
def fixed_size_chunks(text: str, chunk_size: int, overlap: int) -> list[str]:
    """Character windows of at most ``chunk_size``, each sharing ~``overlap`` chars with the previous one.

    Cuts are moved back to the nearest whitespace (if one exists in the second half
    of the window) so words are not split in the middle.
    """
    validate_chunk_params(chunk_size, overlap)
    text = text.strip()
    chunks: list[str] = []
    start, n = 0, len(text)

    while start < n:
        end = min(start + chunk_size, n)
        if end < n:
            cut = text.rfind(" ", start + chunk_size // 2, end)
            cut_nl = text.rfind("\n", start + chunk_size // 2, end)
            cut = max(cut, cut_nl)
            if cut > start:
                end = cut
        piece = text[start:end].strip()
        if piece:
            chunks.append(piece)
        if end >= n:
            break

        next_start = end - overlap
        # Start the overlap at a word boundary rather than mid-word.
        if 0 < next_start < end and not text[next_start - 1].isspace():
            boundary = text.find(" ", next_start, end)
            if boundary != -1:
                next_start = boundary + 1
        start = max(next_start, start + 1)  # always make progress
    return chunks


# --------------------------------------------------------------------------- #
# 2. Sentence based
# --------------------------------------------------------------------------- #
_ABBREVIATIONS = {
    "e.g", "i.e", "etc", "vs", "mr", "mrs", "ms", "dr", "prof", "inc", "ltd",
    "co", "no", "fig", "st", "jr", "sr", "approx", "dept", "min", "max",
}
# Candidate boundary: sentence punctuation, optional closing quote/bracket, whitespace.
_SENTENCE_END = re.compile(r"[.!?]+[\"')\]]*\s+")


def split_sentences(text: str) -> list[str]:
    """Split text into sentences with a lightweight rule-based splitter.

    Boundaries are ``. ! ?`` followed by whitespace and an uppercase letter, digit
    or opening quote. Common abbreviations ("e.g.", "Dr.") and single initials
    ("J. Smith") do not end a sentence. Paragraph breaks always end a sentence.
    Decimals ("3.5") are safe because there is no whitespace after the dot.
    """
    sentences: list[str] = []
    for paragraph in _PARAGRAPH_BREAK.split(text):
        paragraph = paragraph.strip()
        if not paragraph:
            continue
        start = 0
        for match in _SENTENCE_END.finditer(paragraph):
            end = match.end()
            next_char = paragraph[end : end + 1]
            if not next_char or not (next_char.isupper() or next_char.isdigit() or next_char in "\"'(["):
                continue
            last_word = paragraph[start : match.start()].split()[-1:] or [""]
            token = last_word[0].lower().rstrip(".")
            if token in _ABBREVIATIONS or (len(token) == 1 and token.isalpha()):
                continue
            sentences.append(paragraph[start:end].strip())
            start = end
        tail = paragraph[start:].strip()
        if tail:
            sentences.append(tail)
    return sentences


def sentence_chunks(text: str, chunk_size: int) -> list[str]:
    """Pack whole sentences into chunks of at most ``chunk_size`` characters.

    A sentence is never split, unless it alone is longer than ``chunk_size``; in that
    case it falls back to fixed-size windows (no overlap).
    """
    validate_chunk_params(chunk_size, 0)
    chunks: list[str] = []
    current: list[str] = []
    current_len = 0

    for sentence in split_sentences(text):
        if len(sentence) > chunk_size:
            if current:
                chunks.append(" ".join(current))
                current, current_len = [], 0
            chunks.extend(fixed_size_chunks(sentence, chunk_size, 0))
            continue
        added = len(sentence) + (1 if current else 0)
        if current and current_len + added > chunk_size:
            chunks.append(" ".join(current))
            current, current_len = [sentence], len(sentence)
        else:
            current.append(sentence)
            current_len += added
    if current:
        chunks.append(" ".join(current))
    return chunks


# --------------------------------------------------------------------------- #
# 3. Paragraph based
# --------------------------------------------------------------------------- #
def paragraph_chunks(text: str, chunk_size: int, min_chars: int = MIN_PARAGRAPH_CHARS) -> list[str]:
    """One chunk per paragraph.

    * Short fragments (headings, captions) are merged into the following paragraph,
      so a heading stays with the content it describes.
    * Paragraphs longer than ``chunk_size`` are split on sentence boundaries.
    """
    validate_chunk_params(chunk_size, 0)
    paragraphs = [p.strip() for p in _PARAGRAPH_BREAK.split(text) if p.strip()]

    merged: list[str] = []
    pending = ""
    for paragraph in paragraphs:
        combined = f"{pending}\n{paragraph}" if pending else paragraph
        if len(combined) < min_chars:
            pending = combined  # keep collecting short fragments
            continue
        merged.append(combined)
        pending = ""
    if pending:
        # Trailing short fragment: attach to the last paragraph if it fits, else keep it alone.
        if merged and len(merged[-1]) + 1 + len(pending) <= chunk_size:
            merged[-1] = f"{merged[-1]}\n{pending}"
        else:
            merged.append(pending)

    chunks: list[str] = []
    for paragraph in merged:
        if len(paragraph) <= chunk_size:
            chunks.append(paragraph)
        else:
            chunks.extend(sentence_chunks(paragraph, chunk_size))
    return chunks
