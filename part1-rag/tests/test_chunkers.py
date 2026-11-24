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


@pytest.mark.parametrize("size,overlap", [(100, 100), (100, 150), (100, 51), (100, -1), (10, 0), (5000, 0)])
def test_fixed_rejects_invalid_params(size, overlap):
    with pytest.raises(ValueError):
        fixed_size_chunks(WORDS, size, overlap)


def test_default_overlap_is_twenty_percent():
    from docindex.chunkers import default_overlap

    assert default_overlap(1000) == 200 and default_overlap(300) == 60


def test_overlap_is_shared_by_both_neighbours():
    """Each middle chunk overlaps the previous one at its start and the next one at its end."""
    chunks = fixed_size_chunks(WORDS, chunk_size=300, overlap=60)
    middle = chunks[1].split()
    assert middle[0] in chunks[0].split() and middle[-1] in chunks[2].split()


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


def test_split_sentences_hebrew_and_other_caseless_scripts():
    hebrew = "שלום עולם. זה משפט שני! וזה שלישי?"
    assert len(split_sentences(hebrew)) == 3


@pytest.mark.parametrize("text,expected", [
    ("He said “Reset it.” Then he left.", 2),          # curly quotes (Word default)
    ("Done. “Next” is here.", 2),                      # curly opening quote
    ("The U.S. Government agreed. Then it ended.", 2),          # dotted abbreviation
    ("Call before 5 p.m. Monday to Friday.", 1),                # a.m. / p.m.
    ("Due on Jan. 5 every year. Late fees apply.", 2),          # month abbreviation
    ("Write to help@acme.example. We answer fast.", 2),         # email at sentence end
    ("Wait... Then go.", 2),                                    # ellipsis
    ("你好。今天很好。", 2),    # CJK full stop, no spaces
])
def test_split_sentences_edge_cases(text, expected):
    assert len(split_sentences(text)) == expected


def test_split_sentences_lowercase_after_dot_is_not_a_boundary():
    assert split_sentences("Open the app. then click save.") == ["Open the app. then click save."]


def test_sentence_chunks_heading_starts_next_chunk():
    text = ("First topic sentence one. First topic sentence two.\n\n"
            "Second topic\n\nSecond topic body sentence.")
    chunks = sentence_chunks(text, chunk_size=1000)
    assert chunks == [
        "First topic sentence one. First topic sentence two.",
        "Second topic Second topic body sentence.",
    ]


def test_sentence_chunks_consecutive_headings_stay_together():
    text = "Document title\n\nIntro heading\n\nThe intro body sentence."
    assert sentence_chunks(text, chunk_size=1000) == ["Document title Intro heading The intro body sentence."]


def test_sentence_chunks_heading_carried_over_when_chunk_is_full():
    body = "This sentence has exactly enough words to matter."  # 50 chars
    text = f"{body} {body}\n\nNext heading\n\n{body}"
    chunks = sentence_chunks(text, chunk_size=120)
    assert chunks == [f"{body} {body}", f"Next heading {body}"]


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


# ---- invariants on random documents (fuzz) ------------------------------- #
def test_random_documents_keep_invariants():
    """For thousands of random texts: no chunk over the limit, no empty chunk, no lost words."""
    import random

    from docindex.extractors import clean_text

    rng = random.Random(7)
    pieces = ["word", "Login", "e.g.", "Dr.", "U.S.", "3.5", "x" * 120, "שלום",
              "“quote.”", "end.", "Why?", "Heading", "你好。"]
    for _ in range(1500):
        paras = [" ".join(rng.choice(pieces) for _ in range(rng.randint(1, 60)))
                 for _ in range(rng.randint(0, 8))]
        text = clean_text("\n\n".join(paras))
        size = rng.choice([60, 100, 250, 1000])
        for strategy in ("fixed", "sentence", "paragraph"):
            overlap = rng.choice([0, size // 5]) if strategy == "fixed" else 0
            chunks = chunk_text(text, strategy, size, overlap)
            assert all(0 < len(c.strip()) and len(c) <= size for c in chunks)
            words_in = {w for w in text.split() if len(w) <= size}
            assert words_in <= set(" ".join(chunks).split())


# ---- dispatcher ---------------------------------------------------------- #
@pytest.mark.parametrize("strategy", ["fixed", "sentence", "paragraph"])
def test_empty_text_gives_no_chunks(strategy):
    assert chunk_text("", strategy) == []


def test_unknown_strategy():
    with pytest.raises(ValueError):
        chunk_text("text", "semantic")
