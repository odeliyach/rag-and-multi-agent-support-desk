import pytest

from docindex.chunkers import (
    chunk_text,
    fixed_size_chunks,
    paragraph_chunks,
    sentence_chunks,
    split_sentences,
)

WORDS = " ".join(f"word{i}" for i in range(400))  # ~3,000 characters, no punctuation


# ---- fixed --------------------------------------------------------------- #
def test_fixed_respects_size_and_covers_text():
    chunks = fixed_size_chunks(WORDS, chunk_size=300, overlap=50)
    assert all(len(c) <= 300 for c in chunks)
    assert chunks[0].startswith("word0 ") and chunks[-1].endswith("word399")
    assert len(chunks) > 1


def test_fixed_chunks_overlap_and_do_not_split_words():
    chunks = fixed_size_chunks(WORDS, chunk_size=300, overlap=60)
    for prev, nxt in zip(chunks, chunks[1:]):
        first_word = nxt.split()[0]
        assert first_word in prev.split(), "next chunk should start inside the previous one"
        assert first_word.startswith("word"), "chunks must start on a word boundary"


def test_fixed_zero_overlap_has_no_duplicate_words():
    chunks = fixed_size_chunks(WORDS, chunk_size=300, overlap=0)
    words = " ".join(chunks).split()
    assert words == WORDS.split()


def test_fixed_short_text_is_single_chunk():
    assert fixed_size_chunks("short text", 100, 20) == ["short text"]


def test_fixed_handles_long_unbroken_token():
    chunks = fixed_size_chunks("x" * 250, 100, 10)
    assert all(len(c) <= 100 for c in chunks) and len("".join(chunks)) >= 250


@pytest.mark.parametrize("size,overlap", [(100, 100), (100, 150), (100, -1), (10, 0)])
def test_fixed_rejects_invalid_params(size, overlap):
    with pytest.raises(ValueError):
        fixed_size_chunks(WORDS, size, overlap)


# ---- sentence ------------------------------------------------------------ #
def test_split_sentences_basic():
    text = "Reset your password. Then log in again! Did it work? Yes."
    assert split_sentences(text) == ["Reset your password.", "Then log in again!", "Did it work?", "Yes."]


def test_split_sentences_keeps_abbreviations_decimals_and_initials():
    text = "Contact Dr. Smith, e.g. by email. Version 2.5 is out. J. Doe agreed."
    assert split_sentences(text) == [
        "Contact Dr. Smith, e.g. by email.",
        "Version 2.5 is out.",
        "J. Doe agreed.",
    ]


def test_split_sentences_paragraph_break_ends_sentence():
    assert split_sentences("Heading without dot\n\nBody text here.") == ["Heading without dot", "Body text here."]


def test_sentence_chunks_never_split_sentences():
    sentences = [f"This is sentence number {i} about login issues." for i in range(40)]
    chunks = sentence_chunks(" ".join(sentences), chunk_size=200)
    assert all(len(c) <= 200 for c in chunks)
    rebuilt = split_sentences(" ".join(chunks))
    assert rebuilt == sentences


def test_sentence_chunks_split_oversized_sentence():
    long_sentence = "word " * 100 + "end."
    chunks = sentence_chunks(long_sentence, chunk_size=120)
    assert all(len(c) <= 120 for c in chunks) and len(chunks) > 1


# ---- paragraph ----------------------------------------------------------- #
def test_paragraph_merges_headings_into_next_paragraph():
    text = "Login issues\n\n" + "Customers who cannot log in should reset the password from the sign-in page."
    chunks = paragraph_chunks(text, chunk_size=1000)
    assert chunks == ["Login issues\nCustomers who cannot log in should reset the password from the sign-in page."]


def test_paragraph_one_chunk_per_paragraph():
    paras = [f"Paragraph {i}. " + "Some meaningful content here. " * 4 for i in range(3)]
    chunks = paragraph_chunks("\n\n".join(paras), chunk_size=1000)
    assert chunks == [p.strip() for p in paras]


def test_paragraph_splits_oversized_paragraph_on_sentences():
    big = " ".join(f"Sentence {i} is about billing and refunds." for i in range(50))
    chunks = paragraph_chunks(big, chunk_size=300)
    assert len(chunks) > 1 and all(len(c) <= 300 for c in chunks)
    assert all(c.endswith(".") for c in chunks)


def test_paragraph_trailing_short_fragment_is_kept():
    text = "A long enough paragraph with plenty of words to pass the minimum size threshold easily.\n\nEnd"
    chunks = paragraph_chunks(text, chunk_size=1000)
    assert "End" in chunks[-1]


# ---- dispatcher ---------------------------------------------------------- #
@pytest.mark.parametrize("strategy", ["fixed", "sentence", "paragraph"])
def test_empty_text_gives_no_chunks(strategy):
    assert chunk_text("", strategy) == []


def test_unknown_strategy():
    with pytest.raises(ValueError):
        chunk_text("text", "semantic")
