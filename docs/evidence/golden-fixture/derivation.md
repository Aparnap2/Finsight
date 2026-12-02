# Golden Fixture — Independent Derivation

**Artifact:** `tests/fixtures/reconciliation/golden_scenarios.json`
**Derivation:** `scripts/verify_golden_fixture.py` (stdlib only, does **not** import `finance.reconciliation`)
**Machine output:** `docs/evidence/golden-fixture/derivation.json`
**Date:** 2026-12-02

## 1. Why this exists

The E2E oracle (`golden_scenarios.json`) previously held values that were
*observed from the reconciliation engine*. That is circular evidence: if the
engine is wrong, the "expected" value is wrong in the same way. This document
re-derives every expected value from the raw CSV rows embedded in the fixture,
using plain `Decimal` arithmetic and the documented reconciliation contract.

It answers one question: **are the fixture's expected values arithmetically
implied by its own inputs?**

It does **not** answer: *are the documented business rules themselves correct?*
That still requires a human. See §6.

## 2. Derivation rules (transcribed from the contract)

| Rule | Source |
|---|---|
| `fee` and `refund` default to `0` when the column is absent | `finance/reconciliation/normalizer.py` docstring |
| `net = gross − fee − refund` | `normalizer.py` |
| Invoices and charges link one-to-one on exact `(currency, gross)`, nearest date, then id | `statement_workflow.py` (`_link_invoices`) |
| A link is an exception when `invoice.net ≠ charge.net` (zero tolerance) | `reconciler.py` + `matcher.exact_match` |
| Gross-equal, refund-equal, fee-different break ⇒ `I-FEE-DRIFT` | `classifier.py` |
| One deposit allocates the largest subset of charge nets that does not exceed the deposit | `allocation.py` (`_search_subsets`) |
| `unallocated_deposit = deposit − allocated`; `open_balance = Σcharge.net − allocated` | `allocation.py` (`_build`) |
| `unallocated > 0` and `fee_total > 0` and `unallocated ≠ fee_total` ⇒ `I-FEE-DRIFT` | `allocation.py` (`_classify_residual`) |
| `I-FEE-DRIFT` severity is `MEDIUM` | `persistence.py` (`_severity_for`) |
| 1 exception row per `EXCEPTION` link + 1 per non-closing deposit | `persistence.py` |

## 3. Scenario `fee_discrepancy`

### Source records

Invoices (no `fee` column ⇒ fee 0):

| invoice | gross | fee | refund | net |
|---|---:|---:|---:|---:|
| inv_a | 1000.00 | 0.00 | 0.00 | **1000.00** |
| inv_b | 500.00 | 0.00 | 0.00 | **500.00** |

Charges:

| charge | gross | fee | refund | net |
|---|---:|---:|---:|---:|
| ch_a | 1000.00 | 29.00 | 0.00 | **971.00** |
| ch_b | 500.00 | 10.00 | 0.00 | **490.00** |

Bank: `dep_1 = 1471.00`.

### Invoice → charge linkage (on gross)

| invoice | charge | invoice net | charge net | outcome |
|---|---|---:|---:|---|
| inv_a | ch_a | 1000.00 | 971.00 | EXCEPTION (`I-FEE-DRIFT`, Δfee 29.00) |
| inv_b | ch_b | 500.00 | 490.00 | EXCEPTION (`I-FEE-DRIFT`, Δfee 10.00) |

→ `match_count = 2`, link exceptions = **2**.

### Deposit allocation

Charge nets: `{971.00, 490.00}`. Subsets: `971.00`, `490.00`, `1461.00`.
Largest subset ≤ `1471.00` is `1461.00` (both charges).

| quantity | arithmetic | value |
|---|---|---:|
| allocated_total | 971.00 + 490.00 | **1461.00** |
| unallocated_deposit | 1471.00 − 1461.00 | **10.00** |
| eligible_net_total | 971.00 + 490.00 | 1461.00 |
| open_balance | 1461.00 − 1461.00 | **0.00** |
| fee_total | 29.00 + 10.00 | **39.00** |

Residual `10.00 > 0`, `fee_total 39.00 > 0`, `10.00 ≠ 39.00` ⇒ `I-FEE-DRIFT`
(deposit exception = **1**).

Business narrative: gross `1500.00`; the charges report `39.00` of fees, so the
engine's net is `1461.00`. The bank deposited `1471.00`, implying only
`1500.00 − 1471.00 = 29.00` was actually deducted — `10.00` of reported fees
was never taken. That is the fee drift.

### Totals

`exception_count = 2 link + 1 deposit = 3`, severity `MEDIUM`.

## 4. Scenario `balanced_payout`

| leg | gross | fee | refund | net |
|---|---:|---:|---:|---:|
| inv_x | 500.00 | 10.00 | 0.00 | 490.00 |
| ch_x | 500.00 | 10.00 | 0.00 | 490.00 |
| dep_x | — | — | — | 490.00 |

Linkage on gross `500.00` → `inv_x ↔ ch_x`; nets both `490.00` ⇒ MATCHED, no
exception. Deposit subset `{490.00}` is exact ⇒ allocated `490.00`,
unallocated `0.00`, open balance `0.00`, no exception.

→ `match_count = 1`, `exception_count = 0`, `allocation_count = 1`,
`allocated_total = 490.00`, `open_balance = 0.00`.

## 5. Defect found and corrected

Independent derivation disagreed with the fixture in **exactly one** field:

| field | fixture (before) | derived | disposition |
|---|---:|---:|---|
| `reconciliation.unallocated_deposit` | `0.00` | `10.00` | **corrected** |

This violated the allocation conservation invariant
`allocated_total + unallocated_deposit == deposit.amount`
(`1461.00 + 0.00 ≠ 1471.00`). The field was not asserted by the E2E test, so it
had drifted silently. Fixes applied:

1. `golden_scenarios.json`: `unallocated_deposit` → `"10.00"`.
2. `golden_scenarios.json`: scenario description corrected — the deposit is not
   "net of fee"; it is `10.00` above net.
3. `tests/integration/test_connected_workflow.py`: the E2E test now reads and
   asserts `SUM(unallocated_deposit)` from `payout_allocations`, so the field is
   load-bearing and cannot drift again.

All other expected values — 2 matches, 3 exceptions, `allocated_total 1461.00`,
`fee_total 39.00`, `open_balance 0.00`, `I-FEE-DRIFT`, `MEDIUM` — reproduce
exactly.

## 6. Verification status (claim categories)

| Claim | Category | Evidence |
|---|---|---|
| Fixture values are arithmetically implied by the raw inputs | **Verified** | `scripts/verify_golden_fixture.py` → PASS; `derivation.json` |
| `unallocated_deposit` was wrong and is now `10.00` | **Verified** | derivation + conservation invariant |
| Persisted DB value matches the corrected fixture | **Verified** | `tests/integration/test_connected_workflow.py` passes against Postgres 55435 with the new assertion |
| 3 exceptions = 2 link + 1 deposit | **Derived** | `persistence.py` exception-writing loops |
| The scenario's business intent (bank deposits 1471.00) is the intended design | **Unverified** | requires human sign-off |
| The documented matching rules are the intended business semantics | **Unverified** | derivation inherits the contract; it cannot validate the contract |
| Live staging E2E with real provider + trace | **Unverified / blocked** | see §7 |

## 7. Staging E2E — blocked (verified evidence)

`staging-e2e.yml` requires `environment: staging` and five secrets
(`STAGING_API_BASE_URL`, `STAGING_DATABASE_URL`, `STAGING_LLM_API_KEY`,
`STAGING_OTLP_ENDPOINT`, `STAGING_TENANT_ID`). As of 2026-12-02:

```
$ gh secret list --repo Aparnap2/Finsight
(no output, exit 0)

$ gh api repos/Aparnap2/Finsight/environments
{"total_count":0,"environments":[]}
```

There are **zero repository secrets** and the `staging` environment **does not
exist**. The workflow cannot be dispatched successfully. Provisioning a staging
environment, credentials, and a paid provider is a human decision (external
service, cost), so it is not executed here.

## 8. CI drift gate

`scripts/verify_golden_fixture.py` runs in the fast CI job
(`.github/workflows/ci.yml`, step **"Golden fixture integrity (independent
derivation)"**). It exits non-zero on any divergence, so a broken conservation
invariant or a stale expected value fails CI instead of passing silently.

Mutation check (performed locally): reverting
`fee_discrepancy.unallocated_deposit` to `0.00` makes the gate exit `1`;
restoring it exits `0`.

## 9. Reproduce

```bash
# Independent derivation (no engine import)
python scripts/verify_golden_fixture.py          # human-readable
python scripts/verify_golden_fixture.py --json   # machine-readable

# Engine-backed E2E against a real Postgres
export POSTGRES_URI="postgresql+psycopg://finsight:finsight@localhost:55435/finsight"
export MIGRATION_POSTGRES_URI="$POSTGRES_URI"
export FINSIGHT_TEST_DSN="$POSTGRES_URI"
python -m pytest tests/integration/test_connected_workflow.py -q
```

## 10. Remaining gap

The fixture is now internally consistent and reproducible, and the persisted
state agrees with it. It is **not yet an authoritative financial oracle**: a
human must confirm that the scenario design (amounts, the `1471.00` deposit, and
the gross-based linkage rule) reflects the intended business semantics. Until
then, treat this as *verified arithmetic over an unverified specification*.
