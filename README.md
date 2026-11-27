# gst-recon

> Reconcile your **GSTR-2B JSON** with your **purchase register** in seconds — smart invoice-number matching (prefixes, slashes, leading zeros, FY suffixes, typos), reasons for every mismatch, ITC summary, supplier-wise pending list, Excel report, and ready-to-send follow-up emails.

[![CI](https://github.com/Rihu20/gst-recon/actions/workflows/ci.yml/badge.svg)](https://github.com/Rihu20/gst-recon/actions)
![Python](https://img.shields.io/badge/python-3.9%2B-blue) ![License: MIT](https://img.shields.io/badge/license-MIT-green)

| Output bucket | Meaning |
|---------------|---------|
| **Matched** | Same supplier + invoice (exactly or after normalising the number) and amounts within tolerance |
| **Mismatched** | Paired, but with a reason: taxable/tax difference, date, IGST vs CGST/SGST, number differs, wrong GSTIN (same PAN), fuzzy number match to confirm, ITC not available in 2B |
| **Only in 2B** | Supplier reported it, you have not booked it |
| **Only in books** | You booked it, supplier has not reported it → ITC at risk (Sec 16(2)(aa)) |

**GSTR-2B sections read:** B2B, B2BA (amended invoices, original number kept),
CDNR, CDNRA (amended notes), ISD (ISD invoices and ISD credit notes) and IMPG
(bills of entry for imported goods). Every section appears in the Excel report
(`2B Section` column, "ITC by GSTR-2B section" table) and in
`ReconResult.itc_by_section()`. In your purchase register, use document types
`ISD`, `ISD Credit Note` and `Bill of Entry` (GSTIN may be blank for imports).

## Install

```bash
pip install gst-recon
```

## Usage

### 1. Command line

```bash
gst-recon --2b 27AAACR5055K1Z7_042025_GSTR2B.json --books purchases.xlsx \
          --out recon_apr25.xlsx --emails followups/ --company "Rao & Co"
```

### 2. Python

```python
from gst_recon import load_gstr2b, load_books, reconcile

g2b, meta = load_gstr2b("gstr2b.json")
books = load_books("purchases.xlsx")
res = reconcile(books, g2b)                 # tolerance ₹1 per head by default
print(len(res.matched), len(res.mismatched), len(res.only_in_2b), len(res.only_in_books))
for p in res.mismatched:
    print(p.books.invoice_no, "|", "; ".join(p.reasons))
```

### 3. ITC summary

```python
itc = res.itc_summary()
itc["as_per_2b"]["total"], itc["as_per_books"]["total"], itc["claimable"]["total"]
itc["only_in_books"]          # ITC you cannot claim yet, per head
```

### 3a. Amended documents (B2BA / CDNRA): `amendment_itc_mode`

An amended invoice or note in this month's 2B usually replaces one whose ITC you
already claimed in an earlier period. Counting its full value again would double count.

| Mode | How B2BA/CDNRA count in the ITC buckets |
|------|------------------------------------------|
| `"differential"` (default) | Amended value **minus original value** per tax head, using the original values in the 2B entry (`oitms`, configurable). If the entry has no original values, the full amended value is used and a warning says *"original value not in 2B - confirm differential ITC manually"*. |
| `"full"` | Full amended value (use when the original was **not** claimed earlier). |

Both modes add an **"Amendment impact"** line (amended minus original value per head)
to `itc_summary()` and to the Excel Summary sheet.

```python
res = reconcile(books, g2b)                                # differential (config default)
res.itc_summary()["amendment_impact"]                      # per head + total
res.itc_warnings()                                         # amendments without original values
res = reconcile(books, g2b, amendment_itc_mode="full")     # or --amendment-itc-mode full
```

The default mode is set in `recon_config.json` → `amendment_itc_mode`.

### 4. Supplier follow-up

```python
from gst_recon import followup_emails

for s in res.supplier_pending():
    print(s["supplier_name"], s["count"], s["tax"])
emails = followup_emails(res, company="Rao & Co", period="April 2025")
print(emails["33AAACT2727Q1Z3"])
```

### 5. Excel report

```python
from gst_recon import write_excel_report
write_excel_report(res, "recon.xlsx")   # Summary, Matched, Mismatched, Only in 2B, Only in Books, Supplier Pending
```

### 6. Your own column names and tolerances

```python
books = load_books("tally_purchase.xlsx", columns={"invoice_no": "Supplier Invoice No.", "taxable": "Value"})
res = reconcile(books, g2b, tolerance=10, date_days=2, fuzzy_threshold=0.9)
```

### 7. See how invoice numbers are normalised

```python
from gst_recon import normalize_invoice_no
normalize_invoice_no("INV/0012/24-25")    # '12'
normalize_invoice_no("GST-2024-25/045")   # '45'
```

## Matching passes

1. **Exact** number (case-insensitive) for the same GSTIN and document type
2. **Normalised** number: separators removed, prefixes (`INV`, `BILL`, `TAX`, … from config) dropped,
   FY tags (`24-25`, `2024-25`) removed only if the years are consecutive, leading zeros removed
3. **Fuzzy** (`difflib` similarity ≥ 0.85 or same digits) → reported as *Mismatched – please confirm*
4. **Amount**: same GSTIN, date and amounts but different number → *Mismatched*
5. **PAN**: same number and amounts, GSTIN differs but PAN is the same → *Mismatched* (wrong registration booked)

All tolerances, prefixes and GSTR-2B field names are in
`src/gst_recon/data/recon_config.json`. Try the sample files in `examples/`.

## हिंदी सारांश

`gst-recon` आपके GSTR-2B (JSON) और खरीद रजिस्टर का मिलान करता है। इनवॉइस नंबर में
prefix, स्लैश, शुरू के ज़ीरो या FY (24-25) का फ़र्क हो तब भी मिलान कर लेता है।
मैच, मिसमैच (कारण सहित), सिर्फ़ 2B में, सिर्फ़ किताबों में — चारों लिस्ट, ITC सारांश,
सप्लायर-वार बकाया लिस्ट, Excel रिपोर्ट और सप्लायर को भेजने के लिए ईमेल का टेक्स्ट देता है।

## Contributing

See [CONTRIBUTING.md](CONTRIBUTING.md) and [GOOD_FIRST_ISSUES.md](GOOD_FIRST_ISSUES.md).
Use dummy GSTINs only.

## License

MIT © Himanshu Dhyani
