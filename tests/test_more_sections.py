from datetime import date
from decimal import Decimal as Dec
from pathlib import Path

import pytest

from gst_recon import load_books, load_gstr2b, reconcile, write_excel_report
from gst_recon.loaders import config

EX = Path(__file__).resolve().parents[1] / "examples"


@pytest.fixture(scope="module")
def docs():
    g, _ = load_gstr2b(EX / "sample_gstr2b.json")
    return {d.invoice_no: d for d in g}


@pytest.fixture(scope="module")
def result():
    g, meta = load_gstr2b(EX / "sample_gstr2b.json")
    return reconcile(load_books(EX / "sample_purchases.csv"), g)


def test_field_names_live_in_config():
    sections = config()["gstr2b_fields"]["sections"]
    assert set(sections) == {"b2b", "b2ba", "cdnr", "cdnra", "isd", "impg"}
    assert sections["b2ba"]["original_number"] == "oinum" and sections["isd"]["list"] == "doclist"
    assert sections["impg"]["layout"] == "flat" and sections["impg"]["number"] == ["benum"]


def test_b2ba_amended_invoice(docs):
    d = docs["B-88A"]
    assert d.section == "b2ba" and d.doc_type == "INV"
    assert d.extra["original_number"] == "B-88" and d.extra["original_date"] == date(2025, 3, 28)
    assert (d.cgst, d.sgst) == (Dec("450"), Dec("450"))


def test_cdnra_amended_note(docs):
    d = docs["CN-0A"]
    assert d.section == "cdnra" and d.doc_type == "C" and d.sign == -1
    assert d.extra["original_number"] == "CN-0" and d.igst == Dec("90")


def test_isd_documents(docs):
    inv, cn = docs["ISD-1"], docs["ISDCN-1"]
    assert inv.section == cn.section == "isd"
    assert inv.doc_type == "ISD" and inv.sign == 1 and inv.igst == Dec("1000")
    assert cn.doc_type == "ISDC" and cn.sign == -1 and cn.cgst == Dec("100")
    assert inv.supplier_name == "Head Office (ISD)" and cn.extra["oinvnum"] == "ISD-0"


def test_impg_bill_of_entry(docs):
    d = docs["1234567"]
    assert d.section == "impg" and d.doc_type == "IMPG" and d.supplier_gstin == ""
    assert d.invoice_date == date(2025, 4, 5) and d.taxable == Dec("100000") and d.igst == Dec("18000")
    assert d.extra["portcode"] == "INNSA1" and d.supplier_name.startswith("Customs")


def test_books_doc_types(tmp_path):
    p = tmp_path / "b.csv"
    p.write_text("GSTIN,Invoice No,Invoice Date,Taxable Value,Document Type\n"
                 "X,1,01-04-2025,1,ISD\nX,2,01-04-2025,1,ISD Credit Note\n,3,01-04-2025,1,BOE\n,4,01-04-2025,1,Import\n",
                 encoding="utf-8")
    assert [d.doc_type for d in load_books(p)] == ["ISD", "ISDC", "IMPG", "IMPG"]


def test_new_sections_reconcile(result):
    matched = {p.gstr2b.invoice_no: p for p in result.matched}
    assert {"B-88A", "ISD-1", "1234567"} <= set(matched)
    assert matched["1234567"].match_type == "exact"
    assert {d.invoice_no for d in result.only_in_2b} >= {"CN-0A", "ISDCN-1"}


def test_itc_by_section(result):
    s = result.itc_by_section()
    assert set(s) == {"b2b", "b2ba", "cdnr", "cdnra", "isd", "impg"}
    assert s["impg"]["available"]["igst"] == Dec("18000") and s["impg"]["matched_documents"] == 1
    assert s["isd"]["documents"] == 2 and s["isd"]["available"]["total"] == Dec("800")  # 1000 - 200
    assert s["cdnra"]["available"]["total"] == Dec("-18")  # differential: -(90 - 72) and s["cdnra"]["only_in_2b_documents"] == 1
    assert s["b2b"]["not_available"]["total"] == Dec("180")  # B-99 itcavl N
    total = sum(v["available"]["total"] for v in s.values())
    assert total == result.itc_summary()["as_per_2b"]["total"]


def test_report_shows_sections(result, tmp_path):
    from openpyxl import load_workbook

    wb = load_workbook(write_excel_report(result, tmp_path / "r.xlsx"))
    summary = [[c for c in row] for row in wb["Summary"].iter_rows(values_only=True)]
    labels = [r[0] for r in summary if r and r[0]]
    assert "ITC by GSTR-2B section" in labels
    assert any(str(l).startswith("IMPG") for l in labels) and any(str(l).startswith("B2BA") for l in labels)
    only = wb["Only in 2B"]
    header = [c.value for c in only[1]]
    sec_col = header.index("2B Section")
    sections = {row[sec_col] for row in only.iter_rows(min_row=2, values_only=True)}
    assert sections == {"B2B", "CDNRA", "ISD"}
    orig = header.index("Original Inv No (amendment)")
    assert "CN-0" in {row[orig] for row in only.iter_rows(min_row=2, values_only=True)}
    matched_header = [c.value for c in wb["Matched"][1]]
    assert "2B Section" in matched_header


def test_missing_sections_are_fine():
    docs, _ = load_gstr2b({"data": {"docdata": {"impg": [{"benum": "9", "bedt": "01-04-2025", "txval": 10, "igst": 1}]}}})
    assert len(docs) == 1 and docs[0].section == "impg"
    assert load_gstr2b({"data": {"docdata": {}}})[0] == []
