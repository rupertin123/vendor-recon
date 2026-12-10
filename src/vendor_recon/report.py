"""Client deliverables: Excel workbook, CSV of findings and a one-page PDF summary."""

from __future__ import annotations

from importlib.resources import files
from pathlib import Path

import duckdb
import pandas as pd
from fpdf import FPDF

from vendor_recon.reconcile import Result, Settings

FINDING_LABELS = {
    "DISPUTABLE_SHORTAGE": "Shortage deductions not supported by proof of delivery",
    "DISPUTABLE_PRICE": "Price claims where the invoice matched the PO cost",
    "DUPLICATE_DEDUCTION": "Deductions taken twice",
    "UNEXPLAINED_SHORT_PAY": "Payments short with no deduction code",
    "UNPAID_PAST_DUE": "Invoices past due with no payment",
}


def monthly_summary(result: Result) -> pd.DataFrame:
    """Run sql/summary.sql in DuckDB over the result tables."""
    query = files("vendor_recon").joinpath("sql/summary.sql").read_text()
    with duckdb.connect() as con:
        con.register("findings", result.findings)
        con.register("ledger", result.invoice_ledger)
        return con.execute(query).df()


def totals_by_type(findings: pd.DataFrame) -> pd.DataFrame:
    totals = (
        findings.groupby("finding", as_index=False)
        .agg(invoices=("invoice_number", "nunique"), recoverable_usd=("amount_usd", "sum"))
        .sort_values("recoverable_usd", ascending=False)
    )
    totals["description"] = totals["finding"].map(FINDING_LABELS)
    return totals[["finding", "description", "invoices", "recoverable_usd"]]


def write_reports(result: Result, settings: Settings, out: Path) -> dict[str, Path]:
    out.mkdir(parents=True, exist_ok=True)
    totals = totals_by_type(result.findings)
    paths = {
        "excel": out / "reconciliation.xlsx",
        "csv": out / "findings.csv",
        "pdf": out / "summary.pdf",
    }
    with pd.ExcelWriter(paths["excel"]) as xl:
        totals.to_excel(xl, sheet_name="Summary", index=False)
        result.findings.to_excel(xl, sheet_name="Findings", index=False)
        result.needs_clarification.to_excel(xl, sheet_name="Needs clarification", index=False)
        monthly_summary(result).to_excel(xl, sheet_name="By month", index=False)
        result.invoice_ledger.to_excel(xl, sheet_name="Invoice ledger", index=False)
    result.findings.to_csv(paths["csv"], index=False)
    _write_pdf(result, settings, totals, paths["pdf"])
    return paths


def _write_pdf(result: Result, settings: Settings, totals: pd.DataFrame, path: Path) -> None:
    pdf = FPDF()
    pdf.add_page()
    pdf.set_font("Helvetica", "B", 15)
    pdf.cell(0, 10, "Vendor reconciliation - recovery summary", new_x="LMARGIN", new_y="NEXT")
    pdf.set_font("Helvetica", size=10)
    ledger = result.invoice_ledger
    pdf.multi_cell(
        0,
        6,
        (
            f"As of {settings.as_of:%Y-%m-%d}. {len(ledger)} invoices analysed, "
            f"{int(ledger['blocked'].sum())} held back for clarification. "
            f"Total recoverable: USD {result.findings['amount_usd'].sum():,.2f} "
            f"(findings below USD {settings.tolerance_usd:,.2f} are ignored)."
        ),
    )
    pdf.ln(3)
    _table(
        pdf,
        ["Finding", "Invoices", "USD"],
        [[row.description, str(row.invoices), f"{row.recoverable_usd:,.2f}"] for row in totals.itertuples()],
        widths=[120, 25, 40],
    )
    pdf.ln(4)
    pdf.set_font("Helvetica", "B", 11)
    pdf.cell(0, 8, "Largest deduction disputes (unpaid invoices excluded)", new_x="LMARGIN", new_y="NEXT")
    top = result.findings[result.findings["finding"] != "UNPAID_PAST_DUE"].head(10)
    _table(
        pdf,
        ["Invoice", "Finding", "USD"],
        [[r.invoice_number, r.finding, f"{r.amount_usd:,.2f}"] for r in top.itertuples()],
        widths=[45, 100, 40],
    )
    pdf.ln(4)
    pdf.set_font("Helvetica", "I", 9)
    pdf.multi_cell(
        0,
        5,
        (
            f"{len(result.needs_clarification)} data issues need a human decision before those invoices can be "
            "claimed (see the 'Needs clarification' sheet). Every finding lists the source file rows it is based on."
        ),
    )
    pdf.output(str(path))


def _table(pdf: FPDF, header: list[str], rows: list[list[str]], widths: list[int]) -> None:
    pdf.set_font("Helvetica", "B", 9)
    for title, width in zip(header, widths, strict=True):
        pdf.cell(width, 7, title, border=1)
    pdf.ln()
    pdf.set_font("Helvetica", size=9)
    for row in rows:
        for value, width in zip(row, widths, strict=True):
            numeric = value.replace(",", "").replace(".", "").isdigit()
            pdf.cell(width, 6, str(value)[:70], border=1, align="R" if numeric else "L")
        pdf.ln()
