"""The full pipeline must recover exactly the discrepancies planted in the synthetic data."""

import pandas as pd
import pytest

from vendor_recon.loading import load_inputs
from vendor_recon.reconcile import Settings, reconcile
from vendor_recon.report import write_reports
from vendor_recon.synthetic import AS_OF, generate


@pytest.fixture(scope="module")
def run(tmp_path_factory):
    folder = generate(tmp_path_factory.mktemp("data"), seed=11, n_invoices=120)
    settings = Settings(as_of=AS_OF)
    result = reconcile(load_inputs(folder), settings)
    return folder, settings, result


def test_every_planted_discrepancy_is_found_and_nothing_else(run):
    folder, _, result = run
    expected = pd.read_csv(folder / "expected_findings.csv")
    got = result.findings.merge(
        expected, on=["invoice_number", "finding"], how="outer", suffixes=("", "_expected"), indicator=True
    )
    assert (got["_merge"] == "both").all(), got[got["_merge"] != "both"]
    assert (got["amount_usd"] - got["amount_usd_expected"]).abs().max() <= 0.02


def test_planted_data_problems_are_escalated(run):
    folder, _, result = run
    expected = pd.read_csv(folder / "expected_clarifications.csv", dtype=str)
    got = result.needs_clarification[["invoice_number", "problem"]].astype(object)
    as_set = lambda df: {(None if pd.isna(i) else i, p) for i, p in df.to_numpy()}  # noqa: E731
    assert as_set(got) == as_set(expected)


def test_every_finding_cites_its_source_rows(run):
    _, _, result = run
    assert result.findings["sources"].str.contains(r"\.(?:csv|xlsx|parquet):\d+").all()


def test_shortage_disputes_cite_the_proof_of_delivery(run):
    _, _, result = run
    shortages = result.findings[result.findings["finding"] == "DISPUTABLE_SHORTAGE"]
    assert not shortages.empty
    assert shortages["sources"].str.contains("deliveries.parquet:").all()


def test_reports_are_written(run, tmp_path):
    _, settings, result = run
    paths = write_reports(result, settings, tmp_path)
    sheets = pd.ExcelFile(paths["excel"]).sheet_names
    assert sheets == ["Summary", "Findings", "Needs clarification", "By month", "Invoice ledger"]
    assert paths["pdf"].read_bytes().startswith(b"%PDF")
    assert len(pd.read_csv(paths["csv"])) == len(result.findings)
