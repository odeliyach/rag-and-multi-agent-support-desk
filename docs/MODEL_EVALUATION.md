# Part 2: Model Evaluation (free tiers only)

Constraint: no paid API keys. Every model was tested on the same task: the Analysis Agent answering "Which open high-priority requests do we have?" (2 matching rows) and "What about Dana Katz's request?" (no match; the demo now uses "Rachel Green", which is not a prompt example, D41), using the support database. Tests ran on 2026-11-24 and 2026-11-25 on Langflow 1.13.4.

## Final choice

**Google `gemini-3.5-flash-lite`** for all agents (since 2026-11-26). Groq `openai/gpt-oss-120b` through a small native component (`components/support_desk/groq_model.py`) was the first choice. The component stays in the repository as a tested alternative, but is not part of the exported flow. It is faster, but on the free tier its daily limit ran out during testing and it sometimes rejected the model's tool calls (DECISIONS P26, P30, P31). All agents share one model component, so switching is a single connection.

## Results with the final SQL tool (Support SQL Query)

| Model | Provider | Data question | Not found | Notes |
|---|---|---|---|---|
| `openai/gpt-oss-120b` | Groq (native client) | 1 query, **3.9 s**, exact values | 1 query, **2.7 s**, `not_found` + asks for email/id | First choice; replaced after free-tier limits |
| `gemini-3.6-flash` | Google AI Studio | 1 query, 7.8 s, exact values | 2 queries (exact name, then broadened), 130 s | Correct but slow under free-tier load; once hung for over 5 minutes |
| `gemini-3.5-flash-lite` | Google AI Studio | 1 query, about 9 s in the full 3-agent flow, exact values | 1 query, `not_found` + asks for email/id, 8.7 s | **Chosen** (2026-11-26): routing evaluation and demo results in the [Part 2 README](../part2-langflow/README.md#evaluation) |

## Everything that was tried

| Model | Result | Reason |
|---|---|---|
| `gemini-3.8-flash` | 503 "high demand" (night and next afternoon) | Free tier overloaded |
| `gemini-4-hydrogen` | One correct tool call, then 503 | Free tier overloaded |
| `gemini-3.7-flash` | 504 after 58-60 s | Free tier overloaded |
| `gemini-4-neon`, `-argon`, `-carbon` | 429, free-tier limit 0 | Not available on the free tier |
| `gemini-2.5-*` | 404 "no longer available to new users" | Retired for new keys |
| `gemini-3.5-flash-lite` | 1.2 s direct; in the agent it invented values | Caused by the built-in SQL tool (see below). Re-tested with the final tool: exact values, now the chosen model |
| `llama-3.3-70b-versatile` | "model does not exist" | Shut down on Groq (08/2026) |
| `qwen/qwen3.8-27b` | 429: 1,000 output tokens/min limit, request needed 1,649 | Preview model, too small a free quota for agents |
| `llama3.2` (3B) via Ollama | Correct SQL directly (~40 s per agent); inside the agent returned the tool call as text and used `"High"` (invalid SQL quotes) | Too weak; 8B models too slow on a CPU-only laptop |

## The bug that looked like a model problem

With Langflow's built-in **SQL Database** component in Tool Mode, every capable model (gpt-oss-120b, gemini-3.6-flash) repeated the same correct query 3 to 6 times, and the smaller `gemini-3.5-flash-lite` answered after one call but **invented** values (`john.smith@example.com`, `Billing`; the database has `john@example.com`, `Login Issue`). The UI showed the correct rows, so the tool ran fine.

Diagnosis: the component returns a table object, which did not reach the model as usable text. Strong models retried because they saw no answer; the weak model filled the gap. Fix: a small custom tool (`components/support_desk/sql_query.py`) that returns a plain-text table and an explicit `No rows found.`. After the fix, the same models answered with one call and exact values, and gpt-oss-120b, previously ruled out because of the "loop", became the fastest option.

Lesson: when several unrelated models fail the same way, suspect the shared component, and re-test options that were ruled out before the fix.
