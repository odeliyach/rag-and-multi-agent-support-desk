"""Text extraction from PDF and DOCX files, plus text cleaning."""

from __future__ import annotations

import hashlib
import re
import unicodedata
import zipfile
from dataclasses import dataclass
from pathlib import Path

from .errors import (
    DocumentReadError,
    InputFileNotFoundError,
    NoExtractableTextError,
    UnsupportedFileTypeError,
)

SUPPORTED_EXTENSIONS = {".pdf": "pdf", ".docx": "docx"}

_PDF_MAGIC = b"%PDF-"
_ZIP_MAGIC = b"PK\x03\x04"


@dataclass(frozen=True)
class ExtractedDocument:
    """Clean text of one document plus the metadata we store alongside it."""

    filename: str  # basename only, never the full path
    file_type: str  # "pdf" | "docx"
    text: str
    sha256: str  # hash of the raw file bytes, used to detect changes on re-index
    page_count: int | None = None  # PDFs only


# --------------------------------------------------------------------------- #
# File-type detection
# --------------------------------------------------------------------------- #
def detect_file_type(path: Path) -> str:
    """Return ``"pdf"`` or ``"docx"``, or raise a user-facing error.

    The extension is checked first, then the file signature ("magic bytes"), so a
    renamed text file is rejected with a clear message instead of a parser crash.
    """
    if not path.exists():
        raise InputFileNotFoundError(f"File not found: {path}")
    if not path.is_file():
        raise InputFileNotFoundError(f"Not a regular file: {path}")

    file_type = SUPPORTED_EXTENSIONS.get(path.suffix.lower())
    if file_type is None:
        supported = ", ".join(SUPPORTED_EXTENSIONS)
        shown = path.suffix or "(no extension)"
        raise UnsupportedFileTypeError(
            f"Unsupported file type '{shown}' for {path.name}. Supported types: {supported}."
        )

    with path.open("rb") as fh:
        head = fh.read(8)

    if file_type == "pdf" and not head.startswith(_PDF_MAGIC):
        raise UnsupportedFileTypeError(
            f"{path.name} has a .pdf extension but is not a valid PDF file."
        )
    if file_type == "docx" and not (head.startswith(_ZIP_MAGIC) and _is_docx_package(path)):
        raise UnsupportedFileTypeError(
            f"{path.name} has a .docx extension but is not a valid Word (.docx) file. "
            f"Note: legacy .doc files are not supported."
        )
    return file_type


def _is_docx_package(path: Path) -> bool:
    try:
        with zipfile.ZipFile(path) as zf:
            return "word/document.xml" in zf.namelist()
    except zipfile.BadZipFile:
        return False


# --------------------------------------------------------------------------- #
# Extraction
# --------------------------------------------------------------------------- #
def extract_document(path: str | Path) -> ExtractedDocument:
    """Validate, read and clean a PDF/DOCX file.

    Raises:
        InputFileNotFoundError, UnsupportedFileTypeError, DocumentReadError,
        NoExtractableTextError
    """
    path = Path(path)
    file_type = detect_file_type(path)
    raw_bytes = path.read_bytes()

    if file_type == "pdf":
        raw_text, page_count = _extract_pdf(path)
    else:
        raw_text, page_count = _extract_docx(path), None

    text = clean_text(raw_text)
    if not text:
        hint = (
            " It may be a scanned/image-only PDF (OCR is not supported)."
            if file_type == "pdf"
            else ""
        )
        raise NoExtractableTextError(f"No extractable text found in {path.name}.{hint}")

    return ExtractedDocument(
        filename=path.name,
        file_type=file_type,
        text=text,
        sha256=hashlib.sha256(raw_bytes).hexdigest(),
        page_count=page_count,
    )


def _extract_pdf(path: Path) -> tuple[str, int]:
    from pypdf import PdfReader
    from pypdf.errors import PyPdfError

    try:
        reader = PdfReader(path)
        if reader.is_encrypted:
            # Many "protected" PDFs only restrict editing and open with an empty password.
            try:
                reader.decrypt("")
                _ = reader.pages[0]  # force a read to confirm decryption worked
            except Exception as exc:  # noqa: BLE001 - any failure here means "locked"
                raise DocumentReadError(
                    f"{path.name} is password-protected and cannot be read."
                ) from exc
        pages = [_extract_pdf_page(page) for page in reader.pages]
    except DocumentReadError:
        raise
    except (PyPdfError, ValueError, KeyError, OSError) as exc:
        raise DocumentReadError(f"{path.name} could not be read as a PDF (file may be corrupt).") from exc

    # Page boundaries are treated as paragraph boundaries.
    return "\n\n".join(pages), len(pages)


def _extract_pdf_page(page) -> str:
    """Extract one page, preferring pypdf's layout mode.

    The default mode drops the vertical gaps between paragraphs (every line ends with a
    single newline), which makes paragraph-based chunking impossible. Layout mode keeps
    those gaps as blank lines. Fall back to the default mode if layout mode fails or
    finds nothing.
    """
    try:
        text = page.extract_text(extraction_mode="layout") or ""
    except Exception:  # noqa: BLE001 - layout mode is best-effort
        text = ""
    return text if text.strip() else (page.extract_text() or "")


def _extract_docx(path: Path) -> str:
    import docx
    from docx.table import Table

    try:
        document = docx.Document(str(path))
    except Exception as exc:  # python-docx raises a variety of low-level errors
        raise DocumentReadError(f"{path.name} could not be read as a Word document (file may be corrupt).") from exc

    blocks: list[str] = []
    # iter_inner_content() yields paragraphs and tables in document order.
    for item in document.iter_inner_content():
        if isinstance(item, Table):
            # The whole table is one block, so rows stay together with the header row.
            rows = []
            for row in item.rows:
                # A merged cell is returned once per grid column it spans (same underlying
                # XML element); keep it once. Distinct cells with equal text are all kept.
                seen, values = set(), []
                for cell in row.cells:
                    if id(cell._tc) in seen:
                        continue
                    seen.add(id(cell._tc))
                    if cell.text.strip():
                        values.append(cell.text.strip())
                if values:
                    rows.append(values)
            if rows:
                blocks.append(_table_to_text(rows))
        else:
            if item.text.strip():
                blocks.append(item.text)
    return "\n\n".join(blocks)


def _table_to_text(rows: list[list[str]]) -> str:
    """Render table rows as self-describing sentences, so each row makes sense after chunking.

    * 2 columns: treated as key/value pairs ("Email: j@x.com."). This also reads well
      when the first row is a header ("Plan: Price.").
    * 3+ columns with equal row widths: the first row is the header, and each data row
      becomes "Business - Monthly price: 49 USD; Users: Up to 25."
    * Anything else (irregular rows, single column): "a | b | c."
    """
    def sentence(text: str) -> str:
        return text.rstrip(". ") + "."

    widths = {len(row) for row in rows}
    if widths == {2}:
        return "\n".join(sentence(f"{key}: {value}") for key, value in rows)
    if len(widths) == 1 and widths.pop() >= 3 and len(rows) > 1:
        header = rows[0]
        return "\n".join(
            sentence(f"{row[0]} - " + "; ".join(f"{h}: {v}" for h, v in zip(header[1:], row[1:])))
            for row in rows[1:]
        )
    return "\n".join(sentence(" | ".join(row)) for row in rows)


# --------------------------------------------------------------------------- #
# Cleaning
# --------------------------------------------------------------------------- #
_CONTROL_CHARS = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]")
# Invisible formatting characters that NFKC keeps: soft hyphen, zero-width space,
# left-to-right / right-to-left marks and embeddings (common in Hebrew and Arabic
# documents), word joiner, byte-order mark. They carry no meaning for search.
# Zero-width (non-)joiners U+200C/U+200D are kept: they affect spelling in some scripts.
_INVISIBLE = re.compile("[­​‎‏‪-‮⁠-⁤﻿]")
_SOFT_HYPHEN_LINEBREAK = re.compile("­[ \t]*\n[ \t]*")
_HYPHEN_LINEBREAK = re.compile(r"(\w)-\n(\w)")
_PARAGRAPH_BREAK = re.compile(r"\n\s*\n")
_SPACES = re.compile(r"[ \t ]+")


def clean_text(raw: str) -> str:
    """Normalize extracted text while keeping paragraph structure.

    * Unicode NFKC (turns PDF ligatures such as "ﬁ" into "fi", unifies spaces).
    * Removes control characters (null bytes etc.) and invisible formatting characters
      (soft hyphens, zero-width spaces, RTL/LTR marks, byte-order marks).
    * Re-joins words hyphenated across a line break ("infor-\\nmation").
    * Joins lines inside a paragraph; keeps blank lines between paragraphs.

    Trade-off: NFKC also flattens superscripts ("m²" becomes "m2"). Acceptable for
    search, and needed for the ligature fix.
    """
    text = unicodedata.normalize("NFKC", raw)
    text = text.replace("\r\n", "\n").replace("\r", "\n")
    text = _CONTROL_CHARS.sub("", text)
    text = _SOFT_HYPHEN_LINEBREAK.sub("", text)  # "infor­\nmation" -> "information"
    text = _INVISIBLE.sub("", text)
    text = _HYPHEN_LINEBREAK.sub(r"\1\2", text)

    paragraphs = []
    for block in _PARAGRAPH_BREAK.split(text):
        lines = [_SPACES.sub(" ", line).strip() for line in block.split("\n")]
        paragraph = " ".join(line for line in lines if line)
        if paragraph:
            paragraphs.append(paragraph)
    return "\n\n".join(paragraphs)
