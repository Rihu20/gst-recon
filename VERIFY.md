# Items to verify

| # | Item | Where | Why unsure | Check against |
|---|------|-------|-----------|---------------|
| 1 | GSTR-2B JSON field names (`data.docdata.b2b[].inv[].inum/dt/val/items[].txval/igst/cgst/sgst/cess`, `itcavl`, `rev`, `cdnr[].nt[].ntnum/typ`) | `data/recon_config.json` → `gstr2b_fields` | Built from the published 2B layout; GSTN occasionally changes keys. Download a real 2B and compare | GST portal GSTR-2B JSON / GSTN API docs |
| 1a | **B2BA** keys: `b2ba[].inv[]` with `oinum`, `oidt` (original) and `inum`, `dt` (revised), `items[]` | `recon_config.json` → `sections.b2ba` | Reconstructed from the 2B layout; confirm with a real file that has amendments | GSTR-2B JSON |
| 1b | **CDNRA** keys: `cdnra[].nt[]` with `ontnum`, `ontdt`, `ntnum`, `typ` | `sections.cdnra` | As above | GSTR-2B JSON |
| 1c | **ISD** keys: `isd[].doclist[]` with `doctyp` (`ISD` / `ISDCN`), `docnum`, `docdt`, `oinvnum`, `oinvdt`, `itcelg`, amounts directly on the document (no `items`) | `sections.isd` | Least certain layout; `itcelg` vs `itcavl` | GSTR-2B JSON |
| 1d | **IMPG** keys: flat `impg[]` with `refdt`, `portcode`, `benum`, `bedt`, `isamd`, `txval`, `igst`, `cess` (no supplier GSTIN) | `sections.impg` | Confirm; IMPGSEZ not yet loaded | GSTR-2B JSON |
| 1d-2 | **How B2BA/CDNRA ITC is claimed in GSTR-3B: differential vs full.** The default `amendment_itc_mode: "differential"` counts amended minus original value (original assumed claimed earlier); `"full"` counts the whole amended value | `recon_config.json` → `amendment_itc_mode`; `ReconResult.itc_heads` | **Confirm with practice** (and GSTN's 3B auto-population of 2B amendments) which treatment your clients follow | GSTR-3B Table 4 instructions; GSTN advisories |
| 1d-3 | Original pre-amendment values in 2B under key `oitms` (same item fields) | `sections.b2ba/cdnra.original_items` | **Invented key name** - I don't know whether 2B carries original values at all; if it doesn't, every amendment shows the "original value not in 2B" warning | GSTR-3B/2B JSON |
| 1e | ISD credit notes and CDNRA credit notes reduce ITC | `Doc.sign` | | Rule 39 CGST Rules |
| 2 | ITC condition: only invoices in 2B are claimable | README, email template | Sec 16(2)(aa) and Rule 36(4) | CGST Act / Rules |
| 3 | "Claimable" = lower of books and 2B per tax head for matched documents | `ReconResult.itc_summary` | A policy choice, not law | Your firm's practice |
| 4 | Default tolerance ₹1 per head, 0 days on dates | `recon_config.json` → `tolerance` | Practice varies | - |
| 5 | Invoice prefixes list | `invoice_prefixes` | Add the ones your suppliers use | - |
| 6 | Credit-note type in 2B (`typ` C/D) | loader | Confirm the key name in the cdnr section | GSTR-2B JSON |
| 7 | Email wording referencing Sec 16(2)(aa) | `data/email_template.txt` | Legal wording should be reviewed | CGST Act |
