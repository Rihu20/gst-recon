"""Load GSTR-2B JSON and a purchase register into :class:`Doc` objects."""

from __future__ import annotations

import csv
import json
import re
from dataclasses import dataclass, field
from datetime import date, datetime
from decimal import Decimal, InvalidOperation
from functools import lru_cache
from importlib import resources
from pathlib import Path
from typing import Any, Dict, List, Optional, Union

PathLike = Union[str, Path]
ZERO = Decimal("0")


@lru_cache(maxsize=None)
def config() -> Dict[str, Any]:
    text = resources.files("gst_recon").joinpath("data").joinpath("recon_config.json").read_text(encoding="utf-8")
    return json.loads(text)


@dataclass(eq=False)  # compare by identity: two identical rows are still two documents
class Doc:
    """One invoice / note, from GSTR-2B (``source="2B"``) or books (``source="BOOKS"``).

    ``doc_type`` is ``INV``, ``C`` (credit note), ``D`` (debit note), ``ISD`` (ISD
    invoice), ``ISDC`` (ISD credit note) or ``IMPG`` (bill of entry for imported goods).
    Amounts are positive. ``section`` is the GSTR-2B section (``b2b``, ``b2ba``,
    ``cdnr``, ``cdnra``, ``isd``, ``impg``) or ``books``.
    """

    source: str
    supplier_gstin: str
    invoice_no: str
    invoice_date: Optional[date]
    doc_type: str = "INV"
    supplier_name: str = ""
    taxable: Decimal = ZERO
    igst: Decimal = ZERO
    cgst: Decimal = ZERO
    sgst: Decimal = ZERO
    cess: Decimal = ZERO
    invoice_value: Decimal = ZERO
    itc_available: bool = True
    reverse_charge: bool = False
    row: Optional[int] = None
    section: str = "books"
    extra: Dict[str, Any] = field(default_factory=dict)

    @property
    def total_tax(self) -> Decimal:
        return self.igst + self.cgst + self.sgst + self.cess

    @property
    def sign(self) -> int:
        """-1 for credit notes, including ISD credit notes (they reduce ITC)."""
        return -1 if self.doc_type in CREDIT_TYPES else 1


CREDIT_TYPES = ("C", "ISDC")
BOOKS_DOC_TYPES = {
    "C": ("c", "cn", "crn", "credit note", "credit"),
    "D": ("d", "dn", "dbn", "debit note", "debit"),
    "ISD": ("isd", "isd invoice"),
    "ISDC": ("isdc", "isdcn", "isd credit note"),
    "IMPG": ("impg", "boe", "bill of entry", "import", "import of goods"),
}


def to_decimal(value: Any) -> Decimal:
    if value is None or (isinstance(value, str) and value.strip() in ("", "-")):
        return ZERO
    if isinstance(value, float):
        return Decimal(repr(value))
    try:
        return Decimal(str(value).replace(",", "").replace("₹", "").strip())
    except InvalidOperation:
        raise ValueError(f"'{value}' is not a number") from None


def parse_date(value: Any) -> Optional[date]:
    if value is None or (isinstance(value, str) and not value.strip()):
        return None
    if isinstance(value, datetime):
        return value.date()
    if isinstance(value, date):
        return value
    text = str(value).strip().split(" ")[0]
    for fmt in ("%d-%m-%Y", "%d/%m/%Y", "%Y-%m-%d", "%d-%b-%Y", "%d.%m.%Y", "%d-%m-%y", "%d/%m/%y"):
        try:
            return datetime.strptime(text, fmt).date()
        except ValueError:
            continue
    raise ValueError(f"'{value}' is not a date")


# ------------------------------------------------------------------ GSTR-2B
def load_gstr2b(source: Union[PathLike, Dict[str, Any]]) -> "tuple[List[Doc], Dict[str, Any]]":
    """Parse a GSTR-2B JSON file (or already-loaded dict).

    Returns ``(docs, meta)`` where meta has ``gstin`` and ``period`` (rtnprd).
    """
    if isinstance(source, dict):
        data = source
    else:
        data = json.loads(Path(source).read_text(encoding="utf-8-sig"))
    f = config()["gstr2b_fields"]
    node: Any = data
    meta = {"gstin": "", "period": ""}
    for key in f["root"]:  # walk data -> docdata, picking up gstin / rtnprd on the way
        if isinstance(node, dict) and key in node:
            meta["gstin"] = meta["gstin"] or node.get("gstin", "")
            meta["period"] = meta["period"] or node.get("rtnprd", "")
            node = node[key]
    docs: List[Doc] = []
    for section, spec in f["sections"].items():
        if spec.get("layout", "supplier") == "flat":  # e.g. IMPG: list of bills of entry, no supplier
            groups = [({}, node.get(section, []) or [])]
        else:
            groups = [(s, s.get(spec["list"], []) or []) for s in node.get(section, []) or []]
        for supplier, entries in groups:
            ctin = str(supplier.get(f["supplier_gstin"], "")).upper()
            name = supplier.get(f["supplier_name"], "") or spec.get("default_name", "")
            for inv in entries:
                docs.append(_doc_from_2b(section, spec, f, inv, ctin, name))
    return docs, meta


def _original_values(spec: Dict[str, Any], f: Dict[str, Any], inv: Dict[str, Any]) -> Optional[Dict[str, Decimal]]:
    """Original (pre-amendment) taxable value and tax per head, if the 2B entry carries them.

    The list key is ``spec["original_items"]`` (items use the normal item field names).
    Returns ``None`` when the entry has no original values.
    """
    key = spec.get("original_items")
    items = inv.get(key) if key else None
    if not items:
        return None
    out = {h: ZERO for h in ("taxable", "igst", "cgst", "sgst", "cess")}
    for item in items:
        for h in out:
            out[h] += to_decimal(item.get(f[h]))
    return out


def _doc_from_2b(section: str, spec: Dict[str, Any], f: Dict[str, Any], inv: Dict[str, Any],
                 ctin: str, name: str) -> Doc:
    """Build one :class:`Doc` from a GSTR-2B entry using the section spec in config."""
    number = next((str(inv[k]) for k in spec["number"] if inv.get(k) not in (None, "")), "")
    kind = spec["doc_type"]
    if kind == "NOTE":  # credit/debit note type from the entry
        doc_type = str(inv.get(f["note_type"], "C")).upper()[:1]
    elif spec.get("doc_type_field"):  # ISD: ISD invoice vs ISD credit note
        doc_type = (spec["credit_doc_type"] if str(inv.get(spec["doc_type_field"], "")).upper()
                    in spec["credit_values"] else kind)
    else:
        doc_type = kind
    itc_field = spec.get("itc_field", f["itc_available"])
    d = Doc("2B", ctin, number, parse_date(inv.get(spec.get("date", f["invoice_date"]))), doc_type, name,
            invoice_value=to_decimal(inv.get(f["invoice_value"])),
            itc_available=str(inv.get(itc_field, "Y")).upper() != "N",
            reverse_charge=str(inv.get(f["reverse_charge"], "N")).upper() == "Y",
            section=section,
            extra={"reason": inv.get("rsn", "")})
    if spec.get("original_number"):  # amendments (B2BA / CDNRA)
        d.extra["original_number"] = str(inv.get(spec["original_number"], "") or "")
        d.extra["original_date"] = parse_date(inv.get(spec["original_date"]))
        d.extra["original_values"] = _original_values(spec, f, inv)
    for key in spec.get("extra_fields", []):
        d.extra[key] = inv.get(key)
    amounts = inv.get(f["items"], []) if spec.get("items", True) else [inv]
    for item in amounts or []:
        d.taxable += to_decimal(item.get(f["taxable"]))
        d.igst += to_decimal(item.get(f["igst"]))
        d.cgst += to_decimal(item.get(f["cgst"]))
        d.sgst += to_decimal(item.get(f["sgst"]))
        d.cess += to_decimal(item.get(f["cess"]))
    return d


# ----------------------------------------------------------- purchase register
def _norm(h: Any) -> str:
    return re.sub(r"[^a-z0-9]", "", str(h or "").lower())


def _table(path: Path, sheet: Optional[str]) -> List[List[Any]]:
    if path.suffix.lower() == ".csv":
        with path.open(newline="", encoding="utf-8-sig") as fh:
            return [r for r in csv.reader(fh)]
    if path.suffix.lower() in (".xlsx", ".xlsm"):
        from openpyxl import load_workbook

        wb = load_workbook(path, read_only=True, data_only=True)
        ws = wb[sheet] if sheet else wb.active
        rows = [list(r) for r in ws.iter_rows(values_only=True)]
        wb.close()
        return rows
    raise ValueError(f"Unsupported file type '{path.suffix}'")


def load_books(path: PathLike, columns: Optional[Dict[str, Union[str, List[str]]]] = None,
               sheet: Optional[str] = None) -> List[Doc]:
    """Read a purchase register (CSV/Excel). ``columns`` overrides header names per field.

    Raises:
        ValueError: missing required columns or bad values (message includes the row).
    """
    mapping: Dict[str, List[str]] = {k: list(v) for k, v in config()["books_columns"].items()}
    for k, v in (columns or {}).items():
        mapping[k] = [v] if isinstance(v, str) else list(v)
    data = _table(Path(path), sheet)
    while data and all(c is None or str(c).strip() == "" for c in data[0]):
        data.pop(0)
    if not data:
        return []
    headers = {_norm(h): i for i, h in enumerate(data[0]) if h is not None}
    cols: Dict[str, int] = {}
    for fld, names in mapping.items():
        for n in names:
            if _norm(n) in headers:
                cols[fld] = headers[_norm(n)]
                break
    missing = [f for f in ("supplier_gstin", "invoice_no", "invoice_date", "taxable") if f not in cols]
    if missing:
        raise ValueError(f"Purchase register is missing columns for: {', '.join(missing)}")
    docs = []
    for offset, raw in enumerate(data[1:], start=2):
        if all(c is None or str(c).strip() == "" for c in raw):
            continue

        def get(f: str) -> Any:
            return raw[cols[f]] if f in cols and cols[f] < len(raw) else None

        try:
            dt_text = str(get("doc_type") or "").strip().lower()
            doc_type = next((code for code, names in BOOKS_DOC_TYPES.items() if dt_text in names), "INV")
            number = get("invoice_no")
            if isinstance(number, float) and number.is_integer():
                number = int(number)
            docs.append(Doc(
                "BOOKS", str(get("supplier_gstin") or "").strip().upper(), str(number or "").strip(),
                parse_date(get("invoice_date")), doc_type, str(get("supplier_name") or "").strip(),
                to_decimal(get("taxable")), to_decimal(get("igst")), to_decimal(get("cgst")),
                to_decimal(get("sgst")), to_decimal(get("cess")), to_decimal(get("invoice_value")),
                row=offset,
            ))
        except ValueError as exc:
            raise ValueError(f"Row {offset}: {exc}") from None
    return docs
