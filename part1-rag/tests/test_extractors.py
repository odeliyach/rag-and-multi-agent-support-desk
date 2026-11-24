import pytest

from docindex.errors import (
    DocumentReadError,
    InputFileNotFoundError,
    NoExtractableTextError,
    UnsupportedFileTypeError,
)
from docindex.extractors import clean_text, extract_document

from .conftest import BILLING_TEXT, build_docx, build_pdf


# ---- cleaning ------------------------------------------------------------ #
def test_clean_text_joins_lines_and_keeps_paragraphs():
    raw = "First line\nsecond line.\n\n\n  Next   paragraph\t here.  "
    assert clean_text(raw) == "First line second line.\n\nNext paragraph here."


def test_clean_text_fixes_hyphenation_ligatures_and_control_chars():
    raw = "The infor-\nmation is in the ﬁle.\x00\r\n"
    assert clean_text(raw) == "The information is in the file."


def test_clean_text_whitespace_only_is_empty():
    assert clean_text(" \n\t\n \x00 ") == ""


def test_clean_text_removes_invisible_characters():
    assert clean_text("﻿hello​ wor‏ld") == "hello world"
    assert clean_text("infor­mation and infor­\nmation") == "information and information"
    assert clean_text("‏‎​﻿") == ""  # only invisible chars = no text


def test_table_rendering_by_shape():
    from docindex.extractors import _table_to_text

    assert _table_to_text([["Name", "John"], ["Email", "j@x.com"]]) == "Name: John.\nEmail: j@x.com."
    assert _table_to_text([["Plan", "Price", "Users"], ["Starter", "19 USD", "3"]]) == \
        "Starter - Price: 19 USD; Users: 3."
    assert _table_to_text([["Only"], ["column"]]) == "Only.\ncolumn."
    assert _table_to_text([["a", "b", "c"], ["d", "e"]]) == "a | b | c.\nd | e."


# ---- extraction ---------------------------------------------------------- #
def test_extract_pdf_keeps_paragraph_breaks(sample_pdf):
    doc = extract_document(sample_pdf)
    assert doc.file_type == "pdf" and doc.page_count == 1
    assert doc.filename == "kb.pdf"  # basename only
    paragraphs = doc.text.split("\n\n")
    assert "Login issues" in paragraphs
    assert any(p.startswith("Customers who cannot log in") for p in paragraphs)
    assert len(doc.sha256) == 64


def test_extract_docx_includes_table_rows_with_headers(sample_docx):
    doc = extract_document(sample_docx)
    assert BILLING_TEXT in doc.text
    assert "Starter - Price: 19 USD; Users: 3." in doc.text
    # Two different cells with the same text must both survive.
    assert "Enterprise - Price: Custom; Users: Custom." in doc.text


def test_missing_file(tmp_path):
    with pytest.raises(InputFileNotFoundError):
        extract_document(tmp_path / "nope.pdf")


def test_directory_is_rejected(tmp_path):
    with pytest.raises(InputFileNotFoundError):
        extract_document(tmp_path)


@pytest.mark.parametrize("name", ["notes.txt", "old.doc", "noext"])
def test_unsupported_extension(tmp_path, name):
    path = tmp_path / name
    path.write_text("hello")
    with pytest.raises(UnsupportedFileTypeError):
        extract_document(path)


def test_renamed_text_file_is_detected_by_content(tmp_path):
    fake = tmp_path / "fake.pdf"
    fake.write_text("I am not really a PDF")
    with pytest.raises(UnsupportedFileTypeError, match="not a valid PDF"):
        extract_document(fake)


def test_zip_that_is_not_docx(tmp_path):
    import zipfile

    path = tmp_path / "archive.docx"
    with zipfile.ZipFile(path, "w") as zf:
        zf.writestr("hello.txt", "hi")
    with pytest.raises(UnsupportedFileTypeError, match="not a valid Word"):
        extract_document(path)


def test_corrupt_pdf(tmp_path):
    path = tmp_path / "broken.pdf"
    path.write_bytes(b"%PDF-1.4\n garbage without any objects")
    with pytest.raises((DocumentReadError, NoExtractableTextError)):
        extract_document(path)


def test_pdf_without_text(tmp_path):
    path = build_pdf(tmp_path / "blank.pdf", [])
    with pytest.raises(NoExtractableTextError, match="scanned"):
        extract_document(path)


def test_docx_without_text(tmp_path):
    path = build_docx(tmp_path / "blank.docx", ["", "   "])
    with pytest.raises(NoExtractableTextError):
        extract_document(path)
