# Document Retrieval and Multi-Agent Support Desk

| Part | Folder | Description |
|------|--------|-------------|
| 1 | [`part1-rag/`](part1-rag/README.md) | Document indexing & semantic search: PDF/DOCX -> chunks -> Gemini embeddings -> PostgreSQL + pgvector |
| 2 | [`part2-langflow/`](part2-langflow/README.md) | Multi-agent support desk flow in Langflow: an Orchestrator routes each message to an Analysis Agent (SQL tool) and a Response Agent (Gmail tool) only when needed |

## Shared infrastructure

Both parts use a single PostgreSQL 16 + pgvector instance:

```bash
docker compose up -d
```

- The `vector` extension, the Part 2 `support_requests` table (with its 5 sample rows) and the read-only role used by Part 2 are created on first start from [`db/init/`](db/init).
- The Part 1 `document_chunks` table is created by the Part 1 code itself.
- Every setting has a local-development default, so no `.env` is needed for Docker. To override, copy [`.env.example`](.env.example) to `.env`.

## Repository layout

```text
.
├── docker-compose.yml     PostgreSQL 16 + pgvector, shared by both parts
├── db/init/               extension, support_requests table and sample rows, read-only role for Part 2
├── part1-rag/             Part 1: indexing and semantic search CLIs, tests, sample documents, experiments
├── part2-langflow/        Part 2: flow export, custom components, prompts, scripts, tests, results
├── docs/                  decisions and problems log, model evaluation
└── .github/workflows/     CI (Part 1 tests)
```

## Where to start

- Part 1: [setup, usage and results](part1-rag/README.md), [chunking evaluation](part1-rag/experiments/results/chunking_eval.md).
- Part 2: [architecture, routing and a worked example of one turn](part2-langflow/README.md), [routing evaluation and response times](part2-langflow/README.md#evaluation), [model evaluation](docs/MODEL_EVALUATION.md).
- Engineering decisions, trade-offs and problems found along the way: [`docs/DECISIONS.md`](docs/DECISIONS.md).
