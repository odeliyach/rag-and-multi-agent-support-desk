# Engineering Decisions & Problems Log

A short record of the non-obvious choices in this project, the trade-offs behind them, and the problems found along the way.

## Part 1 – Document Indexing & Retrieval

### Decisions

| # | Decision | Why | Trade-off |
|---|----------|-----|-----------|
| D1 | `vector(1536)` with `output_dimensionality=1536` | A dimensionless `vector` column cannot be indexed, and pgvector's HNSW index supports at most 2000 dims on `vector`. 1536 is one of Google's recommended Matryoshka sizes for `gemini-embedding-001`. | Slightly lower quality than the full 3072 dims. Vectors are L2-normalized, as Google recommends for sizes below 3072. |
| D2 | HNSW index with `vector_cosine_ops` | Fast approximate nearest-neighbour search with the `<=>` cosine operator. Works on an empty table, unlike IVFFlat, which needs data to train on. | Approximate results at very large scale. Irrelevant at this size. |
| D3 | Separate task types: `RETRIEVAL_DOCUMENT` for indexing, `RETRIEVAL_QUERY` for search | Asymmetric retrieval (short query vs. long passage) is what the model is tuned for, so retrieval quality improves. | None. |
| D4 | The app owns the Part 1 schema (`ensure_schema()`, `IF NOT EXISTS`) instead of a Docker init script | One source of truth. Works against any PostgreSQL + pgvector server, not only our container. Docker init scripts run only on the first start of an empty volume. | The DB user needs permission to create the table (and the extension, if it is missing). |
| D5 | Idempotent re-indexing keyed on `(filename, split_strategy)` | Re-running the indexer replaces the previous chunks atomically (DELETE + INSERT in one transaction), so an edited file never leaves stale chunks behind. If the file hash (`doc_sha256`) and chunking parameters (`chunk_config`) are unchanged, it skips without calling the API. `--force` overrides. | Two different files with the same name in different folders overwrite each other. Only the basename is stored, by design (no local paths in the DB). |
| D6 | All three strategies can coexist for the same file | Lets you compare strategies with `search.py --strategy ...`. | More rows. |
| D7 | Connect to the DB *before* calling the embedding API | A database problem fails fast, without spending API quota. | None. |
| D8 | File type checked by extension **and** magic bytes | A renamed `.txt` → `.pdf` gets a clear "not a valid PDF" message instead of a parser stack trace. | None. |
| D9 | Rule-based sentence splitter (regex + abbreviation list) instead of NLTK/spaCy | No model downloads, no heavy dependency, and it is deterministic. It handles abbreviations ("e.g.", "Dr."), initials and decimals. | Less accurate on unusual text than an NLP model. |
| D10 | Paragraph strategy merges short fragments (< 80 chars, typically headings) into the next paragraph, and sentence-splits paragraphs larger than `--chunk-size` | A heading on its own is a useless chunk. Keeping it with its content improves retrieval, and every chunk stays within the model's input limit. | Merging is heuristic. |
| D11 | Distinct exit codes per error type (0 ok, 1 no results, 2 config/usage, 3 missing file, 4 unsupported/unreadable, 5 no text, 6 embedding, 7 database, 10 unexpected) | Scripts and CI can react to specific failures. No tracebacks unless `--verbose`. | None. |
| D12 | Secrets never printed | `Settings.__repr__` hides values, DB error messages are scrubbed of the URL and password, and API error messages are scrubbed of the key. Covered by tests. | None. |
| D13 | `--dry-run` mode | Shows the extraction and chunking result with no API key and no DB, which is handy for tuning strategies. | None. |

### Problems found & how they were solved

| # | Problem | Fix |
|---|---------|-----|
| P1 | pypdf's default extraction ends every visual line with a single `\n` and drops the blank lines between paragraphs, so the paragraph strategy saw a whole page as one paragraph. | Use pypdf's `extraction_mode="layout"`, which preserves vertical gaps as blank lines, and fall back to the default mode if it fails or returns nothing. Known limitation: multi-column PDFs can interleave columns. |
| P2 | DOCX tables: de-duplicating repeated cell text (to handle merged cells) also removed legitimately repeated values (`Custom | Custom`). | De-duplicate by the underlying cell XML element (merged cells share it) rather than by text. |
| P3 | DOCX table rows were split into separate chunks, losing the header row (e.g. "Business \| 49 USD" without "Monthly price"). | Render each row as a self-describing sentence: `Business - Monthly price: 49 USD; Users: Up to 25.` Each row still makes sense after chunking. |
| P4 | The Windows console defaults to cp1252, so printing some Unicode characters from documents can crash. | The CLIs reconfigure stdout/stderr to UTF-8 with `errors="replace"`. |

## Part 2 – Multi-Agent Flow in Langflow

_To be added._
