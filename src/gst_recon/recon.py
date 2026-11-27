"""Match GSTR-2B documents with the purchase register.

Passes (each only looks at documents not yet matched):

1. **Exact** - same GSTIN, type and invoice number (case-insensitive).
2. **Normalised** - same GSTIN and type, invoice numbers equal after removing
   separators, common prefixes, FY suffixes and leading zeros
   (``INV/0012/24-25`` == ``12``).
3. **Fuzzy** - same GSTIN and type, normalised numbers at least
   ``fuzzy_threshold`` similar (``difflib``) or with the same digits. These are
   always reported as MISMATCHED ("please confirm") so a human checks them.
4. **Amount** - same GSTIN, type, date and amounts but a different number.
5. **PAN** - same normalised number and amounts, GSTIN differs but PAN is the
   same (booked under the wrong state registration).

A paired document is **MATCHED** when taxable value and each tax head are within
tolerance (and dates equal within ``date_days``), else **MISMATCHED** with reasons.
"""

from __future__ import annotations

import re
from collections import defaultdict
from dataclasses import dataclass, field
from decimal import Decimal
from difflib import SequenceMatcher
from typing import Any, Callable, Dict, List, Optional, Sequence, Tuple

from .loaders import ZERO, Doc, config

HEADS = ("taxable", "igst", "cgst", "sgst", "cess")

_FY_SUFFIX = re.compile(r"[\s/\\\-_.]+(FY)?\s*(?:20)?(\d{2})\s*[-/]\s*(?:20)?(\d{2})$")
_FY_PREFIX = re.compile(r"^(FY)?\s*(?:20)?(\d{2})\s*[-/]\s*(?:20)?(\d{2})[\s/\\\-_.]+")


def _strip_fy(s: str, pattern: "re.Pattern[str]") -> str:
    """Remove a financial-year tag like ``24-25`` / ``2024-25`` only if the years are
    consecutive and a number is still left afterwards."""
    m = pattern.search(s)
    if not m or (int(m.group(2)) + 1) % 100 != int(m.group(3)):
        return s
    rest = s[: m.start()] + s[m.end():]
    return rest if re.search(r"\d", rest) else s


def normalize_invoice_no(number: str, prefixes: Optional[Sequence[str]] = None, strip_fy: Optional[bool] = None) -> str:
    """Canonical form used for matching.

    >>> normalize_invoice_no("INV/0012/24-25")
    '12'
    >>> normalize_invoice_no("GST-2024-25/045")
    '45'
    """
    cfg = config()
    prefixes = cfg["invoice_prefixes"] if prefixes is None else prefixes
    strip_fy = cfg["strip_fy_suffix"] if strip_fy is None else strip_fy
    s = str(number or "").upper().strip()
    seps = "/-_ .\\#:"
    if strip_fy:
        s = _strip_fy(_strip_fy(s, _FY_SUFFIX), _FY_PREFIX).lstrip(seps)
    changed = True
    while changed:  # "TAX INVOICE NO. 7" -> "7"
        changed = False
        for p in sorted(prefixes, key=len, reverse=True):
            if s.startswith(p) and re.search(r"\d", s[len(p):]):
                s = s[len(p):].lstrip(seps)
                changed = True
                break
    if strip_fy:
        s = _strip_fy(s, _FY_PREFIX)
    s = re.sub(r"[^A-Z0-9]", "", s)
    s = re.sub(r"(?<![0-9])0+(?=[0-9])", "", s)
    return s


def _digits(s: str) -> str:
    return re.sub(r"\D", "", s).lstrip("0")


ITC_HEADS = ("igst", "cgst", "sgst", "cess")
AMENDMENT_MODES = ("differential", "full")
MISSING_ORIGINAL = "original value not in 2B - confirm differential ITC manually"


def is_amendment(d: Doc) -> bool:
    """``True`` for amended 2B documents (B2BA / CDNRA), i.e. with an original reference."""
    return d.source == "2B" and "original_number" in d.extra


def _missing_original_warning(d: Doc) -> str:
    return (f"{d.section.upper()} {d.invoice_no} (original {d.extra.get('original_number') or '?'}): "
            f"{MISSING_ORIGINAL}")


@dataclass
class Pair:
    """A books document paired with a GSTR-2B document."""

    books: Doc
    gstr2b: Doc
    match_type: str
    status: str = "MATCHED"
    reasons: List[str] = field(default_factory=list)
    differences: Dict[str, Decimal] = field(default_factory=dict)


@dataclass
class ReconResult:
    matched: List[Pair]
    mismatched: List[Pair]
    only_in_2b: List[Doc]
    only_in_books: List[Doc]
    period: str = ""
    gstin: str = ""
    amendment_itc_mode: Optional[str] = None  # None -> recon_config.json

    # ------------------------------------------------------------ amendments
    def _mode(self, mode: Optional[str]) -> str:
        m = mode or self.amendment_itc_mode or config().get("amendment_itc_mode", "differential")
        if m not in AMENDMENT_MODES:
            raise ValueError(f"amendment_itc_mode must be one of {AMENDMENT_MODES}, got {m!r}")
        return m

    def itc_heads(self, d: Doc, mode: Optional[str] = None) -> Tuple[Dict[str, Decimal], Optional[str]]:
        """ITC per head (before credit-note sign) counted for a 2B document, and a warning.

        Normal documents count in full. Amended documents (B2BA, CDNRA):

        * ``differential`` mode - amended value minus original value, when the
          original values are in the 2B JSON; otherwise the full amended value with
          the warning ``original value not in 2B - confirm differential ITC manually``.
        * ``full`` mode - the full amended value (original assumed not claimed earlier).
        """
        full = {h: getattr(d, h) for h in ITC_HEADS}
        if not is_amendment(d) or self._mode(mode) == "full":
            return full, None
        orig = d.extra.get("original_values")
        if not orig:
            return full, _missing_original_warning(d)
        return {h: full[h] - orig[h] for h in ITC_HEADS}, None

    def amendment_impact(self) -> Tuple[Dict[str, Decimal], List[str]]:
        """"Amendment impact" line: amended minus original value per head for every
        amended 2B document (credit notes negative). Where the original value is not
        in the JSON, the full amended value is used and a warning is returned."""
        out = {h: ZERO for h in ITC_HEADS + ("total",)}
        warnings: List[str] = []
        for d in self._all_2b():
            if not is_amendment(d):
                continue
            orig = d.extra.get("original_values")
            if orig is None:
                warnings.append(_missing_original_warning(d))
            for h in ITC_HEADS:
                v = d.sign * (getattr(d, h) - (orig[h] if orig else ZERO))
                out[h] += v
                out["total"] += v
        return out, warnings

    def itc_warnings(self, mode: Optional[str] = None) -> List[str]:
        """Warnings that affect the ITC figures (e.g. amendments without original values)."""
        warns = [w for d in self._all_2b() for w in [self.itc_heads(d, mode)[1]] if w]
        return list(dict.fromkeys(warns))

    def _all_2b(self) -> List[Doc]:
        return [p.gstr2b for p in self.matched + self.mismatched] + self.only_in_2b

    # ----------------------------------------------------------------- ITC
    def itc_summary(self, mode: Optional[str] = None) -> Dict[str, Dict[str, Decimal]]:
        """ITC per head for each bucket. Credit notes reduce the totals.

        Keys: ``as_per_2b`` (ITC available in 2B), ``as_per_books``, ``matched``,
        ``mismatched_2b``, ``mismatched_books``, ``only_in_2b``, ``only_in_books``,
        ``itc_not_available_in_2b`` (itcavl = N), ``claimable`` (matched ITC, lower of
        books and 2B per head) and ``amendment_impact`` (amended minus original value
        of B2BA/CDNRA documents - see :meth:`amendment_impact`).

        2B buckets count amended documents according to ``mode`` (``differential`` by
        default, or ``full``; see :meth:`itc_heads`). Warnings: :meth:`itc_warnings`.
        """
        def blank() -> Dict[str, Decimal]:
            return {h: ZERO for h in ITC_HEADS + ("total",)}

        out = defaultdict(blank)

        def add(bucket: str, d: Doc, heads: Optional[Dict[str, Decimal]] = None) -> None:
            for h in ITC_HEADS:
                v = d.sign * (heads[h] if heads else getattr(d, h))
                out[bucket][h] += v
                out[bucket]["total"] += v

        def add_2b(bucket: str, d: Doc) -> None:
            add(bucket, d, self.itc_heads(d, mode)[0])

        all_books = [p.books for p in self.matched + self.mismatched] + self.only_in_books
        for d in self._all_2b():
            add_2b("as_per_2b" if d.itc_available else "itc_not_available_in_2b", d)
        for d in all_books:
            add("as_per_books", d)
        for p in self.matched:
            add_2b("matched", p.gstr2b)
            if p.gstr2b.itc_available:
                g_heads = self.itc_heads(p.gstr2b, mode)[0]
                add("claimable", p.books, {h: min(getattr(p.books, h), g_heads[h]) for h in ITC_HEADS})
        for p in self.mismatched:
            add_2b("mismatched_2b", p.gstr2b)
            add("mismatched_books", p.books)
        for d in self.only_in_2b:
            add_2b("only_in_2b", d)
        for d in self.only_in_books:
            add("only_in_books", d)
        for key in ("as_per_2b", "as_per_books", "matched", "claimable", "mismatched_2b", "mismatched_books",
                    "only_in_2b", "only_in_books", "itc_not_available_in_2b"):
            out[key]  # make sure every key exists
        out["amendment_impact"] = self.amendment_impact()[0]
        return dict(out)

    def itc_by_section(self, mode: Optional[str] = None) -> Dict[str, Dict[str, Any]]:
        """ITC per GSTR-2B section (b2b, b2ba, cdnr, cdnra, isd, impg).

        For each section: ``documents``, ``available`` (ITC with itcavl/itcelg = Y,
        per head + total), ``not_available``, ``matched_documents`` and ``only_in_2b_documents``.
        Credit notes (incl. ISD credit notes) reduce the totals.
        """
        sections = config()["gstr2b_fields"]["sections"]
        heads = ("igst", "cgst", "sgst", "cess")

        def blank() -> Dict[str, Any]:
            return {"documents": 0, "matched_documents": 0, "only_in_2b_documents": 0,
                    "available": {h: ZERO for h in heads + ("total",)},
                    "not_available": {h: ZERO for h in heads + ("total",)}}

        out: Dict[str, Dict[str, Any]] = {s: {"label": spec.get("label", s), **blank()} for s, spec in sections.items()}
        only = {id(d) for d in self.only_in_2b}
        matched = {id(p.gstr2b) for p in self.matched}
        for d in [p.gstr2b for p in self.matched + self.mismatched] + self.only_in_2b:
            s = out.setdefault(d.section, {"label": d.section, **blank()})
            s["documents"] += 1
            s["matched_documents"] += id(d) in matched
            s["only_in_2b_documents"] += id(d) in only
            bucket = s["available"] if d.itc_available else s["not_available"]
            values = self.itc_heads(d, mode)[0]  # amended docs follow amendment_itc_mode
            for h in heads:
                bucket[h] += d.sign * values[h]
                bucket["total"] += d.sign * values[h]
        return out

    def supplier_pending(self) -> List[Dict[str, Any]]:
        """Supplier-wise list of documents needing follow-up (only in books + mismatched)."""
        by: Dict[str, Dict[str, Any]] = {}
        for d, reason in [(d, "Not in GSTR-2B") for d in self.only_in_books] + \
                         [(p.books, "; ".join(p.reasons)) for p in self.mismatched]:
            s = by.setdefault(d.supplier_gstin, {"supplier_gstin": d.supplier_gstin, "supplier_name": d.supplier_name,
                                                 "documents": [], "count": 0, "tax": ZERO})
            s["documents"].append({"invoice_no": d.invoice_no, "invoice_date": d.invoice_date,
                                   "taxable": d.taxable, "tax": d.total_tax, "reason": reason})
            s["count"] += 1
            s["tax"] += d.sign * d.total_tax
            s["supplier_name"] = s["supplier_name"] or d.supplier_name
        return sorted(by.values(), key=lambda s: s["tax"], reverse=True)


def _compare(b: Doc, g: Doc, tol: Decimal, date_days: int) -> Tuple[List[str], Dict[str, Decimal]]:
    reasons, diffs = [], {}
    for h in HEADS:
        diff = getattr(b, h) - getattr(g, h)
        if abs(diff) > tol:
            diffs[h] = diff
            label = "Taxable value" if h == "taxable" else h.upper()
            reasons.append(f"{label} differs: books {getattr(b, h)} vs 2B {getattr(g, h)}")
    if b.invoice_date and g.invoice_date and abs((b.invoice_date - g.invoice_date).days) > date_days:
        reasons.append(f"Date differs: books {b.invoice_date:%d-%m-%Y} vs 2B {g.invoice_date:%d-%m-%Y}")
    if (b.igst > 0) != (g.igst > 0) and (b.igst or g.igst):
        reasons.append("Tax type differs (IGST vs CGST/SGST) - check place of supply")
    return reasons, diffs


def reconcile(
    books: Sequence[Doc],
    gstr2b: Sequence[Doc],
    tolerance: Optional[float] = None,
    date_days: Optional[int] = None,
    fuzzy_threshold: Optional[float] = None,
    amendment_itc_mode: Optional[str] = None,
) -> ReconResult:
    """Reconcile purchase-register docs with GSTR-2B docs. See module docstring for passes."""
    cfg = config()
    tol = Decimal(str(cfg["tolerance"]["amount"] if tolerance is None else tolerance))
    days = cfg["tolerance"]["date_days"] if date_days is None else date_days
    threshold = cfg["fuzzy_threshold"] if fuzzy_threshold is None else fuzzy_threshold

    left_b = list(books)
    left_g = list(gstr2b)
    pairs: List[Pair] = []
    norm = {id(d): normalize_invoice_no(d.invoice_no) for d in list(books) + list(gstr2b)}

    def run(match_type: str, key_fn: Callable[[Doc], Any], extra: Optional[Callable[[Doc, Doc], bool]] = None) -> None:
        index: Dict[Any, List[Doc]] = defaultdict(list)
        for g in left_g:
            index[key_fn(g)].append(g)
        for b in list(left_b):
            for g in index.get(key_fn(b), []):
                if g in left_g and (extra is None or extra(b, g)):
                    pairs.append(Pair(b, g, match_type))
                    left_b.remove(b)
                    left_g.remove(g)
                    break

    def amounts_equal(b: Doc, g: Doc) -> bool:
        return all(abs(getattr(b, h) - getattr(g, h)) <= tol for h in HEADS)

    run("exact", lambda d: (d.supplier_gstin, d.doc_type, d.invoice_no.upper().strip()))
    run("normalised", lambda d: (d.supplier_gstin, d.doc_type, norm[id(d)]))

    # fuzzy: compare within same GSTIN + type
    for b in list(left_b):
        best, best_score = None, 0.0
        for g in left_g:
            if g.supplier_gstin != b.supplier_gstin or g.doc_type != b.doc_type:
                continue
            nb, ng = norm[id(b)], norm[id(g)]
            score = SequenceMatcher(None, nb, ng).ratio()
            if _digits(nb) and _digits(nb) == _digits(ng):
                score = max(score, 0.95)
            if score > best_score:
                best, best_score = g, score
        if best is not None and best_score >= threshold:
            pairs.append(Pair(b, best, "fuzzy"))
            left_b.remove(b)
            left_g.remove(best)

    run("amount", lambda d: (d.supplier_gstin, d.doc_type, d.invoice_date), amounts_equal)
    run("pan", lambda d: (d.supplier_gstin[2:12], d.doc_type, norm[id(d)]), amounts_equal)

    matched, mismatched = [], []
    for p in pairs:
        reasons, diffs = _compare(p.books, p.gstr2b, tol, days)
        if p.match_type == "fuzzy":
            reasons.insert(0, f"Invoice number only similar (fuzzy): books '{p.books.invoice_no}' vs "
                              f"2B '{p.gstr2b.invoice_no}' - please confirm")
        if p.match_type == "amount":
            reasons.insert(0, f"Invoice number differs: books '{p.books.invoice_no}' vs 2B '{p.gstr2b.invoice_no}'")
        if p.match_type == "pan":
            reasons.insert(0, f"GSTIN differs (same PAN): books {p.books.supplier_gstin} vs 2B {p.gstr2b.supplier_gstin}")
        if not p.gstr2b.itc_available:
            reasons.append("ITC not available as per GSTR-2B (itcavl = N)")
        p.reasons, p.differences = reasons, diffs
        if reasons:
            p.status = "MISMATCHED"
            mismatched.append(p)
        else:
            matched.append(p)
    result = ReconResult(matched, mismatched, left_g, left_b, amendment_itc_mode=amendment_itc_mode)
    result._mode(None)  # validate the mode early
    return result
