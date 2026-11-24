# Document Retrieval and Multi-Agent Support Desk

| Part | Folder | Description |
|------|--------|-------------|
| 1 | [`part1-rag/`](part1-rag/README.md) | Document indexing & semantic search: PDF/DOCX → chunks → Gemini embeddings → PostgreSQL + pgvector |
| 2 | [`part2-langflow/`](part2-langflow/README.md) | Multi-agent customer-support flow in Langflow (Orchestrator, Analysis, Response) with SQL and Gmail tools |

## Shared infrastructure

Both parts use a single PostgreSQL 16 + pgvector instance:

```bash
docker compose up -d
```

- The `vector` extension and the Part 2 `support_requests` table (with its 5 sample rows) are created on first start from [`db/init/`](db/init).
- The Part 1 `document_chunks` table is created by the Part 1 code itself.
- Every setting has a local-development default, so no `.env` is needed for Docker. To override, copy [`.env.example`](.env.example) to `.env`.

Engineering decisions, trade-offs and problems found along the way: [`docs/DECISIONS.md`](docs/DECISIONS.md).
