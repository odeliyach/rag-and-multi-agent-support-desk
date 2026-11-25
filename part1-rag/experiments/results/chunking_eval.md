# Chunking evaluation

Run: 2026-11-25 13:33, model gemini-embedding-001, 14 labeled questions over support_kb.pdf, billing_policy.docx.

| Configuration    | Chunks | Avg length | hit@1 | hit@3 | MRR  |
|------------------|--------|------------|-------|-------|------|
| fixed 300        |     19 |        290 |   79% |  100% | 0.89 |
| fixed 500        |     12 |        459 |   86% |  100% | 0.92 |
| fixed 1000       |      6 |        890 |   93% |  100% | 0.96 |
| sentence 300     |     24 |        187 |  100% |  100% | 1.00 |
| sentence 500     |     13 |        347 |  100% |  100% | 1.00 |
| sentence 1000    |     11 |        410 |  100% |  100% | 1.00 |
| paragraph 500    |     17 |        265 |  100% |  100% | 1.00 |
| paragraph 1000   |     17 |        265 |  100% |  100% | 1.00 |
