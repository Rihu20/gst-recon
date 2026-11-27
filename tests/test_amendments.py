from datetime import date
from decimal import Decimal as Dec
from pathlib import Path

import pytest

from gst_recon import Doc, load_books, load_gstr2b, reconcile, write_excel_report
from gst_recon.cli import main
from gst_recon.loaders import config
from gst_recon.recon import MISSING_ORIGINAL, is_amendment

EX = Path(__file__).resolve().parents[1] / "examples"
A = "29AAPFU0939F1ZR"


@pytest.fixture(scope="module")
def result():
    g, _ = load_gstr2b(EX / "sample_gstr2b.json")
    return reconcile(load_books(EX / "sample_purchases.csv"), g)


def two_b(**amend):
    """A one-document 2B with an amended B2BA invoice; ``amend`` adds keys to the entry."""
    inv = {"oinum": "X-1", "oidt": "10-03-2025", "inum": "X-1A", "dt": "10-03-2025", "val": 1180, "itcavl": "Y",
           "items": [{"txval": 1000, "igst": 180, "cgst": 0, "sgst": 0, "cess": 0}]}
    inv.update(amend)
    return load_gstr2b({"data": {"docdata": {"b2ba": [{"ctin": A, "trdnm": "S", "inv": [inv]}]}}})[0]


ORIGINAL = {"oitms": [{"txval": 900, "igst": 162, "cgst": 0, "sgst": 0, "cess": 0}]}


def test_config_has_mode_and_original_field_names():
    cfg = config()
    assert cfg["amendment_itc_mode"] == "differential"
    for sec in ("b2ba", "cdnra"):
        spec = cfg["gstr2b_fields"]["sections"][sec]
        assert spec["original_number"] and spec["original_date"] and spec["original_items"] == "oitms"


def test_original_reference_on_amended_docs():
    d = two_b(**ORIGINAL)[0]
    assert is_amendment(d)
    assert d.extra["original_number"] == "X-1" and d.extra["original_date"] == date(2025, 3, 10)
    assert d.extra["original_values"]["igst"] == Dec("162") and d.extra["original_values"]["taxable"] == Dec("900")
    assert two_b()[0].extra["original_values"] is None
    plain = Doc("2B", A, "1", date(2025, 4, 1), section="b2b")
    assert not is_amendment(plain)


def test_differential_with_original_values():
    res = reconcile([], two_b(**ORIGINAL))
    itc = res.itc_summary()
    assert itc["as_per_2b"]["igst"] == Dec("18")  # 180 - 162
    assert itc["amendment_impact"]["igst"] == Dec("18") and itc["amendment_impact"]["total"] == Dec("18")
    assert res.itc_warnings() == [] and res.amendment_impact()[1] == []


def test_full_mode_counts_full_amended_value():
    res = reconcile([], two_b(**ORIGINAL), amendment_itc_mode="full")
    itc = res.itc_summary()
    assert itc["as_per_2b"]["igst"] == Dec("180")
    assert itc["amendment_impact"]["igst"] == Dec("18")  # impact line is the same in both modes
    assert res.itc_summary(mode="differential")["as_per_2b"]["igst"] == Dec("18")


def test_missing_original_values_warn_and_use_full_value():
    res = reconcile([], two_b())
    itc = res.itc_summary()
    assert itc["as_per_2b"]["igst"] == Dec("180") and itc["amendment_impact"]["igst"] == Dec("180")
    warns = res.itc_warnings()
    assert len(warns) == 1 and MISSING_ORIGINAL in warns[0] and "X-1A" in warns[0] and "X-1" in warns[0]
    assert MISSING_ORIGINAL == "original value not in 2B - confirm differential ITC manually"
    assert reconcile([], two_b(), amendment_itc_mode="full").itc_warnings() == []


def test_negative_differential_reduces_itc():
    res = reconcile([], two_b(oitms=[{"txval": 1200, "igst": 216}]))
    assert res.itc_summary()["as_per_2b"]["igst"] == Dec("-36")


def test_claimable_uses_differential_for_matched_amendment():
    books = [Doc("BOOKS", A, "X-1A", date(2025, 3, 10), taxable=Dec("1000"), igst=Dec("180"))]
    res = reconcile(books, two_b(**ORIGINAL))
    assert len(res.matched) == 1
    assert res.itc_summary()["claimable"]["igst"] == Dec("18")
    assert res.itc_summary(mode="full")["claimable"]["igst"] == Dec("180")


def test_sample_file_amendments(result):
    _, warns = result.amendment_impact()
    assert len(warns) == 1 and "B-88A" in warns[0]  # B2BA sample has no original values
    impact = result.itc_summary()["amendment_impact"]
    # B-88A full (450 + 450) ; CN-0A credit note: -(90 - 72)
    assert (impact["cgst"], impact["sgst"], impact["igst"], impact["total"]) == \
        (Dec("450"), Dec("450"), Dec("-18"), Dec("882"))


def test_bad_mode():
    with pytest.raises(ValueError):
        reconcile([], [], amendment_itc_mode="partial")


def test_report_and_cli_show_mode_and_warning(result, tmp_path, capsys):
    from openpyxl import load_workbook

    wb = load_workbook(write_excel_report(result, tmp_path / "r.xlsx"))
    cells = [str(r[0]) for r in wb["Summary"].iter_rows(values_only=True) if r and r[0]]
    assert any("'differential' mode" in c for c in cells)
    assert any(c.startswith("WARNING:") and MISSING_ORIGINAL in c for c in cells)
    assert "Amendment Impact" in cells
    out = tmp_path / "c.xlsx"
    assert main(["--2b", str(EX / "sample_gstr2b.json"), "--books", str(EX / "sample_purchases.csv"),
                 "--out", str(out), "--amendment-itc-mode", "full"]) == 0
    text = capsys.readouterr().out
    assert "(full mode)" in text and MISSING_ORIGINAL in text
