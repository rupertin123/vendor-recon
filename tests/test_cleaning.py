import pandas as pd
import pytest

from vendor_recon.cleaning import invoice_match_key, parse_dates, parse_money, snake_case_columns


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("$1,234.50", 1234.50),
        ("1234.5", 1234.5),
        ("(12.00)", -12.0),
        ("-7", -7.0),
        (42, 42.0),
    ],
)
def test_parse_money_accepts_common_export_formats(raw, expected):
    assert parse_money(pd.Series([raw])).iloc[0] == pytest.approx(expected)


@pytest.mark.parametrize("raw", ["N/A", "", None, "1.234,50", "12..5"])
def test_parse_money_refuses_to_guess(raw):
    assert pd.isna(parse_money(pd.Series([raw])).iloc[0])


def test_parse_dates_supports_iso_and_us_but_not_day_first():
    parsed = parse_dates(pd.Series(["2026-03-05", "03/05/2026", "31/12/2026", "soon"]))
    assert parsed.iloc[0] == parsed.iloc[1] == pd.Timestamp("2026-03-05")
    assert parsed.iloc[2:].isna().all()


def test_invoice_match_key_collapses_reference_styles():
    keys = invoice_match_key(pd.Series(["INV-000123", "inv000123", "123", "INVOICE-123", "INV-0"]))
    assert list(keys[:4]) == ["123"] * 4
    assert pd.isna(keys.iloc[4])


def test_snake_case_columns():
    assert list(snake_case_columns(pd.DataFrame(columns=[" Invoice Number ", "POD-Reference"])).columns) == [
        "invoice_number",
        "pod_reference",
    ]
