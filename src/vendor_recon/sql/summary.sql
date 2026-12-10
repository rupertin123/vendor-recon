-- Recovery summary by finding type and invoice month.
-- Runs in DuckDB directly over the `findings` and `ledger` DataFrames.
WITH claims AS (
    SELECT f.finding,
           strftime(l.invoice_date, '%Y-%m') AS invoice_month,
           f.amount_usd
    FROM findings AS f
    JOIN ledger AS l USING (invoice_number)
)
SELECT finding,
       invoice_month,
       count(*)                 AS invoices,
       round(sum(amount_usd), 2) AS recoverable_usd,
       round(sum(sum(amount_usd)) OVER (PARTITION BY finding ORDER BY invoice_month), 2) AS running_total_usd
FROM claims
GROUP BY finding, invoice_month
ORDER BY finding, invoice_month;
