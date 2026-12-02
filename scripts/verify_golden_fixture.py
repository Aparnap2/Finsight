#!/usr/bin/env python
"""Independent re-derivation of the golden reconciliation fixture values.

Purpose
-------
``tests/fixtures/reconciliation/golden_scenarios.json`` is the expected-value
oracle used by the Level 1 connected E2E test. Those values were originally
observed from the reconciliation engine, which makes them circular evidence
until someone re-derives them from the raw source records.

This script re-derives the expected values from the raw CSV rows embedded in
the fixture, using only the standard library and plain ``Decimal`` arithmetic.
It deliberately does **not** import ``finance.reconciliation`` (the system
under verification). The derivation rules are transcribed from the documented
contract:

* ``fee`` and ``refund`` default to ``0`` when a column is absent.
* ``net = gross - fee - refund``.
* Invoices and charges link one-to-one on exact ``(currency, gross)``,
  choosing the nearest charge by date, then by id.
* A link is an exception when ``invoice.net != charge.net`` (zero tolerance).
  A gross-equal, refund-equal, fee-different break is ``I-FEE-DRIFT``.
* One deposit allocates the subset of charge nets with the largest subtotal
  that does not exceed the deposit amount. ``unallocated_deposit`` is the
  remainder; ``open_balance`` is the whole charge-net total minus the
  allocated total.
* A deposit is an exception when anything is unallocated or open. When
  ``unallocated > 0`` and ``fee_total > 0`` and ``unallocated != fee_total``,
  the code is ``I-FEE-DRIFT``.

Exit code is non-zero when any derived value disagrees with the fixture. It is
wired into the fast CI job (``.github/workflows/ci.yml``, step "Golden fixture
integrity") as a drift gate. It is intentionally *not* part of the pytest
suite: it is a forensic aid, not an assertion against the engine.

Run:
    python scripts/verify_golden_fixture.py
    python scripts/verify_golden_fixture.py --json
"""

from __future__ import annotations

import argparse
import csv
import io
import json
import sys
from datetime import date
from decimal import Decimal
from pathlib import Path
from typing import Any

REPO_ROOT = Path(__file__).resolve().parents[1]
FIXTURE = REPO_ROOT / "tests" / "fixtures" / "reconciliation" / "golden_scenarios.json"

ZERO = Decimal("0")


def _money(value: str | None) -> Decimal:
    """Parse a CSV money cell, defaulting blanks to zero."""
    if value is None or value.strip() == "":
        return ZERO
    return Decimal(value.strip())


def _rows(csv_text: str) -> list[dict[str, str]]:
    """Parse embedded CSV text into dict rows."""
    return list(csv.DictReader(io.StringIO(csv_text)))


def _leg(row: dict[str, str], id_key: str, gross_key: str, date_key: str) -> dict[str, Any]:
    """Normalise one invoice/charge row into gross/fee/refund/net/date."""
    gross = _money(row.get(gross_key))
    fee = _money(row.get("fee"))
    refund = _money(row.get("refund"))
    return {
        "id": row[id_key].strip(),
        "gross": gross,
        "fee": fee,
        "refund": refund,
        "net": gross - fee - refund,
        "date": date.fromisoformat(row[date_key].strip()),
        "currency": row.get("currency", "USD").strip(),
    }


def _derive(scenario: dict[str, Any]) -> dict[str, Any]:
    """Re-derive the expected reconciliation values for one scenario."""
    inputs = scenario["inputs"]
    invoices = [_leg(row, "invoice_id", "amount", "issued_at") for row in _rows(inputs["invoices"])]
    charges = [_leg(row, "charge_id", "amount", "created_at") for row in _rows(inputs["stripe"])]
    deposits = [
        {
            "id": row["deposit_id"].strip(),
            "amount": _money(row["amount"]),
            "date": date.fromisoformat(row["posted_at"].strip()),
        }
        for row in _rows(inputs["bank"])
    ]

    # --- One-to-one invoice/charge linkage on exact (currency, gross) ---
    remaining = list(charges)
    links: list[tuple[dict[str, Any], dict[str, Any]]] = []
    for invoice in sorted(invoices, key=lambda leg: (leg["date"], leg["id"])):
        candidates = [
            charge
            for charge in remaining
            if charge["currency"] == invoice["currency"] and charge["gross"] == invoice["gross"]
        ]
        if not candidates:
            continue
        chosen = min(
            candidates,
            key=lambda charge: (abs((charge["date"] - invoice["date"]).days), charge["id"]),
        )
        remaining.remove(chosen)
        links.append((invoice, chosen))

    link_exceptions = 0
    link_code: str | None = None
    for invoice, charge in links:
        if invoice["net"] == charge["net"]:
            continue
        link_exceptions += 1
        delta_gross = charge["gross"] - invoice["gross"]
        delta_fee = charge["fee"] - invoice["fee"]
        delta_refund = charge["refund"] - invoice["refund"]
        if delta_gross == ZERO and delta_refund == ZERO and delta_fee != ZERO:
            link_code = "I-FEE-DRIFT"

    # --- Deposit allocation (largest subset not exceeding the deposit) ---
    charge_nets: list[Decimal] = [Decimal(str(charge["net"])) for charge in charges]
    allocated_total = ZERO
    fee_total = ZERO
    unallocated = ZERO
    open_balance = ZERO
    allocation_count = 0
    deposit_exceptions = 0
    deposit_code: str | None = None
    for deposit in deposits:
        allocation_count += 1
        amount = Decimal(str(deposit["amount"]))
        # Enumerate subsets; pick the largest subtotal <= amount.
        best_total = ZERO
        best_indices: tuple[int, ...] = ()
        for mask in range(1, 1 << len(charge_nets)):
            indices = tuple(i for i in range(len(charge_nets)) if mask & (1 << i))
            subtotal = sum((charge_nets[i] for i in indices), ZERO)
            if subtotal <= amount and subtotal > best_total:
                best_total = subtotal
                best_indices = indices
        deposit_fee_total = sum((Decimal(str(charges[i]["fee"])) for i in best_indices), ZERO)
        residual = amount - best_total
        deposit_open_balance = sum(charge_nets, ZERO) - best_total
        allocated_total += best_total
        fee_total += deposit_fee_total
        unallocated += residual
        open_balance += deposit_open_balance
        # A deposit-level exception exists when residual/open balance is non-zero.
        if residual != ZERO or deposit_open_balance != ZERO:
            deposit_exceptions += 1
        if residual > ZERO and deposit_fee_total > ZERO and residual != deposit_fee_total:
            deposit_code = "I-FEE-DRIFT"

    exception_count = link_exceptions + deposit_exceptions

    return {
        "import": {
            "invoice_accepted": len(invoices),
            "stripe_accepted": len(charges),
            "bank_accepted": len(deposits),
            "invalid_rows": 0,
        },
        "reconciliation": {
            "match_count": len(links),
            "exception_count": exception_count,
            "exception_code": deposit_code or link_code,
            "exception_severity": "MEDIUM" if (deposit_code or link_code) else None,
            "allocation_count": allocation_count,
            "allocated_total": f"{allocated_total:.2f}",
            "open_balance": f"{open_balance:.2f}",
            "unallocated_deposit": f"{unallocated:.2f}",
            "fee_total": f"{fee_total:.2f}",
        },
        "_derivation": {
            "links": [
                {
                    "invoice": invoice["id"],
                    "charge": charge["id"],
                    "invoice_net": f"{invoice['net']:.2f}",
                    "charge_net": f"{charge['net']:.2f}",
                }
                for invoice, charge in links
            ],
            "charge_nets": [f"{net:.2f}" for net in charge_nets],
            "deposits": [f"{deposit['amount']:.2f}" for deposit in deposits],
            "link_exceptions": link_exceptions,
            "deposit_exceptions": deposit_exceptions,
        },
    }


def _compare(
    scenario_name: str, expected: dict[str, Any], derived: dict[str, Any]
) -> list[tuple[str, str, str]]:
    """Return (key, expected, derived) rows that disagree."""
    mismatches: list[tuple[str, str, str]] = []
    for section in ("import", "reconciliation"):
        want = expected.get(section, {})
        got = derived.get(section, {})
        for key, want_value in want.items():
            got_value = got.get(key)
            if isinstance(want_value, str) and want_value.replace(".", "").isdigit():
                want_value = f"{Decimal(want_value):.2f}"
            if isinstance(got_value, str) and got_value.replace(".", "").isdigit():
                got_value = f"{Decimal(got_value):.2f}"
            if want_value != got_value:
                mismatches.append((f"{section}.{key}", str(want_value), str(got_value)))
    return mismatches


def main(argv: list[str] | None = None) -> int:
    """Derive, compare, print, and return a CI-friendly exit code."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--json", action="store_true", help="Emit machine-readable JSON.")
    args = parser.parse_args(argv)

    fixture = json.loads(FIXTURE.read_text())
    report: dict[str, Any] = {
        "fixture": str(FIXTURE.relative_to(REPO_ROOT)),
        "scenarios": {},
        "ok": True,
    }

    for name, scenario in fixture["scenarios"].items():
        derived = _derive(scenario)
        expected = scenario["expected"]
        mismatches = _compare(name, expected, derived)
        report["scenarios"][name] = {
            "derived": derived,
            "expected": expected,
            "mismatches": mismatches,
        }
        if mismatches:
            report["ok"] = False

    if args.json:
        print(json.dumps(report, indent=2))
        print(f"RESULT: {'PASS' if report['ok'] else 'FAIL'}", file=sys.stderr)
        return 0 if report["ok"] else 1
    else:
        for name, result in report["scenarios"].items():
            print(f"\n=== {name} ===")
            derivation = result["derived"]["_derivation"]
            print(
                "  links:",
                ", ".join(
                    f"{link['invoice']}->{link['charge']} "
                    f"({link['invoice_net']} vs {link['charge_net']})"
                    for link in derivation["links"]
                )
                or "(none)",
            )
            print("  charge nets:", derivation["charge_nets"], "deposits:", derivation["deposits"])
            print(
                "  exceptions:",
                f"{derivation['link_exceptions']} link + "
                f"{derivation['deposit_exceptions']} deposit",
            )
            if result["mismatches"]:
                print("  MISMATCHES:")
                for key, want, got in result["mismatches"]:
                    print(f"    {key}: fixture={want!r} derived={got!r}")
            else:
                print("  all derived values match the fixture")

    print("\nRESULT:", "PASS" if report["ok"] else "FAIL")
    return 0 if report["ok"] else 1


if __name__ == "__main__":
    sys.exit(main())
