"""Excel report and supplier follow-up emails."""

from __future__ import annotations

from decimal import Decimal
from importlib import resources
from pathlib import Path
from typing import Any, Dict, List, Optional, Union

from .loaders import Doc
from .recon import Pair, ReconResult

DOC_COLS = ["Supplier GSTIN", "Supplier Name", "Type", "Invoice No", "Invoice Date", "Taxable",
            "IGST", "CGST", "SGST", "Cess", "Total Tax"]


def _doc_cells(d: Doc) -> List[Any]:
    return [d.supplier_gstin, d.supplier_name, d.doc_type, d.invoice_no, d.invoice_date,
            float(d.taxable), float(d.igst), float(d.cgst), float(d.sgst), float(d.cess), float(d.total_tax)]


def _pair_rows(pairs: List[Pair]) -> List[List[Any]]:
    rows = []
    for p in pairs:
        b, g = p.books, p.gstr2b
        rows.append([b.supplier_gstin, b.supplier_name or g.supplier_name, b.doc_type, b.invoice_no, g.invoice_no,
                     b.invoice_date, g.invoice_date, float(b.taxable), float(g.taxable), float(b.total_tax),
                     float(g.total_tax), p.match_type, "; ".join(p.reasons), g.section.upper(),
                     g.extra.get("original_number", "")])
    return rows


PAIR_COLS = ["Supplier GSTIN", "Supplier Name", "Type", "Books Inv No", "2B Inv No", "Books Date", "2B Date",
             "Books Taxable", "2B Taxable", "Books Tax", "2B Tax", "Match Type", "Reason", "2B Section",
             "Original Inv No (amendment)"]


def write_excel_report(result: ReconResult, path: Union[str, Path]) -> Path:
    """Sheets: Summary, Matched, Mismatched, Only in 2B, Only in Books, Supplier Pending."""
    from openpyxl import Workbook
    from openpyxl.styles import Font

    wb = Workbook()
    ws = wb.active
    ws.title = "Summary"
    ws.append(["GST Reconciliation", result.gstin, result.period])
    ws.append([])
    ws.append(["Bucket", "Documents"])
    for name, n in [("Matched", len(result.matched)), ("Mismatched", len(result.mismatched)),
                    ("Only in GSTR-2B", len(result.only_in_2b)), ("Only in Books", len(result.only_in_books))]:
        ws.append([name, n])
    ws.append([])
    ws.append(["ITC summary", "IGST", "CGST", "SGST", "Cess", "Total"])
    for key, v in result.itc_summary().items():
        ws.append([key.replace("_", " ").title(), *[float(v[h]) for h in ("igst", "cgst", "sgst", "cess", "total")]])
    bold_rows = [1, 3, 9]
    ws.append([f"Amended documents (B2BA/CDNRA) counted in '{result._mode(None)}' mode; "
               "'Amendment Impact' = amended minus original value"])
    for w in result.amendment_impact()[1]:
        ws.append([f"WARNING: {w}"])
    ws.append([])
    bold_rows.append(ws.max_row + 1)
    ws.append(["ITC by GSTR-2B section", "Documents", "Matched", "Only in 2B", "IGST", "CGST", "SGST", "Cess",
               "Total available", "Not available"])
    for sec, v in result.itc_by_section().items():
        a = v["available"]
        ws.append([f"{sec.upper()} - {v['label']}", v["documents"], v["matched_documents"],
                   v["only_in_2b_documents"], *[float(a[h]) for h in ("igst", "cgst", "sgst", "cess", "total")],
                   float(v["not_available"]["total"])])
    for r in bold_rows:
        for c in ws[r]:
            c.font = Font(bold=True)

    def sheet(title: str, headers: List[str], rows: List[List[Any]]) -> None:
        s = wb.create_sheet(title)
        s.append(headers)
        for c in s[1]:
            c.font = Font(bold=True)
        for r in rows:
            s.append(r)
        for i in range(1, len(headers) + 1):
            s.column_dimensions[s.cell(1, i).column_letter].width = 16

    sheet("Matched", PAIR_COLS, _pair_rows(result.matched))
    sheet("Mismatched", PAIR_COLS, _pair_rows(result.mismatched))
    sheet("Only in 2B", DOC_COLS + ["ITC Available", "2B Section", "Original Inv No (amendment)"],
          [_doc_cells(d) + ["Y" if d.itc_available else "N", d.section.upper(), d.extra.get("original_number", "")]
           for d in result.only_in_2b])
    sheet("Only in Books", DOC_COLS + ["Books Row"], [_doc_cells(d) + [d.row] for d in result.only_in_books])
    pending_rows = []
    for s in result.supplier_pending():
        for doc in s["documents"]:
            pending_rows.append([s["supplier_gstin"], s["supplier_name"], doc["invoice_no"], doc["invoice_date"],
                                 float(doc["taxable"]), float(doc["tax"]), doc["reason"]])
    sheet("Supplier Pending", ["Supplier GSTIN", "Supplier Name", "Invoice No", "Invoice Date", "Taxable",
                               "Tax", "Reason"], pending_rows)
    out = Path(path)
    wb.save(out)
    return out


def _template() -> str:
    return resources.files("gst_recon").joinpath("data").joinpath("email_template.txt").read_text(encoding="utf-8")


def followup_emails(result: ReconResult, company: str, period: Optional[str] = None,
                    template: Optional[str] = None) -> Dict[str, str]:
    """Return ``{supplier_gstin: email_text}`` for every supplier with pending documents.

    ``template`` may use ``{company} {period} {supplier_name} {supplier_gstin}
    {invoice_lines} {total_tax}``.
    """
    tpl = template or _template()
    emails = {}
    for s in result.supplier_pending():
        lines = []
        for d in s["documents"]:
            dt = d["invoice_date"].strftime("%d-%m-%Y") if d["invoice_date"] else "-"
            lines.append(f"  - Invoice {d['invoice_no']} dated {dt}: taxable Rs {d['taxable']}, "
                         f"GST Rs {d['tax']} ({d['reason']})")
        emails[s["supplier_gstin"]] = tpl.format(
            company=company, period=period or result.period or "the period",
            supplier_name=s["supplier_name"] or s["supplier_gstin"], supplier_gstin=s["supplier_gstin"],
            invoice_lines="\n".join(lines), total_tax=Decimal(s["tax"]).quantize(Decimal("0.01")),
        )
    return emails
