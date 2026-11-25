# Experiments

Reproducible checks that go beyond the unit tests. Run them from the `part1-rag/` folder with the virtual environment active.

| Experiment | Command | Gemini quota used | Results |
|------------|---------|-------------------|---------|
| Rate limits and quotas on a large document | `python experiments/make_large_doc.py`, then `python index_documents.py --file experiments/data/large_support_kb.docx --strategy fixed --chunk-size 450` | ~184 embeddings | [results/rate_limit_test.md](results/rate_limit_test.md) |
| Chunking strategies and sizes (300 / 500 / 1000) | `python experiments/evaluate_chunking.py` | ~200 embeddings | [results/chunking_eval.md](results/chunking_eval.md) |

Notes:
- The free tier allows about 1,000 embeddings per day. Use `--dry-run` to inspect chunking without using any quota.
- The rate-limit test writes rows for `large_support_kb.docx` to the database. Remove them afterwards with:
  `docker exec support_pgvector psql -U app_user -d support_db -c "DELETE FROM document_chunks WHERE filename='large_support_kb.docx';"`
- The chunking evaluation works in memory and writes nothing to the database.
