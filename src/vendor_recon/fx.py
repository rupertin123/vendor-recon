"""Currency conversion with as-of rates (the latest published rate on or before a date)."""

from __future__ import annotations

import pandas as pd

BASE_CURRENCY = "USD"


def usd_rate(frame: pd.DataFrame, currency_col: str, date_col: str, fx_rates: pd.DataFrame) -> pd.Series:
    """USD per unit of `currency_col` at `date_col`, aligned to `frame.index`.

    USD is always 1. A currency with no rate on or before the date gets NaN, which the
    quality checks turn into a 'needs clarification' item instead of a wrong conversion.
    """
    rates = fx_rates.dropna(subset=["date", "currency", "usd_per_unit"]).sort_values("date")
    keys = frame[[currency_col, date_col]].rename(columns={currency_col: "currency", date_col: "date"})
    keys = keys.assign(_row=frame.index).dropna(subset=["currency", "date"]).sort_values("date")
    keys["currency"] = keys["currency"].astype(str)
    rates = rates.assign(currency=rates["currency"].astype(str))

    joined = pd.merge_asof(keys, rates[["date", "currency", "usd_per_unit"]], on="date", by="currency")
    rate = pd.Series(joined["usd_per_unit"].to_numpy(), index=joined["_row"]).reindex(frame.index)
    is_base = frame[currency_col].eq(BASE_CURRENCY).fillna(False).astype(bool)
    return rate.mask(is_base, 1.0).astype("float64")
