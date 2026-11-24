"""Pipeline and CLI behaviour with offline fakes (no API key, no database)."""

import pytest

import index_documents
import search as search_cli
from docindex import config
from docindex.errors import ConfigError, NoResultsError
from docindex.pipeline import index_file, search


def quiet(_msg):
    pass


# ---- indexing ------------------------------------------------------------ #
def test_index_then_search_finds_relevant_chunk(sample_pdf, fake_embedder, fake_store):
    report = index_file(sample_pdf, "paragraph", 1000, 200, embedder=fake_embedder, store=fake_store, log=quiet)
    assert report.chunk_count == fake_store.count_chunks() > 0
    results = search("cannot log in password", embedder=fake_embedder, store=fake_store, top_k=1)
    assert "log in" in results[0].chunk_text


def test_reindex_unchanged_file_is_skipped_without_api_calls(sample_pdf, fake_embedder, fake_store):
    index_file(sample_pdf, "paragraph", 1000, 200, embedder=fake_embedder, store=fake_store, log=quiet)
    calls, rows = fake_embedder.calls, len(fake_store.rows)
    report = index_file(sample_pdf, "paragraph", 1000, 200, embedder=fake_embedder, store=fake_store, log=quiet)
    assert report.skipped and fake_embedder.calls == calls and len(fake_store.rows) == rows


def test_reindex_with_new_params_or_force_replaces_rows(sample_pdf, fake_embedder, fake_store):
    index_file(sample_pdf, "fixed", 1000, 200, embedder=fake_embedder, store=fake_store, log=quiet)
    first = len(fake_store.rows)
    report = index_file(sample_pdf, "fixed", 60, 10, embedder=fake_embedder, store=fake_store, log=quiet)
    assert not report.skipped and report.replaced == first
    assert len(fake_store.rows) == report.chunk_count  # old rows gone, no duplicates
    forced = index_file(sample_pdf, "fixed", 60, 10, embedder=fake_embedder, store=fake_store, force=True, log=quiet)
    assert not forced.skipped and len(fake_store.rows) == forced.chunk_count


def test_edited_file_replaces_old_version(tmp_path, fake_embedder, fake_store):
    from .conftest import build_pdf

    path = build_pdf(tmp_path / "doc.pdf", ["Old content about passwords and login attempts."])
    index_file(path, "paragraph", 1000, 0, embedder=fake_embedder, store=fake_store, log=quiet)
    build_pdf(path, ["New content about refunds and invoices for annual plans."])
    index_file(path, "paragraph", 1000, 0, embedder=fake_embedder, store=fake_store, log=quiet)
    texts = " ".join(r["chunk_text"] for r in fake_store.rows)
    assert "refunds" in texts and "passwords" not in texts


def test_strategies_are_stored_side_by_side(sample_pdf, fake_embedder, fake_store):
    for strategy in ("fixed", "sentence", "paragraph"):
        index_file(sample_pdf, strategy, 1000, 200, embedder=fake_embedder, store=fake_store, log=quiet)
    assert {r["split_strategy"] for r in fake_store.rows} == {"fixed", "sentence", "paragraph"}


# ---- search -------------------------------------------------------------- #
def test_search_empty_table_raises_without_api_call(fake_embedder, fake_store):
    with pytest.raises(NoResultsError, match="No indexed chunks"):
        search("login", embedder=fake_embedder, store=fake_store)
    assert fake_embedder.calls == 0


def test_search_min_score_filters_everything(sample_pdf, fake_embedder, fake_store):
    index_file(sample_pdf, "paragraph", 1000, 200, embedder=fake_embedder, store=fake_store, log=quiet)
    with pytest.raises(NoResultsError, match="similarity >= 0.99"):
        search("completely unrelated astronomy", embedder=fake_embedder, store=fake_store, min_score=0.99)


def test_search_filters_by_strategy(sample_pdf, fake_embedder, fake_store):
    index_file(sample_pdf, "fixed", 1000, 200, embedder=fake_embedder, store=fake_store, log=quiet)
    with pytest.raises(NoResultsError, match="strategy 'sentence'"):
        search("login", embedder=fake_embedder, store=fake_store, strategy="sentence")


@pytest.mark.parametrize("query,top_k", [("   ", 5), ("login", 0)])
def test_search_rejects_bad_input(query, top_k, fake_embedder, fake_store):
    with pytest.raises(ConfigError):
        search(query, embedder=fake_embedder, store=fake_store, top_k=top_k)


# ---- CLI exit codes and messages ----------------------------------------- #
@pytest.fixture
def no_env(monkeypatch, tmp_path):
    """Hide any real .env / environment variables from the CLI."""
    monkeypatch.setattr(config, "ENV_FILE", tmp_path / "missing.env")
    monkeypatch.delenv("GEMINI_API_KEY", raising=False)
    monkeypatch.delenv("POSTGRES_URL", raising=False)


def test_cli_missing_file(capsys, tmp_path):
    code = index_documents.main(["--file", str(tmp_path / "x.pdf"), "--strategy", "paragraph", "--dry-run"])
    assert code == 3 and "File not found" in capsys.readouterr().err


def test_cli_unsupported_file(capsys, tmp_path):
    path = tmp_path / "notes.txt"
    path.write_text("hi")
    code = index_documents.main(["--file", str(path), "--strategy", "fixed", "--dry-run"])
    assert code == 4 and "Unsupported file type" in capsys.readouterr().err


def test_cli_no_text(capsys, tmp_path):
    from .conftest import build_pdf

    path = build_pdf(tmp_path / "blank.pdf", [])
    code = index_documents.main(["--file", str(path), "--strategy", "fixed", "--dry-run"])
    assert code == 5 and "No extractable text" in capsys.readouterr().err


def test_cli_dry_run_prints_chunks(capsys, sample_pdf):
    code = index_documents.main(["--file", str(sample_pdf), "--strategy", "sentence", "--dry-run"])
    out = capsys.readouterr().out
    assert code == 0 and "Dry run: kb.pdf" in out and "[  0]" in out


def test_cli_missing_env_vars(capsys, sample_pdf, no_env):
    code = index_documents.main(["--file", str(sample_pdf), "--strategy", "paragraph"])
    err = capsys.readouterr().err
    assert code == 2 and "GEMINI_API_KEY is not set" in err


def test_cli_database_unreachable_never_prints_password(capsys, sample_pdf, no_env, monkeypatch):
    monkeypatch.setenv("GEMINI_API_KEY", "test-key-not-real")
    # Port 1 is closed: connection fails fast.
    monkeypatch.setenv("POSTGRES_URL", "postgresql://user:s3cret-pw@127.0.0.1:1/db")
    code = search_cli.main(["--query", "login issue"])
    err = capsys.readouterr().err
    assert code == 7 and "Could not connect to PostgreSQL" in err
    assert "s3cret-pw" not in err and "test-key-not-real" not in err
