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
#: Default overlap as a share of the chunk size (200 characters for the default 1000).
DEFAULT_OVERLAP_RATIO = 0.2
DEFAULT_OVERLAP = int(DEFAULT_CHUNK_SIZE * DEFAULT_OVERLAP_RATIO)
#: Upper bound for --chunk-size. gemini-embedding-001 accepts up to 2048 tokens per input.
#: English averages ~4 characters per token, but Hebrew and other scripts use more tokens
#: per character, so 4000 characters keeps every chunk safely inside the limit.
MAX_CHUNK_SIZE = 4000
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
    if chunk_size > MAX_CHUNK_SIZE:
        raise ValueError(
            f"--chunk-size must be at most {MAX_CHUNK_SIZE} characters "
            "(larger chunks can exceed the embedding model's input limit)."
        )
    if overlap < 0:
        raise ValueError("--overlap cannot be negative.")
    if overlap > chunk_size // 2:
        # A larger overlap multiplies the number of chunks (and API calls) with little benefit:
        # at 99% overlap a 3,000-character text would produce ~200 chunks.
        raise ValueError("--overlap must be at most half of --chunk-size.")


def default_overlap(chunk_size: int) -> int:
    """Overlap used when --overlap is not given: 20% of the chunk size."""
    return int(chunk_size * DEFAULT_OVERLAP_RATIO)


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
# Words that end with a dot but usually do not end a sentence. No list can be complete,
# and that is acceptable: sentences are packed together into chunks anyway, so a missed
# abbreviation only matters if a chunk boundary happens to fall right after it. Dotted
# forms such as "U.S.", "Ph.D.", "a.m." are recognized by shape (see _is_abbreviation).
_ABBREVIATIONS = {
    # titles and names
    "mr", "mrs", "ms", "dr", "prof", "jr", "sr", "st", "gen", "gov", "sen", "rep",
    # common Latin and English short forms
    "etc", "vs", "cf", "al", "approx", "est", "no", "fig", "vol", "pp", "ch", "sec",
    "ext", "tel", "dept", "min", "max", "inc", "ltd", "co", "corp", "ave", "rd", "mt",
    # months
    "jan", "feb", "mar", "apr", "jun", "jul", "aug", "sep", "sept", "oct", "nov", "dec",
}
_CLOSERS = "\"')\\]”’»」』"  # straight and curly quotes, brackets, CJK quotes
_OPENERS = "\"'([“‘«「『"
# Candidate boundary: Latin "." "!" "?" followed by whitespace, or a CJK full stop
# ("。" "！" "？"), which is not followed by a space in Chinese or Japanese text.
_SENTENCE_END = re.compile(
    rf"[.!?]+[{_CLOSERS}]*\s+|[。！？]+[{_CLOSERS}]*\s*"
)
_DOTTED_ABBREVIATION = re.compile(r"^(?:[^\W\d_]{1,3}\.)+[^\W\d_]{1,3}$")  # u.s, ph.d, e.g, a.m


def _is_abbreviation(token: str) -> bool:
    """``token`` is the word before a dot, lowercased, without the final dot."""
    return (
        token in _ABBREVIATIONS
        or bool(_DOTTED_ABBREVIATION.match(token))
        or (len(token) == 1 and token.isascii() and token.isalpha())  # initials: "J. Smith"
    )


def split_sentences(text: str) -> list[str]:
    """Split text into sentences with a lightweight rule-based splitter.

    Boundaries are ``. ! ?`` (optionally followed by a closing quote or bracket, straight
    or curly) plus whitespace, and then any character that is not a lowercase letter:
    an uppercase letter, a letter from a script without case (Hebrew, Arabic), a digit
    or an opening quote. CJK full stops ("。") are boundaries too. Abbreviations
    ("e.g.", "Dr.", "U.S.", "Jan.") and single initials ("J. Smith") do not end a
    sentence. Paragraph breaks always end a sentence. Decimals ("3.5") are safe because
    there is no whitespace after the dot.

    When in doubt the splitter does *not* split: two sentences glued together still
    end up in the same chunk, while a sentence cut in half loses meaning.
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
            if not next_char:
                continue  # end of paragraph; the tail is added below
            starts_sentence = (
                (next_char.isalpha() and not next_char.islower())  # "A", or caseless like Hebrew
                or next_char.isdigit()
                or next_char in _OPENERS
            )
            if not starts_sentence:
                continue
            last_word = paragraph[start : match.start()].split()[-1:] or [""]
            if paragraph[match.start()] == "." and _is_abbreviation(last_word[0].lower().rstrip(".")):
                continue
            sentences.append(paragraph[start:end].strip())
            start = end
        tail = paragraph[start:].strip()
        if tail:
            sentences.append(tail)
    return sentences


def _looks_like_heading(sentence: str) -> bool:
    """Short line without sentence-ending punctuation, e.g. "Two-factor authentication"."""
    return len(sentence) < MIN_PARAGRAPH_CHARS and not sentence.rstrip(_CLOSERS).endswith(
        (".", "!", "?", "。", "！", "？")
    )


def sentence_chunks(text: str, chunk_size: int) -> list[str]:
    """Pack whole sentences into chunks of at most ``chunk_size`` characters.

    A sentence is never split, unless it alone is longer than ``chunk_size``; in that
    case it falls back to fixed-size windows (no overlap). A heading starts a new
    chunk, so it stays with the text it introduces instead of trailing the previous one.
    """
    validate_chunk_params(chunk_size, 0)
    chunks: list[str] = []
    current: list[str] = []
    current_len = 0
    current_has_body = False  # True once the current chunk holds a non-heading sentence

    for sentence in split_sentences(text):
        if len(sentence) > chunk_size:
            if current:
                chunks.append(" ".join(current))
                current, current_len, current_has_body = [], 0, False
            chunks.extend(fixed_size_chunks(sentence, chunk_size, 0))
            continue
        is_heading = _looks_like_heading(sentence)
        if is_heading and current_has_body:
            chunks.append(" ".join(current))
            current, current_len, current_has_body = [], 0, False
        added = len(sentence) + (1 if current else 0)
        if current and current_len + added > chunk_size:
            # Headings at the end of the full chunk move forward with the next sentence.
            carried: list[str] = []
            while len(current) > 1 and _looks_like_heading(current[-1]):
                carried.insert(0, current.pop())
            carried_len = len(" ".join(carried + [sentence]))
            if carried and carried_len > chunk_size:  # cannot carry them; keep as they were
                current.extend(carried)
                carried = []
            chunks.append(" ".join(current))
            current = carried + [sentence]
            current_len = len(" ".join(current))
            current_has_body = not is_heading
        else:
            current.append(sentence)
            current_len += added
            current_has_body = current_has_body or not is_heading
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
