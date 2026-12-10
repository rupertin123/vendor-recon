# vendor-recon

Find money a vendor is owed by reconciling **purchase orders, invoices, proof of delivery and
remittances**, and produce evidence a client can use to dispute each claim.

Retail vendors (for example on Amazon Vendor Central) are paid net of deductions: shortages,
price claims, co-op fees. Some of those deductions are wrong, some are taken twice, some payments
arrive short with no explanation, and some invoices are never paid. Finding them means matching
thousands of rows across files that rarely agree on formats, currencies or invoice references.

`vendor-recon` does that matching with pandas and DuckDB, applies explicit recovery rules, and
refuses to guess: anything ambiguous goes to a *needs clarification* list instead of becoming a
claim that cannot be defended.

## What it finds

| Finding | Rule |
|---|---|
| `DISPUTABLE_SHORTAGE` | Shortage deduction larger than (invoiced − delivered units) × price, using proof of delivery |
| `DISPUTABLE_PRICE` | Price-claim deduction larger than what invoice prices above the agreed PO cost justify |
| `DUPLICATE_DEDUCTION` | Same deduction code and amount taken again in a later payment |
| `UNEXPLAINED_SHORT_PAY` | Invoice total − payments − deductions, when there is still a gap |
| `UNPAID_PAST_DUE` | No remittance at all and the due date has passed |

Every finding carries a plain-English `evidence` sentence and the exact source rows it relies on
(`remittances.csv:120;invoices.xlsx:271;deliveries.parquet:88`), so it can be checked by hand.

## What it refuses to claim

An invoice is held back, and listed with the reason, when:

- a price, quantity or date cannot be read (`N/A`, decimal commas like `1.234,50`, day-first dates);
- its PO line does not exist, or the PO and invoice use different currencies;
- there is no exchange rate on or before the invoice date;
- a remittance reference matches **several** invoices (all candidates are held, so a paid invoice is
  never reported as unpaid);
- a shortage is deducted but there is no proof of delivery for the line.

Remittances that match no invoice are reported too.

## How it works

```
loading.py      read CSV / Excel / Parquet, snake_case headers, typed columns, source row numbers
cleaning.py     money, dates, IDs and invoice-reference keys ('INV-000123' = 'inv000123' = '123')
matching.py     remittance -> invoice: exact, normalized, ambiguous or unmatched
fx.py           as-of exchange rates (latest rate on or before a date)
reconcile.py    quality checks + the five recovery rules
report.py       Excel workbook, CSV, one-page PDF; sql/summary.sql runs in DuckDB
synthetic.py    seeded test data with planted discrepancies and an answer key
```

Amounts are compared **in each invoice's own currency**. A CAD invoice paid in USD is converted at
the payment-date rate, so exchange-rate moves never look like underpayments; findings are then
reported in USD at the invoice-date rate. Differences under USD 1.00 (configurable) are ignored.

## Run it

```bash
uv venv && uv pip install -e ".[dev]"   # or: pip install -e ".[dev]"

vendor-recon demo --out demo/                    # synthetic data + full run
vendor-recon run path/to/folder --as-of 2026-10-01 --out reports/
```

`run` expects one file per table in the folder, in any of the three formats:
`purchase_orders`, `invoices`, `deliveries`, `remittances`, `fx_rates`
(column names are matched case- and space-insensitively; see `SCHEMAS` in `loading.py`).

Output of `vendor-recon demo` (244 invoices in USD, CAD, MXN and EUR):

```
              finding                                            description  invoices  recoverable_usd
      UNPAID_PAST_DUE                      Invoices past due with no payment        16         62128.27
UNEXPLAINED_SHORT_PAY                  Payments short with no deduction code        16          6887.23
  DISPUTABLE_SHORTAGE Shortage deductions not supported by proof of delivery        34          6500.85
     DISPUTABLE_PRICE     Price claims where the invoice matched the PO cost        17          2767.02
  DUPLICATE_DEDUCTION                                 Deductions taken twice        16          1907.57

Total recoverable: USD 80,190.94
Needs clarification: 6 items
```

The workbook has five sheets: *Summary*, *Findings*, *Needs clarification*, *By month*
(DuckDB query with a running total per finding type) and *Invoice ledger*.

## How it is validated

```bash
pytest      # 35 tests
ruff check .
```

- **Unit tests** for every parser and rule, including the cases that must *not* produce a claim
  (justified price claims, payments in another currency, rounding noise).
- **End-to-end test**: `synthetic.py` plants a known set of discrepancies and data problems in
  messy files (mixed money and date formats, lower-case currencies, three reference styles, Excel
  and Parquet inputs). The pipeline must recover **exactly** that set: every planted finding, with
  the right amount (±0.02 USD), no extra findings, and the same clarification list.

The data in this repository is synthetic. No client data was used.

## Notes on how it was built

Built with an AI coding assistant (Claude Code). AI output is treated as a draft: results are
trusted only because the tests above check them against an answer key. The tests caught real bugs
during development; for example, `1.234,50` was first read as 1.2345 instead of being flagged.

## License

MIT
