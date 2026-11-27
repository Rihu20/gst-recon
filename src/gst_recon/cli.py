"""``gst-recon --2b gstr2b.json --books purchases.xlsx --out recon.xlsx``"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path
from typing import List, Optional

from . import __version__
from .loaders import load_books, load_gstr2b
from .recon import reconcile
from .report import followup_emails, write_excel_report


def main(argv: Optional[List[str]] = None) -> int:
    p = argparse.ArgumentParser(prog="gst-recon", description="Reconcile GSTR-2B with your purchase register.")
    p.add_argument("--2b", dest="gstr2b", required=True, help="GSTR-2B JSON from the GST portal")
    p.add_argument("--books", required=True, help="Purchase register .xlsx / .csv")
    p.add_argument("--out", default="gst_recon_report.xlsx", help="Excel report path")
    p.add_argument("--emails", help="Folder to write one follow-up email .txt per supplier")
    p.add_argument("--company", default="Our Company", help="Your company name for the emails")
    p.add_argument("--tolerance", type=float, help="Amount tolerance in rupees (default from config)")
    p.add_argument("--sheet", help="Excel sheet of the purchase register")
    p.add_argument("--amendment-itc-mode", choices=["differential", "full"],
                   help="How B2BA/CDNRA count in ITC (default from config: differential)")
    p.add_argument("--version", action="version", version=f"%(prog)s {__version__}")
    a = p.parse_args(argv)
    try:
        g, meta = load_gstr2b(a.gstr2b)
        b = load_books(a.books, sheet=a.sheet)
    except (ValueError, FileNotFoundError, KeyError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2
    res = reconcile(b, g, tolerance=a.tolerance, amendment_itc_mode=a.amendment_itc_mode)
    res.gstin, res.period = meta["gstin"], meta["period"]
    write_excel_report(res, a.out)
    itc = res.itc_summary()
    print(f"Matched {len(res.matched)} | Mismatched {len(res.mismatched)} | "
          f"Only in 2B {len(res.only_in_2b)} | Only in books {len(res.only_in_books)}")
    print(f"ITC as per 2B: {itc['as_per_2b']['total']}  books: {itc['as_per_books']['total']}  "
          f"claimable (matched): {itc['claimable']['total']}  "
          f"amendment impact: {itc['amendment_impact']['total']} ({res._mode(None)} mode)")
    for w in res.amendment_impact()[1]:
        print(f"  warning: {w}")
    print(f"Report written to {a.out}")
    if a.emails:
        folder = Path(a.emails)
        folder.mkdir(parents=True, exist_ok=True)
        mails = followup_emails(res, a.company)
        for gstin, text in mails.items():
            (folder / f"followup_{gstin}.txt").write_text(text, encoding="utf-8")
        print(f"{len(mails)} follow-up email draft(s) written to {folder}")
    return 0


if __name__ == "__main__":  # pragma: no cover
    sys.exit(main())
