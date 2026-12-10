"""Normalisation helpers for messy vendor files.

Every function here is pure and vectorised over a pandas Series, so the same rules apply
to CSV, Excel and Parquet inputs. Values that cannot be parsed become NaN/NaT instead of
being guessed; the quality checks report them later.
"""

from __future__ import annotations

import re

import pandas as pd

_NON_ALNUM = re.compile(r"[^A-Z0-9]")
_INVOICE_PREFIX = re.compile(r"^(INVOICE|INV)")
_MONEY_JUNK = re.compile(r"[^\d,.\-()]")
_PLAIN_AMOUNT = re.compile(r"-?\d+(\.\d+)?")
_THOUSANDS_AMOUNT = re.compile(r"-?\d{1,3}(,\d{3})+(\.\d+)?")

# US vendor portals export month/day/year; ISO dates also appear in API exports.
# Day/month/year is deliberately NOT accepted: "03/05/2026" would be ambiguous.
DATE_FORMATS = ("%Y-%m-%d", "%m/%d/%Y", "%m/%d/%y")


def snake_case_columns(df: pd.DataFrame) -> pd.DataFrame:
    """'Invoice Number ' -> 'invoice_number'."""
    renamed = {c: re.sub(r"[^a-z0-9]+", "_", str(c).strip().lower()).strip("_") for c in df.columns}
    return df.rename(columns=renamed)


def parse_money(values: pd.Series) -> pd.Series:
    """Parse '$1,234.50', '(12.00)', '1234.5' or numbers into floats.

    Parentheses mean a negative amount (accounting notation). Commas are accepted only
    as thousands separators in groups of three; a decimal comma ('1.234,50') does not
    fit that pattern and becomes NaN, so it is flagged instead of read as 1.2345.
    """

    def one(value: object) -> float:
        if value is None or (isinstance(value, float) and pd.isna(value)):
            return float("nan")
        if isinstance(value, (int, float)):
            return float(value)
        text = _MONEY_JUNK.sub("", str(value).strip())
        negative = text.startswith("(") and text.endswith(")")
        text = text.strip("()")
        if not _PLAIN_AMOUNT.fullmatch(text) and not _THOUSANDS_AMOUNT.fullmatch(text):
            return float("nan")
        amount = float(text.replace(",", ""))
        return -amount if negative else amount

    return values.map(one).astype("float64")


def parse_dates(values: pd.Series) -> pd.Series:
    """Parse the accepted DATE_FORMATS; anything else becomes NaT."""
    text = values.astype("string").str.strip()
    result = pd.Series(pd.NaT, index=values.index, dtype="datetime64[ns]")
    for fmt in DATE_FORMATS:
        missing = result.isna()
        if not missing.any():
            break
        result[missing] = pd.to_datetime(text[missing], format=fmt, errors="coerce")
    return result


def normalize_id(values: pd.Series) -> pd.Series:
    """Uppercase and strip everything but letters and digits: ' po-123 ' -> 'PO123'."""
    return values.astype("string").str.upper().str.replace(_NON_ALNUM, "", regex=True)


def invoice_match_key(values: pd.Series) -> pd.Series:
    """Key used to match remittance references to invoices.

    Remittances often write the same invoice as 'INV-000123', 'inv000123' or '123'.
    The key drops the INV/INVOICE prefix and leading zeros so all three collide.
    """
    key = normalize_id(values).str.replace(_INVOICE_PREFIX, "", regex=True).str.lstrip("0")
    return key.mask(key == "", pd.NA)


def normalize_currency(values: pd.Series) -> pd.Series:
    """'usd ' -> 'USD'; empty strings become missing."""
    code = values.astype("string").str.strip().str.upper()
    return code.mask(code == "", pd.NA)
