"""Reconciliation pipeline: invoices vs. purchase orders, proof of delivery and remittances.

Amounts are compared in each invoice's own currency (so exchange-rate moves between the
invoice date and the payment date never look like underpayments) and every finding is
then reported in USD at the invoice-date rate.

A finding is only emitted when the evidence is complete. Anything that would force a
guess (unknown PO, missing rate, unreadable amount, ambiguous reference...) becomes an
entry in `needs_clarification` and blocks the affected invoice instead.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date

import pandas as pd

from vendor_recon.fx import usd_rate
from vendor_recon.loading import Inputs
from vendor_recon.matching import AMBIGUOUS, UNMATCHED, match_remittances

SHORTAGE, PRICE_CLAIM = "SHORTAGE", "PRICE"

FINDING_COLUMNS = ["invoice_number", "finding", "amount_invoice_ccy", "currency", "amount_usd", "evidence", "sources"]
ISSUE_COLUMNS = ["invoice_number", "source", "problem"]


@dataclass(frozen=True)
class Settings:
    as_of: date
    tolerance_usd: float = 1.00


@dataclass(frozen=True)
class Result:
    findings: pd.DataFrame
    needs_clarification: pd.DataFrame
    invoice_ledger: pd.DataFrame


# ---------------------------------------------------------------- invoice lines


def build_invoice_lines(inputs: Inputs) -> pd.DataFrame:
    """One row per invoice line, enriched with PO cost, delivered quantity and USD rate."""
    po = inputs.purchase_orders.rename(columns={"currency": "po_currency", "source": "po_source"})
    delivered = inputs.deliveries.groupby(["po_number", "asin"], as_index=False).agg(
        delivered_qty=("delivered_qty", "sum"), pod_sources=("source", ";".join)
    )
    lines = inputs.invoices.merge(
        po[["po_number", "asin", "unit_cost", "po_currency", "po_source"]], on=["po_number", "asin"], how="left"
    ).merge(delivered, on=["po_number", "asin"], how="left")
    lines["usd_rate"] = usd_rate(lines, "currency", "invoice_date", inputs.fx_rates)
    lines["line_total"] = lines["invoiced_qty"].astype("float64") * lines["unit_price"]
    return lines


def line_issues(lines: pd.DataFrame) -> pd.DataFrame:
    """Problems that make an invoice impossible to reconcile defensibly."""
    checks = {
        "invoice date missing or not in a supported format": lines["invoice_date"].isna(),
        "unit price missing, unreadable or not positive": ~(lines["unit_price"] > 0),
        "invoiced quantity missing or not positive": ~(lines["invoiced_qty"].fillna(0) > 0),
        "currency missing": lines["currency"].isna(),
        "no exchange rate on or before the invoice date": lines["currency"].notna() & lines["usd_rate"].isna(),
        "PO number / ASIN not found in purchase orders": lines["po_source"].isna(),
        "PO and invoice are in different currencies": lines["po_source"].notna()
        & lines["po_currency"].ne(lines["currency"]).fillna(True),
        "duplicated invoice line (same invoice and ASIN)": lines.duplicated(["invoice_number", "asin"], keep=False),
    }
    return _collect(lines, checks)


# ---------------------------------------------------------------- remittances


def prepare_remittances(inputs: Inputs, invoice_headers: pd.DataFrame) -> pd.DataFrame:
    """Match remittances to invoices and express paid/deducted amounts in invoice currency."""
    rem = match_remittances(inputs.remittances, invoice_headers["invoice_number"])
    rem = rem.merge(
        invoice_headers[["invoice_number", "currency"]].rename(columns={"currency": "invoice_currency"}),
        on="invoice_number",
        how="left",
    )
    rem["deduction_code"] = rem["deduction_code"].str.upper()
    rem["deduction_amount"] = rem["deduction_amount"].fillna(0.0)

    same_ccy = rem["currency"].eq(rem["invoice_currency"]).fillna(False).astype(bool)
    pay_rate = usd_rate(rem, "currency", "payment_date", inputs.fx_rates)
    inv_rate_at_payment = usd_rate(rem, "invoice_currency", "payment_date", inputs.fx_rates)
    factor = (pay_rate / inv_rate_at_payment).where(~same_ccy, 1.0)
    rem["paid_inv_ccy"] = rem["paid_amount"] * factor
    rem["deduction_inv_ccy"] = rem["deduction_amount"] * factor
    return rem


def remittance_issues(rem: pd.DataFrame) -> pd.DataFrame:
    checks = {
        "reference matches several invoices": rem["match_status"].eq(AMBIGUOUS),
        "reference does not match any invoice": rem["match_status"].eq(UNMATCHED),
        "paid amount missing or unreadable": rem["paid_amount"].isna(),
        "payment date missing or not in a supported format": rem["payment_date"].isna(),
        "deduction amount without a deduction code": (rem["deduction_amount"] != 0) & rem["deduction_code"].isna(),
        "cannot convert payment currency to invoice currency": rem["invoice_number"].notna()
        & rem["paid_inv_ccy"].isna(),
    }
    issues = _collect(rem, checks)
    # An ambiguous payment could belong to any candidate: hold all of them back, otherwise an
    # invoice that was actually paid would be reported as unpaid.
    ambiguous = rem[rem["match_status"].eq(AMBIGUOUS)].explode("candidates")
    held = pd.DataFrame(
        {
            "invoice_number": ambiguous["candidates"].astype("string"),
            "source": ambiguous["source"],
            "problem": "possible payment under an ambiguous reference",
        }
    )
    return pd.concat([issues, held], ignore_index=True)


# ---------------------------------------------------------------- rules


def duplicate_deductions(rem: pd.DataFrame) -> tuple[pd.DataFrame, pd.DataFrame]:
    """Split deductions into (first occurrences, repeated ones).

    The same code and amount taken twice on one invoice in two different payments is a
    classic double deduction; only the repeats are claimed back.
    """
    deductions = rem[rem["deduction_code"].notna() & (rem["deduction_amount"] != 0)]
    repeated = deductions.duplicated(["invoice_number", "deduction_code", "deduction_amount"], keep="first")
    return deductions[~repeated], deductions[repeated]


def find_disputable(lines: pd.DataFrame, first_deductions: pd.DataFrame, code: str) -> pd.DataFrame:
    """Deductions of `code` larger than what the documents justify.

    SHORTAGE is justified by units invoiced but not delivered (per proof of delivery);
    PRICE by invoice prices above the agreed PO cost.
    """
    if code == SHORTAGE:
        lines = lines.assign(
            justified=(lines["invoiced_qty"] - lines["delivered_qty"]).clip(lower=0) * lines["unit_price"]
        )
        basis = "invoiced vs. delivered units (proof of delivery)"
        lines = lines.assign(source=lines["source"] + (";" + lines["pod_sources"].astype("string")).fillna(""))
    else:
        lines = lines.assign(justified=(lines["unit_price"] - lines["unit_cost"]).clip(lower=0) * lines["invoiced_qty"])
        basis = "invoice unit price vs. agreed PO cost"

    justified = lines.groupby("invoice_number").agg(justified=("justified", "sum"), line_sources=("source", ";".join))
    taken = (
        first_deductions[first_deductions["deduction_code"] == code]
        .groupby("invoice_number")
        .agg(deducted=("deduction_inv_ccy", "sum"), ded_sources=("source", ";".join))
    )
    out = taken.join(justified, how="inner")
    if out.empty:
        return _no_findings()
    out["amount_invoice_ccy"] = out["deducted"] - out["justified"]
    out["evidence"] = [
        f"{code} deduction {d:,.2f} vs. {j:,.2f} justified by {basis}"
        for d, j in zip(out["deducted"], out["justified"], strict=True)
    ]
    out["sources"] = out["ded_sources"] + ";" + out["line_sources"]
    return _finding(out.reset_index(), f"DISPUTABLE_{code}")


def find_repeated_deductions(repeated: pd.DataFrame) -> pd.DataFrame:
    if repeated.empty:
        return _no_findings()
    out = repeated.groupby("invoice_number").agg(
        amount_invoice_ccy=("deduction_inv_ccy", "sum"),
        codes=("deduction_code", lambda s: ", ".join(sorted(set(s)))),
        sources=("source", ";".join),
    )
    out["evidence"] = "same deduction (" + out["codes"] + ") taken again in a later payment"
    return _finding(out.reset_index(), "DUPLICATE_DEDUCTION")


def find_short_payments(headers: pd.DataFrame, rem: pd.DataFrame) -> pd.DataFrame:
    """Invoice total minus everything paid and deducted (deductions are disputed separately)."""
    settled = rem.groupby("invoice_number").agg(
        paid=("paid_inv_ccy", "sum"), deducted=("deduction_inv_ccy", "sum"), rem_sources=("source", ";".join)
    )
    out = headers.set_index("invoice_number").join(settled, how="inner")
    if out.empty:
        return _no_findings()
    out["amount_invoice_ccy"] = out["total"] - out["paid"] - out["deducted"]
    out["evidence"] = [
        f"invoiced {t:,.2f}, paid {p:,.2f}, deducted {d:,.2f}: {g:,.2f} not explained by any deduction"
        for t, p, d, g in zip(out["total"], out["paid"], out["deducted"], out["amount_invoice_ccy"], strict=True)
    ]
    out["sources"] = out["rem_sources"] + ";" + out["line_sources"]
    return _finding(out.reset_index(), "UNEXPLAINED_SHORT_PAY")


def find_unpaid_past_due(headers: pd.DataFrame, rem: pd.DataFrame, as_of: date) -> pd.DataFrame:
    paid_invoices = set(rem["invoice_number"].dropna())
    overdue = headers[~headers["invoice_number"].isin(paid_invoices) & (headers["due_date"] < pd.Timestamp(as_of))]
    overdue = overdue.assign(
        amount_invoice_ccy=overdue["total"],
        evidence=[f"no remittance found; due {d:%Y-%m-%d}" for d in overdue["due_date"]],
        sources=overdue["line_sources"],
    )
    return _finding(overdue, "UNPAID_PAST_DUE")


# ---------------------------------------------------------------- pipeline


def invoice_headers(lines: pd.DataFrame) -> pd.DataFrame:
    return lines.groupby("invoice_number", as_index=False).agg(
        currency=("currency", "first"),
        invoice_date=("invoice_date", "first"),
        due_date=("due_date", "max"),
        total=("line_total", "sum"),
        usd_rate=("usd_rate", "first"),
        line_sources=("source", ";".join),
    )


def missing_proof_of_delivery(lines: pd.DataFrame, rem: pd.DataFrame) -> pd.DataFrame:
    """Lines of invoices with a SHORTAGE deduction but no delivery record to argue against it."""
    claimed = set(rem.loc[rem["deduction_code"].eq(SHORTAGE), "invoice_number"])
    hits = lines[lines["delivered_qty"].isna() & lines["invoice_number"].isin(claimed)]
    return _collect(hits, {"shortage deduction but no proof of delivery for this line": hits["source"].notna()})


def reconcile(inputs: Inputs, settings: Settings) -> Result:
    lines = build_invoice_lines(inputs)
    headers = invoice_headers(lines)
    rem = prepare_remittances(inputs, headers)

    # 1. Hold back every invoice whose documents are unreliable.
    issues = pd.concat([line_issues(lines), remittance_issues(rem)], ignore_index=True)
    blocked = set(issues["invoice_number"].dropna())
    lines = lines[~lines["invoice_number"].isin(blocked)]
    ok_headers = headers[~headers["invoice_number"].isin(blocked)]
    rem_ok = rem[rem["invoice_number"].notna() & ~rem["invoice_number"].isin(blocked)]

    # 2. Shortage disputes additionally need proof of delivery.
    no_pod = missing_proof_of_delivery(lines, rem_ok)
    issues = pd.concat([issues, no_pod], ignore_index=True)
    shortage_lines = lines[~lines["invoice_number"].isin(set(no_pod["invoice_number"]))]

    # 3. Apply the recovery rules.
    first, repeated = duplicate_deductions(rem_ok)
    findings = pd.concat(
        [
            find_disputable(shortage_lines, first, SHORTAGE),
            find_disputable(lines, first, PRICE_CLAIM),
            find_repeated_deductions(repeated),
            find_short_payments(ok_headers, rem_ok),
            find_unpaid_past_due(ok_headers, rem_ok, settings.as_of),
        ],
        ignore_index=True,
    )

    # 4. Report in USD at the invoice-date rate and drop rounding noise.
    findings = findings.merge(ok_headers[["invoice_number", "currency", "usd_rate"]], on="invoice_number")
    findings["amount_usd"] = (findings["amount_invoice_ccy"] * findings["usd_rate"]).round(2)
    findings["amount_invoice_ccy"] = findings["amount_invoice_ccy"].round(2)
    findings = findings[findings["amount_usd"] > settings.tolerance_usd]
    findings = findings.sort_values(["amount_usd", "invoice_number"], ascending=[False, True])

    return Result(
        findings=findings[FINDING_COLUMNS].reset_index(drop=True),
        needs_clarification=issues[ISSUE_COLUMNS].drop_duplicates().reset_index(drop=True),
        invoice_ledger=headers.assign(blocked=headers["invoice_number"].isin(blocked)).drop(columns=["line_sources"]),
    )


# ---------------------------------------------------------------- helpers


def _collect(frame: pd.DataFrame, checks: dict[str, pd.Series]) -> pd.DataFrame:
    parts = []
    for problem, mask in checks.items():
        hits = frame[mask.fillna(False).astype(bool)]
        parts.append(
            pd.DataFrame(
                {
                    "invoice_number": hits["invoice_number"].astype("string"),
                    "source": hits["source"],
                    "problem": problem,
                }
            )
        )
    return pd.concat(parts, ignore_index=True) if parts else pd.DataFrame(columns=ISSUE_COLUMNS)


def _no_findings() -> pd.DataFrame:
    return pd.DataFrame(
        {c: pd.Series(dtype="object") for c in ["invoice_number", "finding", "evidence", "sources"]}
    ).assign(amount_invoice_ccy=pd.Series(dtype="float64"))


def _finding(frame: pd.DataFrame, kind: str) -> pd.DataFrame:
    return pd.DataFrame(
        {
            "invoice_number": frame["invoice_number"].astype("string"),
            "finding": kind,
            "amount_invoice_ccy": frame["amount_invoice_ccy"].astype("float64"),
            "evidence": frame["evidence"],
            "sources": frame["sources"],
        }
    )
