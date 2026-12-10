from __future__ import annotations

import pandas as pd
import pytest

from vendor_recon.loading import Inputs, coerce


def make_inputs(**tables: list[dict]) -> Inputs:
    """Build typed Inputs from small lists of raw rows (missing tables are empty)."""
    empty = {
        "purchase_orders": ["po_number", "asin", "ordered_qty", "unit_cost", "currency", "order_date"],
        "invoices": [
            "invoice_number",
            "po_number",
            "asin",
            "invoiced_qty",
            "unit_price",
            "currency",
            "invoice_date",
            "due_date",
        ],
        "deliveries": ["po_number", "asin", "delivered_qty", "pod_reference"],
        "remittances": [
            "payment_id",
            "invoice_reference",
            "payment_date",
            "currency",
            "paid_amount",
            "deduction_code",
            "deduction_amount",
        ],
        "fx_rates": ["date", "currency", "usd_per_unit"],
    }
    frames = {}
    for name, columns in empty.items():
        raw = pd.DataFrame(tables.get(name, []), columns=columns).astype(object)
        frames[name] = coerce(raw.where(raw.notna(), None), name, f"{name}.csv")
    return Inputs(**frames)


@pytest.fixture
def one_invoice() -> dict[str, list[dict]]:
    """INV-1: 10 units at 20.00 USD, fully delivered, due 2026-03-01."""
    return {
        "purchase_orders": [
            {
                "po_number": "PO-1",
                "asin": "A1",
                "ordered_qty": "10",
                "unit_cost": "20.00",
                "currency": "USD",
                "order_date": "2026-01-01",
            }
        ],
        "invoices": [
            {
                "invoice_number": "INV-1",
                "po_number": "PO-1",
                "asin": "A1",
                "invoiced_qty": "10",
                "unit_price": "20.00",
                "currency": "USD",
                "invoice_date": "2026-01-10",
                "due_date": "2026-03-01",
            }
        ],
        "deliveries": [{"po_number": "PO-1", "asin": "A1", "delivered_qty": "10", "pod_reference": "POD-1"}],
        "fx_rates": [{"date": "2026-01-01", "currency": "CAD", "usd_per_unit": "0.75"}],
    }
