from datetime import date

import pytest
from conftest import make_inputs

from vendor_recon.reconcile import Settings, reconcile

SETTINGS = Settings(as_of=date(2026, 6, 1))


def payment(paid, code="", deduction="", ref="INV-1", pid="P1", ccy="USD", day="2026-02-20"):
    return {
        "payment_id": pid,
        "invoice_reference": ref,
        "payment_date": day,
        "currency": ccy,
        "paid_amount": paid,
        "deduction_code": code or None,
        "deduction_amount": deduction or None,
    }


def findings(tables):
    result = reconcile(make_inputs(**tables), SETTINGS)
    return {(r.finding, r.amount_usd) for r in result.findings.itertuples()}, result


def test_paid_in_full_has_no_findings(one_invoice):
    got, result = findings({**one_invoice, "remittances": [payment("200.00")]})
    assert got == set()
    assert result.needs_clarification.empty


def test_shortage_deduction_is_disputable_only_above_real_shortage(one_invoice):
    one_invoice["deliveries"][0]["delivered_qty"] = "8"  # 2 units really missing = 40.00
    got, _ = findings({**one_invoice, "remittances": [payment("100.00", "SHORTAGE", "100.00")]})
    assert got == {("DISPUTABLE_SHORTAGE", 60.0)}


def test_price_claim_against_agreed_cost(one_invoice):
    got, _ = findings({**one_invoice, "remittances": [payment("185.00", "PRICE", "15.00")]})
    assert got == {("DISPUTABLE_PRICE", 15.0)}


def test_price_claim_justified_when_invoice_above_po_cost(one_invoice):
    one_invoice["invoices"][0]["unit_price"] = "21.50"  # 1.50 x 10 above PO cost
    got, _ = findings({**one_invoice, "remittances": [payment("200.00", "PRICE", "15.00")]})
    assert got == set()


def test_same_deduction_twice_is_claimed_once(one_invoice):
    got, _ = findings(
        {
            **one_invoice,
            "remittances": [
                payment("90.00", "COOP", "10.00", pid="P1"),
                payment("90.00", "COOP", "10.00", pid="P2", day="2026-03-01"),
            ],
        }
    )
    assert got == {("DUPLICATE_DEDUCTION", 10.0)}


def test_short_payment_without_code(one_invoice):
    got, _ = findings({**one_invoice, "remittances": [payment("150.00")]})
    assert got == {("UNEXPLAINED_SHORT_PAY", 50.0)}


def test_unpaid_past_due(one_invoice):
    got, _ = findings(one_invoice)
    assert got == {("UNPAID_PAST_DUE", 200.0)}


def test_payment_in_other_currency_is_not_a_short_pay(one_invoice):
    one_invoice["purchase_orders"][0]["currency"] = "CAD"
    one_invoice["invoices"][0]["currency"] = "CAD"
    one_invoice["fx_rates"].append({"date": "2026-02-15", "currency": "CAD", "usd_per_unit": "0.70"})
    # 200 CAD paid as USD at the payment-date rate (0.70) = 140.00 USD
    got, result = findings({**one_invoice, "remittances": [payment("140.00", ccy="USD")]})
    assert got == set()
    assert result.needs_clarification.empty


def test_findings_are_reported_in_usd_at_invoice_date(one_invoice):
    one_invoice["purchase_orders"][0]["currency"] = "CAD"
    one_invoice["invoices"][0]["currency"] = "CAD"
    got, _ = findings({**one_invoice, "remittances": [payment("150.00", ccy="CAD")]})
    assert got == {("UNEXPLAINED_SHORT_PAY", 37.5)}  # 50 CAD x 0.75 (amounts are rounded to cents)


@pytest.mark.parametrize(
    ("field", "value", "problem"),
    [
        ("unit_price", "N/A", "unit price missing, unreadable or not positive"),
        ("po_number", "PO-404", "PO number / ASIN not found in purchase orders"),
        ("invoice_date", "31/12/2026", "invoice date missing or not in a supported format"),
        ("currency", "EUR", "no exchange rate on or before the invoice date"),
    ],
)
def test_unreliable_invoices_are_held_back_not_guessed(one_invoice, field, value, problem):
    one_invoice["invoices"][0][field] = value
    got, result = findings({**one_invoice, "remittances": [payment("150.00")]})
    assert got == set()
    assert problem in set(result.needs_clarification["problem"])


def test_shortage_without_proof_of_delivery_needs_clarification(one_invoice):
    one_invoice["deliveries"] = []
    got, result = findings({**one_invoice, "remittances": [payment("180.00", "SHORTAGE", "20.00")]})
    assert ("DISPUTABLE_SHORTAGE", 20.0) not in got
    assert "shortage deduction but no proof of delivery for this line" in set(result.needs_clarification["problem"])


def test_tolerance_ignores_rounding_noise(one_invoice):
    got, _ = findings({**one_invoice, "remittances": [payment("199.40")]})
    assert got == set()
