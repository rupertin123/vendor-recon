"""Reconcile vendor POs, invoices, proof of delivery and remittances; report recoverable amounts.

vendor-recon demo  --out demo/            # generate synthetic data and reconcile it
vendor-recon run   data/ --as-of 2026-10-01 --out reports/
"""

from __future__ import annotations

import argparse
from datetime import date
from pathlib import Path

from vendor_recon.loading import load_inputs
from vendor_recon.reconcile import Settings, reconcile
from vendor_recon.report import totals_by_type, write_reports
from vendor_recon.synthetic import AS_OF, generate


def _run(data: Path, settings: Settings, out: Path) -> None:
    result = reconcile(load_inputs(data), settings)
    paths = write_reports(result, settings, out)
    print(totals_by_type(result.findings).to_string(index=False))
    print(f"\nTotal recoverable: USD {result.findings['amount_usd'].sum():,.2f}")
    print(f"Needs clarification: {len(result.needs_clarification)} items")
    for kind, path in paths.items():
        print(f"{kind:>5}: {path}")


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(
        prog="vendor-recon", description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    sub = parser.add_subparsers(dest="command", required=True)

    run = sub.add_parser("run", help="reconcile the five input files in a folder")
    run.add_argument("data", type=Path)
    run.add_argument("--as-of", type=date.fromisoformat, default=date.today())
    run.add_argument("--tolerance-usd", type=float, default=1.00)
    run.add_argument("--out", type=Path, default=Path("reports"))

    demo = sub.add_parser("demo", help="generate synthetic data with planted issues and reconcile it")
    demo.add_argument("--out", type=Path, default=Path("demo"))
    demo.add_argument("--seed", type=int, default=7)

    args = parser.parse_args(argv)
    if args.command == "run":
        _run(args.data, Settings(as_of=args.as_of, tolerance_usd=args.tolerance_usd), args.out)
    else:
        data = generate(args.out / "data", seed=args.seed)
        _run(data, Settings(as_of=AS_OF), args.out / "reports")


if __name__ == "__main__":
    main()
