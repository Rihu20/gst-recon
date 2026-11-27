# Changelog

All notable changes to this project are documented here. Format follows
[Keep a Changelog](https://keepachangelog.com/en/1.1.0/); versions follow
[SemVer](https://semver.org/).

## [Unreleased]

### Fixed
- B2BA / CDNRA ITC double counting: amended documents now count amended minus
  original value (`amendment_itc_mode: "differential"`, the default). If the 2B entry
  has no original values, the full value is used with the warning "original value not
  in 2B - confirm differential ITC manually". `"full"` keeps the old behaviour.

### Added
- Original reference on amended documents: `extra["original_number"]`,
  `["original_date"]`, `["original_values"]` (field names in `recon_config.json`,
  original items key `oitms`).
- `itc_summary()["amendment_impact"]`, `amendment_impact()`, `itc_warnings()`,
  `itc_heads()`; `mode` argument on `itc_summary` / `itc_by_section`;
  `reconcile(..., amendment_itc_mode=)` and CLI `--amendment-itc-mode`.
- Excel Summary shows the mode, the Amendment Impact line and the warnings.

### Added
- GSTR-2B sections B2BA, CDNRA (original numbers kept in `extra`), ISD (ISD invoices
  and ISD credit notes, doc types `ISD`/`ISDC`) and IMPG (bills of entry, doc type `IMPG`).
  All field names and section layouts are in `recon_config.json`.
- `Doc.section`; `ReconResult.itc_by_section()`.
- Excel report: "ITC by GSTR-2B section" table on Summary; `2B Section` and
  `Original Inv No (amendment)` columns on Matched / Mismatched / Only in 2B.
- Books document types `ISD`, `ISD Credit Note`, `Bill of Entry` / `Import`.
- Sample data for the new sections in `examples/`.

## [0.1.0] - 2026-11-27

### Added
- GSTR-2B JSON loader (B2B, CDNR) and purchase register loader (CSV/Excel, custom columns).
- Five-pass matching: exact, normalised, fuzzy, amount, same-PAN.
- Mismatch reasons, ITC summary, supplier-wise pending list.
- Excel report and follow-up email drafts from a template.
- `gst-recon` CLI.
