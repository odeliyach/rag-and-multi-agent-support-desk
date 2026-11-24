# Engineering Decisions & Problems Log

A short record of the non-obvious choices in this project, the trade-offs behind them, and the problems found along the way.

## Part 1: Document Indexing & Retrieval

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
| D9 | Own rule-based sentence splitter (regex + abbreviation list + shape rule for dotted forms) instead of a library | Libraries considered: **NLTK** (punkt) and **spaCy** need models downloaded at runtime or install time, which fails in a clean Docker image or a locked-down network and adds hundreds of MB. **pysbd** is pure Python with no downloads, but it has not been released since 2021 and has no Hebrew support. No library covers every case either. Our splitter is deterministic, dependency-free, tested on every edge case we found (curly quotes, abbreviations, Hebrew, CJK), and its failure mode is mild: sentences are packed into chunks, so a missed abbreviation only matters if a chunk boundary falls right after it. | Less accurate than a trained model on unusual text. |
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
| P5 | Sentence strategy: a heading (no final period) was packed onto the end of the previous chunk, separated from the section it introduces. | A heading now starts a new chunk, and a heading left at the end of a full chunk moves forward with the next sentence. Sentence chunks now follow the document's sections. For "login issue", the second result changed from the general intro to the login section. |
| P6 | The sentence splitter required a capital letter after a period, so Hebrew text (no letter case) was never split into sentences. | A boundary is now followed by any character that is not a lowercase letter, which covers capitals and all caseless scripts. Verified with a unit test and a real Hebrew DOCX. |
| P7 | Word replaces straight quotes with curly ones by default, and the sentence splitter only knew straight quotes, so `He said “Reset it.” Then...` was not split. | Curly quotes, guillemets and CJK quotes count as closing/opening quotes. |
| P8 | Dotted abbreviations ("U.S.", "p.m.") and month names ("Jan.") caused false sentence breaks. | Dotted forms are recognized by shape (short letter groups joined by dots), months and more titles were added to the list. Rule of thumb: when unsure, don't split, because two sentences glued together still land in the same chunk while a cut sentence loses meaning. |
| P9 | Invisible characters survived cleaning: soft hyphens (common in PDFs), zero-width spaces, RTL/LTR marks (common in Hebrew documents), byte-order marks. A file containing only such characters would have been embedded instead of reported as empty. | They are removed during cleaning; a soft hyphen at a line break joins the word. Zero-width joiners are kept because they affect spelling in some scripts. |
| P10 | 2-column tables (key/value, e.g. "Name \| John") were rendered with the first row as a header: "Email - John: j@x.com". | Rendering depends on table shape: 2 columns become "key: value", 3+ equal-width columns use the header row, anything irregular becomes "a \| b \| c". |
| P11 | No upper limits on chunking parameters. A 99% overlap produced 201 chunks from 3,000 characters (201 API calls), and `--chunk-size 100000` produced chunks far beyond the model's 2048-token input limit. | `--chunk-size` is limited to 50 to 4000 characters (safe even for scripts that use more tokens per character, such as Hebrew), `--overlap` to half of the chunk size, and the default overlap is 20% of the chosen chunk size. |
| P12 | Rate limits: retries waited 15 seconds in total, too short for the free tier's per-minute quota (a 416-chunk document failed). After that fix, a different problem appeared: the free tier also has a daily limit of 1,000 embeddings, and its error asks to wait about 13 hours, yet the tool kept retrying for 5 minutes. | Retries follow Google's `retryDelay` hint (up to 60 s per wait, 5 retries), with progress shown per batch of 100. Daily quotas, or any suggested wait over a minute, stop immediately with a clear message. Verified against the real API with a 65,000-character document. |

### Known limitations

- Scanned PDFs need OCR, which is not supported (detected and reported).
- Repeated page headers and footers in PDFs (e.g. "Page 3 of 10") are kept as text.
- DOCX text inside text boxes, headers, footers and footnotes is not extracted (body paragraphs and tables only).
- Unicode NFKC normalization flattens superscripts ("m²" becomes "m2"); accepted because it also fixes PDF ligatures.
- Multi-column PDFs can interleave columns in layout mode. Hebrew PDFs are untested (right-to-left text may extract reversed).
- The "unchanged, skip" check compares the file hash and chunk parameters, not the chunking code. After changing the chunker, re-index with `--force`.

## Part 2: Multi-Agent Flow in Langflow

_To be added._
