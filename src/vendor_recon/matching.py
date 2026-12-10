"""Match remittance lines to invoices even when the reference is written differently."""

from __future__ import annotations

import pandas as pd

from vendor_recon.cleaning import invoice_match_key

EXACT, NORMALIZED, AMBIGUOUS, UNMATCHED = "exact", "normalized", "ambiguous", "unmatched"


def match_remittances(remittances: pd.DataFrame, invoice_numbers: pd.Series) -> pd.DataFrame:
    """Add `invoice_number` and `match_status` to every remittance line.

    1. exact      - the reference is literally an invoice number;
    2. normalized - the reference and exactly one invoice share the same match key;
    3. ambiguous  - several invoices share the key (never guessed: needs a human;
                    `candidates` lists them so they can be held back);
    4. unmatched  - no invoice has that key.
    """
    invoices = pd.DataFrame({"invoice_number": invoice_numbers.dropna().unique()})
    invoices["key"] = invoice_match_key(invoices["invoice_number"])
    candidates = invoices.groupby("key")["invoice_number"].agg(list)
    known = set(invoices["invoice_number"])

    def resolve(reference: object) -> tuple[object, str, list[str]]:
        if pd.isna(reference):
            return pd.NA, UNMATCHED, []
        if reference in known:
            return reference, EXACT, [reference]
        key = invoice_match_key(pd.Series([reference])).iloc[0]
        options = candidates.get(key, []) if not pd.isna(key) else []
        if len(options) == 1:
            return options[0], NORMALIZED, options
        return pd.NA, (AMBIGUOUS if options else UNMATCHED), options

    resolved = remittances["invoice_reference"].map(resolve)
    return remittances.assign(
        invoice_number=resolved.str[0].astype("string"),
        match_status=resolved.str[1],
        candidates=resolved.str[2],
    )
