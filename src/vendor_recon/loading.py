"""Load the five input tables from CSV, Excel or Parquet and coerce them to known types."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

import pandas as pd

from vendor_recon import cleaning

# Column name -> kind. Kinds decide which cleaning function is applied.
SCHEMAS: dict[str, dict[str, str]] = {
    "purchase_orders": {
        "po_number": "id",
        "asin": "id",
        "ordered_qty": "int",
        "unit_cost": "money",
        "currency": "currency",
        "order_date": "date",
    },
    "invoices": {
        "invoice_number": "text",
        "po_number": "id",
        "asin": "id",
        "invoiced_qty": "int",
        "unit_price": "money",
        "currency": "currency",
        "invoice_date": "date",
        "due_date": "date",
    },
    "deliveries": {"po_number": "id", "asin": "id", "delivered_qty": "int", "pod_reference": "text"},
    "remittances": {
        "payment_id": "text",
        "invoice_reference": "text",
        "payment_date": "date",
        "currency": "currency",
        "paid_amount": "money",
        "deduction_code": "text",
        "deduction_amount": "money",
    },
    "fx_rates": {"date": "date", "currency": "currency", "usd_per_unit": "money"},
}

_CLEANERS = {
    "id": cleaning.normalize_id,
    "money": cleaning.parse_money,
    "date": cleaning.parse_dates,
    "currency": cleaning.normalize_currency,
    "int": lambda s: pd.to_numeric(s, errors="coerce").astype("Int64"),
    "text": lambda s: s.astype("string").str.strip(),
}


class SchemaError(ValueError):
    """A required column is missing: the file cannot be analysed at all."""


@dataclass(frozen=True)
class Inputs:
    purchase_orders: pd.DataFrame
    invoices: pd.DataFrame
    deliveries: pd.DataFrame
    remittances: pd.DataFrame
    fx_rates: pd.DataFrame


def read_table(path: Path) -> pd.DataFrame:
    """Read CSV, Excel or Parquet as raw strings/objects (no type guessing)."""
    suffix = path.suffix.lower()
    if suffix == ".csv":
        return pd.read_csv(path, dtype=str, keep_default_na=False, na_values=[""])
    if suffix in {".xlsx", ".xls"}:
        return pd.read_excel(path, dtype=str)
    if suffix == ".parquet":
        return pd.read_parquet(path)
    raise ValueError(f"Unsupported file type: {path.name}")


def coerce(raw: pd.DataFrame, table: str, source_name: str) -> pd.DataFrame:
    """Apply the schema of `table` and add a `source` column such as 'invoices.csv:14'.

    Row numbers are 1-based and count the header line, so they match what a person sees
    when opening the file in a spreadsheet: they are the evidence trail for every finding.
    """
    df = cleaning.snake_case_columns(raw)
    schema = SCHEMAS[table]
    missing = [c for c in schema if c not in df.columns]
    if missing:
        raise SchemaError(f"{source_name}: missing columns {missing}")
    out = pd.DataFrame({col: _CLEANERS[kind](df[col]) for col, kind in schema.items()})
    out["source"] = [f"{source_name}:{i + 2}" for i in range(len(out))]
    return out


def load_inputs(folder: Path) -> Inputs:
    """Load `<table>.csv|xlsx|parquet` for every table from one folder."""
    tables = {}
    for table in SCHEMAS:
        candidates = sorted(folder.glob(f"{table}.*"))
        if not candidates:
            raise FileNotFoundError(f"No file for '{table}' in {folder}")
        path = candidates[0]
        tables[table] = coerce(read_table(path), table, path.name)
    return Inputs(**tables)
