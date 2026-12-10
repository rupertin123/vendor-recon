"""Deterministic synthetic vendor data with planted, known discrepancies.

The generator writes the same five files a real client would send (in deliberately messy
formats) plus `expected_findings.csv` and `expected_clarifications.csv`: the answer key.
Tests run the pipeline on this data and require it to recover exactly the planted cases,
which is how the reconciliation logic is validated without access to client data.
"""

from __future__ import annotations

import random
from dataclasses import dataclass, field
from datetime import date, timedelta
from pathlib import Path

import pandas as pd

CURRENCIES = {"USD": 1.0, "CAD": 0.73, "MXN": 0.055, "EUR": 1.08}
START = date(2026, 1, 5)
AS_OF = date(2026, 10, 1)


@dataclass
class _Book:
    """Rows of every output table plus the answer key."""

    purchase_orders: list[dict] = field(default_factory=list)
    invoices: list[dict] = field(default_factory=list)
    deliveries: list[dict] = field(default_factory=list)
    remittances: list[dict] = field(default_factory=list)
    expected: list[dict] = field(default_factory=list)
    clarifications: list[dict] = field(default_factory=list)


def fx_table(rng: random.Random) -> pd.DataFrame:
    """Business-day rates following a small random walk around a base value."""
    rows, day = [], START - timedelta(days=10)
    level = dict(CURRENCIES)
    while day <= AS_OF:
        if day.weekday() < 5:
            for ccy in ("CAD", "MXN", "EUR"):
                level[ccy] *= 1 + rng.uniform(-0.004, 0.004)
                rows.append({"date": day.isoformat(), "currency": ccy, "usd_per_unit": round(level[ccy], 6)})
        day += timedelta(days=1)
    return pd.DataFrame(rows)


def rate_on(fx: pd.DataFrame, ccy: str, day: date) -> float:
    if ccy == "USD":
        return 1.0
    known = fx[(fx["currency"] == ccy) & (fx["date"] <= day.isoformat())]
    return float(known.iloc[-1]["usd_per_unit"])


def _money(rng: random.Random, value: float) -> str:
    """Write amounts the way different exports do."""
    style = rng.random()
    if style < 0.4:
        return f"{value:.2f}"
    if style < 0.8:
        return f"${value:,.2f}"
    return f"{value:,.2f}"


def _date(rng: random.Random, day: date) -> str:
    return day.isoformat() if rng.random() < 0.6 else day.strftime("%m/%d/%Y")


def _reference(rng: random.Random, invoice_number: str) -> str:
    style = rng.random()
    if style < 0.6:
        return invoice_number
    if style < 0.8:
        return invoice_number.lower().replace("-", "")
    return invoice_number.split("-")[1].lstrip("0")


class _Builder:
    def __init__(self, seed: int, n_invoices: int):
        self.rng = random.Random(seed)
        self.fx = fx_table(self.rng)
        self.book = _Book()
        self.n = n_invoices
        self.payment_seq = 0

    # -- base documents ------------------------------------------------------
    def invoice(self, number: int, ccy: str, day: date, due_in: int = 60) -> tuple[str, list[dict]]:
        rng, inv = self.rng, f"INV-{number:06d}"
        po = f"PO-{number:05d}"
        lines = []
        for k in range(rng.randint(1, 3)):
            asin = f"B0{rng.randint(10_000_000, 99_999_999)}"
            qty = rng.randint(5, 60)
            cost = round(rng.uniform(4, 120) / CURRENCIES[ccy], 2)  # USD 4-120 in local currency
            lines.append({"asin": asin, "qty": qty, "price": cost})
            self.book.purchase_orders.append(
                {
                    "PO Number": po,
                    "ASIN": asin,
                    "Ordered Qty": qty,
                    "Unit Cost": _money(rng, cost),
                    "Currency": ccy,
                    "Order Date": _date(rng, day - timedelta(days=14)),
                }
            )
            self.book.invoices.append(
                {
                    "Invoice Number": inv,
                    "PO Number": po,
                    "ASIN": asin,
                    "Invoiced Qty": qty,
                    "Unit Price": _money(rng, cost),
                    "Currency": ccy.lower() if k else ccy,
                    "Invoice Date": _date(rng, day),
                    "Due Date": _date(rng, day + timedelta(days=due_in)),
                }
            )
            self.book.deliveries.append(
                {
                    "PO Number": po.lower(),
                    "ASIN": asin,
                    "Delivered Qty": qty,
                    "POD Reference": f"POD-{number}-{k}",
                }
            )
        return inv, lines

    def pay(
        self,
        inv: str,
        ccy: str,
        day: date,
        paid: float,
        code: str = "",
        deduction: float = 0.0,
        pay_ccy: str | None = None,
    ) -> None:
        pay_ccy = pay_ccy or ccy
        factor = rate_on(self.fx, ccy, day) / rate_on(self.fx, pay_ccy, day)
        self.payment_seq += 1
        self.book.remittances.append(
            {
                "Payment ID": f"PAY-{self.payment_seq:06d}",
                "Invoice Reference": _reference(self.rng, inv),
                "Payment Date": _date(self.rng, day),
                "Currency": pay_ccy,
                "Paid Amount": _money(self.rng, round(paid * factor, 2)),
                "Deduction Code": code,
                "Deduction Amount": _money(self.rng, round(deduction * factor, 2)) if code else "",
            }
        )

    def expect(self, inv: str, kind: str, amount: float, ccy: str, day: date) -> None:
        self.book.expected.append(
            {
                "invoice_number": inv,
                "finding": kind,
                "amount_usd": round(amount * rate_on(self.fx, ccy, day), 2),
            }
        )

    # -- scenarios -------------------------------------------------------------
    def build(self) -> _Book:
        scenarios = ["clean"] * 12 + [
            "clean_fx_payment",
            "shortage_all_delivered",
            "shortage_partly_justified",
            "price_claim",
            "duplicate_deduction",
            "short_pay",
            "unpaid_overdue",
            "unpaid_not_due",
        ] * 2
        plan = [scenarios[i % len(scenarios)] for i in range(self.n)]
        for number, scenario in enumerate(plan, start=1):
            ccy = self.rng.choices(list(CURRENCIES), weights=[70, 12, 10, 8])[0]
            day = START + timedelta(days=self.rng.randint(0, 200))
            getattr(self, f"_{scenario}")(number, ccy, day)
        self._data_quality_traps()
        return self.book

    def _total(self, lines: list[dict]) -> float:
        return round(sum(line["qty"] * line["price"] for line in lines), 2)

    def _clean(self, n: int, ccy: str, day: date) -> None:
        inv, lines = self.invoice(n, ccy, day)
        self.pay(inv, ccy, day + timedelta(days=45), self._total(lines))

    def _clean_fx_payment(self, n: int, ccy: str, day: date) -> None:
        ccy = "CAD"
        inv, lines = self.invoice(n, ccy, day)
        self.pay(inv, ccy, day + timedelta(days=40), self._total(lines), pay_ccy="USD")

    def _shortage_all_delivered(self, n: int, ccy: str, day: date) -> None:
        inv, lines = self.invoice(n, ccy, day)
        deduction = round(lines[0]["price"] * 3, 2)
        self.pay(inv, ccy, day + timedelta(days=50), self._total(lines) - deduction, "SHORTAGE", deduction)
        self.expect(inv, "DISPUTABLE_SHORTAGE", deduction, ccy, day)

    def _shortage_partly_justified(self, n: int, ccy: str, day: date) -> None:
        inv, lines = self.invoice(n, ccy, day)
        self.book.deliveries[-len(lines)]["Delivered Qty"] = lines[0]["qty"] - 2  # really short by 2
        deduction = round(lines[0]["price"] * 5, 2)  # but 5 units were deducted
        self.pay(inv, ccy, day + timedelta(days=50), self._total(lines) - deduction, "shortage", deduction)
        self.expect(inv, "DISPUTABLE_SHORTAGE", round(lines[0]["price"] * 3, 2), ccy, day)

    def _price_claim(self, n: int, ccy: str, day: date) -> None:
        inv, lines = self.invoice(n, ccy, day)
        deduction = round(lines[0]["qty"] * lines[0]["price"] * 0.08, 2)
        self.pay(inv, ccy, day + timedelta(days=55), self._total(lines) - deduction, "PRICE", deduction)
        self.expect(inv, "DISPUTABLE_PRICE", deduction, ccy, day)

    def _duplicate_deduction(self, n: int, ccy: str, day: date) -> None:
        inv, lines = self.invoice(n, ccy, day)
        coop, total = round(self._total(lines) * 0.04, 2), self._total(lines)
        first = round(total / 2, 2)
        self.pay(inv, ccy, day + timedelta(days=30), first - coop, "COOP", coop)
        self.pay(inv, ccy, day + timedelta(days=60), total - first - coop, "COOP", coop)
        self.expect(inv, "DUPLICATE_DEDUCTION", coop, ccy, day)

    def _short_pay(self, n: int, ccy: str, day: date) -> None:
        inv, lines = self.invoice(n, ccy, day)
        gap = round(self._total(lines) * 0.1, 2)
        self.pay(inv, ccy, day + timedelta(days=45), self._total(lines) - gap)
        self.expect(inv, "UNEXPLAINED_SHORT_PAY", gap, ccy, day)

    def _unpaid_overdue(self, n: int, ccy: str, day: date) -> None:
        day = min(day, AS_OF - timedelta(days=90))
        inv, lines = self.invoice(n, ccy, day, due_in=60)
        self.expect(inv, "UNPAID_PAST_DUE", self._total(lines), ccy, day)

    def _unpaid_not_due(self, n: int, ccy: str, day: date) -> None:
        self.invoice(n, ccy, AS_OF - timedelta(days=10), due_in=60)

    def _data_quality_traps(self) -> None:
        """Cases a careful analyst escalates instead of guessing."""
        base = self.n + 1
        inv, lines = self.invoice(base, "USD", date(2026, 3, 2))
        self.book.invoices[-1]["Unit Price"] = "N/A"
        self.pay(inv, "USD", date(2026, 4, 20), self._total(lines) * 0.5)
        self._clarify(inv, "unit price missing, unreadable or not positive")

        inv, lines = self.invoice(base + 1, "USD", date(2026, 3, 9))
        self.book.invoices[-1]["PO Number"] = "PO-99999"
        self._clarify(inv, "PO number / ASIN not found in purchase orders")

        inv, lines = self.invoice(base + 2, "USD", date(2026, 4, 1))
        twin = f"INVOICE-{base + 2}"
        twin_lines = [dict(row, **{"Invoice Number": twin}) for row in self.book.invoices[-len(lines) :]]
        self.book.invoices.extend(twin_lines)
        self.pay(inv, "USD", date(2026, 5, 15), self._total(lines))
        self.book.remittances[-1]["Invoice Reference"] = str(base + 2)
        self._clarify(None, "reference matches several invoices")
        self._clarify(inv, "possible payment under an ambiguous reference")
        self._clarify(twin, "possible payment under an ambiguous reference")

        self.payment_seq += 1
        self.book.remittances.append(
            {
                "Payment ID": f"PAY-{self.payment_seq:06d}",
                "Invoice Reference": "INV-777777",
                "Payment Date": "2026-06-01",
                "Currency": "USD",
                "Paid Amount": "250.00",
                "Deduction Code": "",
                "Deduction Amount": "",
            }
        )
        self._clarify(None, "reference does not match any invoice")

    def _clarify(self, invoice: str | None, problem: str) -> None:
        self.book.clarifications.append({"invoice_number": invoice, "problem": problem})


def generate(folder: Path, seed: int = 7, n_invoices: int = 240) -> Path:
    """Write the synthetic dataset to `folder` and return it."""
    folder.mkdir(parents=True, exist_ok=True)
    builder = _Builder(seed, n_invoices)
    book = builder.build()
    pd.DataFrame(book.purchase_orders).to_csv(folder / "purchase_orders.csv", index=False)
    pd.DataFrame(book.invoices).to_excel(folder / "invoices.xlsx", index=False)
    pd.DataFrame(book.deliveries).to_parquet(folder / "deliveries.parquet", index=False)
    pd.DataFrame(book.remittances).to_csv(folder / "remittances.csv", index=False)
    builder.fx.to_csv(folder / "fx_rates.csv", index=False)
    pd.DataFrame(book.expected).to_csv(folder / "expected_findings.csv", index=False)
    pd.DataFrame(book.clarifications).to_csv(folder / "expected_clarifications.csv", index=False)
    return folder
