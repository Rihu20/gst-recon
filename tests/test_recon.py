from datetime import date
from decimal import Decimal as Dec
from pathlib import Path

import pytest

from gst_recon import (
    Doc,
    followup_emails,
    load_books,
    load_gstr2b,
    normalize_invoice_no,
    reconcile,
    write_excel_report,
)
from gst_recon.cli import main

EX = Path(__file__).resolve().parents[1] / "examples"
A, B, C, D = "29AAPFU0939F1ZR", "27AABCS1234C1ZX", "07AABCE1234F1Z7", "33AAACT2727Q1Z3"


@pytest.fixture(scope="module")
def result():
    g, meta = load_gstr2b(EX / "sample_gstr2b.json")
    b = load_books(EX / "sample_purchases.csv")
    res = reconcile(b, g)
    res.gstin, res.period = meta["gstin"], meta["period"]
    return res


def by_no(pairs):
    return {p.books.invoice_no: p for p in pairs}


# ----------------------------------------------------------- normalisation
@pytest.mark.parametrize(
    "raw,expected",
    [
        ("INV/001/24-25", "1"),
        ("INV-0012", "12"),
        ("inv 12", "12"),
        ("GST-2024-25/045", "45"),
        ("B-046", "B46"),
        ("CN/01", "CN1"),
        ("TAX INVOICE 7", "7"),
        ("2024-25/INV/9", "9"),
        ("A/0010/B", "A10B"),
        ("INV-12-13", "1213"),  # 12-13 is consecutive so treated as FY? no: digits must remain
        ("SO-12-14", "SO1214"),  # not consecutive years -> kept
        ("", ""),
    ],
)
def test_normalize(raw, expected):
    assert normalize_invoice_no(raw) == expected


def test_normalize_custom_prefixes_and_no_fy():
    assert normalize_invoice_no("XYZ-5", prefixes=["XYZ"]) == "5"
    assert normalize_invoice_no("INV/1/24-25", strip_fy=False) == "12425"


# -------------------------------------------------------------- loading
def test_load_gstr2b(result):
    g, meta = load_gstr2b(EX / "sample_gstr2b.json")
    assert meta == {"gstin": "27AAACR5055K1Z7", "period": "042025"}
    assert len(g) == 15  # 10 B2B/CDNR + B2BA + CDNRA + 2 ISD + IMPG
    cn = next(d for d in g if d.invoice_no == "CN-1")
    assert cn.doc_type == "C" and cn.igst == Dec("180") and cn.sign == -1
    assert next(d for d in g if d.invoice_no == "B-99").itc_available is False


def test_load_books_bad_files(tmp_path):
    p = tmp_path / "x.csv"
    p.write_text("Foo,Bar\n1,2\n", encoding="utf-8")
    with pytest.raises(ValueError, match="missing columns"):
        load_books(p)
    p.write_text("GSTIN,Invoice No,Invoice Date,Taxable Value\nX,1,99-99-2025,100\n", encoding="utf-8")
    with pytest.raises(ValueError, match="Row 2"):
        load_books(p)
    with pytest.raises(ValueError):
        load_books(tmp_path / "x.pdf")


def test_load_books_excel_custom_columns(tmp_path):
    from openpyxl import Workbook

    wb = Workbook()
    ws = wb.active
    ws.append(["Vendor GSTIN", "Ref", "Dt", "Value", "IGST"])
    ws.append([A, 101.0, date(2025, 4, 2), 100.0, 18.0])
    p = tmp_path / "b.xlsx"
    wb.save(p)
    docs = load_books(p, columns={"supplier_gstin": "Vendor GSTIN", "invoice_no": "Ref", "invoice_date": "Dt",
                                  "taxable": "Value"})
    assert docs[0].invoice_no == "101" and docs[0].igst == Dec("18")


# ------------------------------------------------------------ reconcile
def test_bucket_counts(result):
    assert len(result.matched) == 7  # 4 + B2BA, ISD, IMPG
    assert len(result.mismatched) == 5
    assert [d.invoice_no for d in result.only_in_2b] == ["TN-55", "CN-0A", "ISDCN-1"]
    assert [d.invoice_no for d in result.only_in_books] == ["TN-60"]


def test_match_types(result):
    m = by_no(result.matched)
    assert m["1"].match_type == "normalised"
    assert m["B-45"].match_type == "exact"
    assert m["B-46"].match_type == "normalised"
    assert m["CN/01"].match_type == "normalised"


def test_mismatch_reasons(result):
    mm = by_no(result.mismatched)
    assert "Taxable value differs" in mm["INV-002"].reasons[0]
    assert mm["INV-002"].differences["taxable"] == Dec("1000")
    assert mm["ABC789-R"].match_type == "fuzzy"
    assert mm["X-1"].match_type == "amount" and "Invoice number differs" in mm["X-1"].reasons[0]
    assert mm["INV-009"].match_type == "pan" and "GSTIN differs" in mm["INV-009"].reasons[0]
    assert any("ITC not available" in r for r in mm["B-99"].reasons)


def test_fuzzy_match_is_flagged_for_review(result):
    # fuzzy pairs always carry a reason so a human confirms them
    p = by_no(result.mismatched)["ABC789-R"]
    assert any("fuzzy" in r.lower() for r in p.reasons)


def test_tolerance():
    g = [Doc("2B", A, "1", date(2025, 4, 1), taxable=Dec("100"), igst=Dec("18"))]
    b = [Doc("BOOKS", A, "1", date(2025, 4, 1), taxable=Dec("100.80"), igst=Dec("18.40"))]
    assert len(reconcile(b, g).matched) == 1
    assert len(reconcile(b, g, tolerance=0.5).mismatched) == 1


def test_date_mismatch_and_tax_type():
    g = [Doc("2B", A, "1", date(2025, 4, 1), taxable=Dec("100"), igst=Dec("18"))]
    b = [Doc("BOOKS", A, "1", date(2025, 4, 3), taxable=Dec("100"), cgst=Dec("9"), sgst=Dec("9"))]
    r = reconcile(b, g).mismatched[0].reasons
    assert any("Date differs" in x for x in r) and any("Tax type differs" in x for x in r)
    assert reconcile(b, g, date_days=5).mismatched[0].reasons[0].startswith("IGST")


def test_duplicate_identical_rows_are_separate():
    g = [Doc("2B", A, "1", date(2025, 4, 1), taxable=Dec("100"))]
    b = [Doc("BOOKS", A, "1", date(2025, 4, 1), taxable=Dec("100")) for _ in range(2)]
    res = reconcile(b, g)
    assert len(res.matched) == 1 and len(res.only_in_books) == 1


def test_empty_inputs():
    res = reconcile([], [])
    assert res.matched == [] and res.itc_summary()["as_per_2b"]["total"] == 0


# ---------------------------------------------------------- ITC & pending
def test_itc_summary(result):
    itc = result.itc_summary()
    # 2B ITC available: 1800+1620+360+900+50+3600+900+150 - 180 (CN) = 9200 ; B-99 (180) not available
    # + B2BA 900 (no original values -> full, with warning) - CDNRA differential (90 - 72 = 18)
    # + ISD 1000 - ISDCN 200 + IMPG 18000 = 28882   (full mode: 28810)
    assert itc["as_per_2b"]["total"] == Dec("28882")
    assert result.itc_summary(mode="full")["as_per_2b"]["total"] == Dec("28810")
    assert itc["itc_not_available_in_2b"]["total"] == Dec("180")
    assert itc["only_in_2b"]["igst"] == Dec("132")  # TN-55 150 - CDNRA differential 18
    assert itc["only_in_books"]["igst"] == Dec("200")
    # matched: 1 (1800) + B-45 (900) + B-46 (50) - CN (180) + B-88A (900) + ISD-1 (1000) + IMPG (18000)
    assert itc["claimable"]["total"] == Dec("22470")


def test_supplier_pending(result):
    pend = {s["supplier_gstin"]: s for s in result.supplier_pending()}
    assert pend[D]["count"] == 1 and pend[D]["documents"][0]["reason"] == "Not in GSTR-2B"
    assert pend[A]["count"] == 1  # INV-002 mismatch
    assert "27AAPFU0939F1ZV" in pend  # wrong-GSTIN booking


def test_emails(result):
    mails = followup_emails(result, "Rao & Co")
    assert set(mails) == {s["supplier_gstin"] for s in result.supplier_pending()}
    text = mails[D]
    assert "Chennai Textiles" in text and "TN-60" in text and "Rao & Co" in text and "042025" in text
    custom = followup_emails(result, "X", template="{supplier_gstin}:{total_tax}")
    assert custom[D] == f"{D}:200.00"


def test_excel_report(result, tmp_path):
    from openpyxl import load_workbook

    out = write_excel_report(result, tmp_path / "r.xlsx")
    wb = load_workbook(out)
    assert wb.sheetnames == ["Summary", "Matched", "Mismatched", "Only in 2B", "Only in Books", "Supplier Pending"]
    assert wb["Mismatched"].max_row == 6
    assert wb["Only in 2B"]["D2"].value == "TN-55"


def test_cli(tmp_path, capsys):
    out, mails = tmp_path / "r.xlsx", tmp_path / "mails"
    code = main(["--2b", str(EX / "sample_gstr2b.json"), "--books", str(EX / "sample_purchases.csv"),
                 "--out", str(out), "--emails", str(mails), "--company", "Demo"])
    assert code == 0 and out.exists()
    assert len(list(mails.glob("*.txt"))) == len(_pending_gstins())
    assert "Matched 7" in capsys.readouterr().out
    assert main(["--2b", str(tmp_path / "nope.json"), "--books", str(EX / "sample_purchases.csv")]) == 2


def _pending_gstins():
    g, _ = load_gstr2b(EX / "sample_gstr2b.json")
    return {s["supplier_gstin"] for s in reconcile(load_books(EX / "sample_purchases.csv"), g).supplier_pending()}
