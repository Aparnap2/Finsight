# Live local run — LLM boundary evidence

A recorded end-to-end run of the real reconciliation workflow against a real
FastAPI process, a real PostgreSQL 17 database, and the real OpenRouter free
model. The purpose is to show, with behavioral evidence, that the LLM explains
deterministic evidence and does not alter financial state.

## Provenance

| Field | Value |
|---|---|
| Commit | `43e1b4c01d669c97befff2d3b274d6d87d367885` |
| Run id | `e297c937-4241-43f0-a1ca-bc1372b73e55` |
| Session id | `54abfe2a-8712-470f-a4bf-43269f51a540` |
| Tenant | Acme `7d6f8b65-5e40-55b5-967f-69b85912dd87` |
| Database | `finsight_demo` on PostgreSQL 17 (port 55435) |
| Provider | `openrouter` / `openrouter/free` (pricing 0) |
| Environment | `local` |
| Verdict | `INCOMPLETE` (correct — see below) |

## What was real

- The FastAPI app (`uvicorn apps.api.main:app`), not a test client.
- The deterministic reconciliation engine, Decimal arithmetic, persistence,
  diagnostics and eligibility gate.
- The real provider adapter and a real network call to `openrouter/free`.
- Human decisions and the append-only audit trail.

Nothing in the financial path was mocked. No headless browser was used.

## Financial result vs. the corrected golden fixture

| Value | Live actual | Expected |
|---|---|---|
| Matches | 2 | 2 |
| Exceptions | 3 | 3 |
| Allocations | 1 | 1 |
| Allocated total | 1461.0000 | 1461.00 |
| Fee total | 39.0000 | 39.00 |
| Unallocated deposit | 10.0000 | 10.00 |
| Open balance | 0.0000 | 0.00 |

Conservation: `1461.00 + 10.00 = 1471.00` (bank deposit).

## LLM boundary evidence

Three exceptions were investigated. For each one, the financial surface
(matches, allocations, exception statuses) was snapshotted before and after the
call through the product's own read API:

| Exception | Cited refs | Refs ⊆ supplied | Surface unchanged |
|---|---|---|---|
| `inv_a` / `ch_a` | `ch_a`, `inv_a` | yes | yes |
| `inv_b` / `ch_b` | `ch_b`, `inv_b` | yes | yes |
| `dep_1` | `dep_1` | yes | yes |

Persisted rows record `provider=openrouter`, `model=openrouter/free`,
`status=COMPLETED`. The `investigations` table has no numeric columns, so an
explanation cannot be stored as, or mistaken for, a financial amount. See
`investigations.json`.

## Why the verdict is INCOMPLETE

The verifier returned `INCOMPLETE` because three pieces of evidence genuinely
do not exist yet:

1. No provider `request_id` is captured (the `investigations` table has no
   column for it).
2. No trace export — the OTel exporter is not configured.
3. Export bytes are not implemented; the export stage is `SKIPPED`.

This is the correct behavior: a verifier that reports `INCOMPLETE` when
evidence is missing is more credible than one that turns a successful financial
calculation into a green result. All nine financial stages passed and every
recorded invariant is true.

## Reproduce

```bash
export POSTGRES_URI="postgresql+psycopg://finsight:finsight@localhost:55435/finsight_demo"
export OPERATOR_CONSOLE_DEMO_TENANT_ID="7d6f8b65-5e40-55b5-967f-69b85912dd87"
uvicorn apps.api.main:app --host 127.0.0.1 --port 8000
```

The workflow is then driven through `/api/v1/reconciliation/*` with the three
CSV inputs in `tests/fixtures/reconciliation/golden_scenarios.json`
(`fee_discrepancy`). Model output is nondeterministic; the deterministic
financial values and the boundary assertions are not.

## What this does not prove

- It is a single local run, not a staging or CI run.
- It does not prove trace export, provider request IDs, or export bytes.
- Evidence-reference membership is validated against supplied context. The
  system does **not** independently verify that each natural-language claim is
  entailed by its cited evidence. See the residual limitation in
  `docs/09-platform/llmops.md`.
