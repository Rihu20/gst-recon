# Good First Issues

1. **IMPGSEZ and ISDA sections** — add `impgsez` (imports from SEZ, has supplier
   GSTIN) and `isda` (amended ISD) to `recon_config.json` → `sections`, with sample data and tests.

2. **Multi-month books** — let books contain several months; report invoices
   booked in earlier months that appear in this 2B ("late reported").

3. **Hindi email template** — add `data/email_template_hi.txt` and a
   `--lang hi` CLI option.

4. **GSTR-2A support** — 2A JSON has a slightly different layout; add
   `load_gstr2a()`.

5. **Configurable "claimable" rule** — option to claim books value instead of
   the lower of books and 2B, with the difference reported.
