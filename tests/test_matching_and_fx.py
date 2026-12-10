import pandas as pd
import pytest

from vendor_recon.fx import usd_rate
from vendor_recon.matching import AMBIGUOUS, EXACT, NORMALIZED, UNMATCHED, match_remittances


def test_match_statuses():
    invoices = pd.Series(["INV-000001", "INV-000002", "INVOICE-2"])
    rem = pd.DataFrame({"invoice_reference": ["INV-000001", "inv1", "2", "INV-9", None]})
    out = match_remittances(rem, invoices)
    assert list(out["match_status"]) == [EXACT, NORMALIZED, AMBIGUOUS, UNMATCHED, UNMATCHED]
    assert list(out["invoice_number"][:2]) == ["INV-000001", "INV-000001"]
    assert sorted(out["candidates"].iloc[2]) == ["INV-000002", "INVOICE-2"]


def test_usd_rate_uses_latest_rate_on_or_before_the_date():
    fx = pd.DataFrame(
        {
            "date": pd.to_datetime(["2026-01-02", "2026-01-05"]),
            "currency": ["CAD", "CAD"],
            "usd_per_unit": [0.70, 0.80],
        }
    )
    frame = pd.DataFrame(
        {
            "currency": ["CAD", "CAD", "USD", "CAD", "EUR"],
            "day": pd.to_datetime(["2026-01-03", "2026-01-05", "2026-01-03", "2026-01-01", "2026-01-03"]),
        }
    )
    rates = usd_rate(frame, "currency", "day", fx)
    assert rates.iloc[0] == pytest.approx(0.70)  # weekend -> Friday's rate
    assert rates.iloc[1] == pytest.approx(0.80)
    assert rates.iloc[2] == 1.0
    assert rates.iloc[3:].isna().all()  # before the first rate / unknown currency
