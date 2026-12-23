from __future__ import annotations

import json
import logging
import re
from datetime import datetime
from typing import Any, Optional

import httpx

from ..config import GEMINI_API_KEY, LLM_MODEL, OPENAI_API_KEY
from ..schemas import ExtractedInvoice, LineItem

logger = logging.getLogger(__name__)

CURRENCY_SYMBOL_MAP = {
    "$": "USD",
    "€": "EUR",
    "£": "GBP",
    "¥": "JPY",
    "৳": "BDT",
    "₹": "INR",
}

EXTRACTION_SYSTEM_PROMPT = """You are a precise financial document information extraction engine.
Extract invoice fields into STRICT JSON matching this schema:
{
  "invoice_number": string or null,
  "invoice_date": "YYYY-MM-DD" or null,
  "supplier_name": string or null,
  "customer_name": string or null,
  "subtotal": number or null,
  "tax": number or null,
  "total": number or null,
  "currency": 3-letter ISO code (e.g. "USD", "EUR", "GBP", "BDT") or null,
  "line_items": [
    {"description": string or null, "quantity": number or null, "unit_price": number or null, "amount": number or null}
  ],
  "notes": string or null
}
CRITICAL RULES:
1. NEVER invent, guess, or calculate missing values. If a field is not explicitly present or is uncertain, return null.
2. Output JSON only, with no markdown fences or commentary."""


def _parse_number(raw: Any) -> Optional[float]:
    if raw is None:
        return None
    if isinstance(raw, (int, float)):
        return round(float(raw), 2)
    s = str(raw).strip()
    if not s:
        return None
    # Remove currency symbols and spaces
    s = re.sub(r"[$€£¥৳₹,\s]", "", s)
    s = re.sub(r"^(USD|EUR|GBP|BDT|INR|CAD|AUD)", "", s, flags=re.IGNORECASE).strip()
    # Handle trailing minus or parentheses for negative values
    neg = False
    if s.startswith("(") and s.endswith(")"):
        neg = True
        s = s[1:-1]
    elif s.endswith("-"):
        neg = True
        s = s[:-1]
    try:
        val = float(s)
        return round(-val if neg else val, 2)
    except ValueError:
        return None


def _normalize_date(raw: Optional[str]) -> Optional[str]:
    if not raw:
        return None
    s = str(raw).strip()
    # Remove trailing ordinal suffixes like 1st, 2nd, 3rd, 4th
    s_clean = re.sub(r"(\d+)(st|nd|rd|th)", r"\1", s, flags=re.IGNORECASE)
    formats = [
        "%Y-%m-%d",
        "%Y/%m/%d",
        "%d-%m-%Y",
        "%d/%m/%Y",
        "%m/%d/%Y",
        "%m-%d-%Y",
        "%d %b %Y",
        "%d %B %Y",
        "%b %d, %Y",
        "%B %d, %Y",
        "%b %d %Y",
        "%B %d %Y",
    ]
    for fmt in formats:
        try:
            dt = datetime.strptime(s_clean, fmt)
            return dt.strftime("%Y-%m-%d")
        except ValueError:
            continue
    return None


def _detect_currency(text: str) -> tuple[Optional[str], float]:
    iso_match = re.search(r"\b(USD|EUR|GBP|BDT|INR|CAD|AUD|JPY|SGD|AED)\b", text)
    if iso_match:
        return iso_match.group(1).upper(), 0.95
    for sym, code in CURRENCY_SYMBOL_MAP.items():
        if sym in text:
            return code, 0.85
    return None, 0.0


def _clean_party_name(raw: Optional[str]) -> Optional[str]:
    if not raw:
        return None
    val = re.sub(r"\s+", " ", str(raw)).strip(" :|-–—")
    # Drop trailing labels that accidentally leaked on the same line
    val = re.split(
        r"\s{2,}(?:Invoice|Date|Bill To|Ship To|Customer|Tax|VAT|Total|Subtotal)\b",
        val,
        maxsplit=1,
        flags=re.IGNORECASE,
    )[0].strip()
    if len(val) < 2 or len(val) > 120:
        return None
    return val


def extract_from_spreadsheet_rows(rows: list[dict[str, Any]]) -> ExtractedInvoice:
    """Extract structured invoice data from parsed Excel/CSV rows without inventing values."""
    if not rows:
        return ExtractedInvoice(extraction_method="spreadsheet_parser", notes="No rows found.")

    def _find_key(row: dict[str, Any], candidates: list[str]) -> Any:
        lower_map = {str(k).lower().strip(): v for k, v in row.items()}
        for c in candidates:
            if c in lower_map and lower_map[c] not in (None, ""):
                return lower_map[c]
        for k, v in lower_map.items():
            for c in candidates:
                if c in k and v not in (None, ""):
                    return v
        return None

    first = rows[0]
    inv_num = _find_key(first, ["invoice_number", "invoice no", "invoice #", "inv_no", "invoice_id"])
    inv_date = _normalize_date(
        str(_find_key(first, ["invoice_date", "date", "inv_date", "issue_date"]) or "")
    )
    supplier = _clean_party_name(_find_key(first, ["supplier_name", "supplier", "vendor", "seller"]))
    customer = _clean_party_name(_find_key(first, ["customer_name", "customer", "client", "buyer", "bill_to"]))
    currency_raw = _find_key(first, ["currency", "curr"])
    currency = str(currency_raw).upper().strip() if currency_raw else None

    line_items: list[LineItem] = []
    for row in rows:
        row_inv = _find_key(row, ["invoice_number", "invoice no", "invoice #", "inv_no", "invoice_id"])
        if inv_num and row_inv and str(row_inv).strip() != str(inv_num).strip():
            continue
        desc = _find_key(row, ["description", "item", "product", "service"])
        qty = _parse_number(_find_key(row, ["quantity", "qty", "units"]))
        unit_price = _parse_number(_find_key(row, ["unit_price", "price", "rate"]))
        amount = _parse_number(_find_key(row, ["amount", "line_total", "total"]))
        if desc or amount is not None:
            line_items.append(
                LineItem(
                    description=str(desc).strip() if desc is not None else None,
                    quantity=qty,
                    unit_price=unit_price,
                    amount=amount,
                    confidence=0.95 if (desc and amount is not None) else 0.7,
                )
            )

    subtotal = _parse_number(_find_key(first, ["subtotal", "sub_total", "net_amount"]))
    tax = _parse_number(_find_key(first, ["tax", "vat", "gst", "tax_amount"]))
    total = _parse_number(_find_key(first, ["total", "grand_total", "total_amount", "amount_due"]))

    # If spreadsheet has multiple distinct invoices, note it clearly
    distinct_invoices = {
        str(_find_key(r, ["invoice_number", "invoice no", "invoice #", "inv_no"])).strip()
        for r in rows
        if _find_key(r, ["invoice_number", "invoice no", "invoice #", "inv_no"])
    }
    notes = None
    if len(distinct_invoices) > 1:
        notes = f"Spreadsheet contains {len(distinct_invoices)} invoice records; primary record shown (all rows indexed for cross-verification)."

    conf = {
        "invoice_number": 0.98 if inv_num else 0.0,
        "invoice_date": 0.98 if inv_date else 0.0,
        "supplier_name": 0.95 if supplier else 0.0,
        "customer_name": 0.95 if customer else 0.0,
        "subtotal": 0.95 if subtotal is not None else 0.0,
        "tax": 0.95 if tax is not None else 0.0,
        "total": 0.95 if total is not None else 0.0,
        "currency": 0.95 if currency else 0.0,
    }

    return ExtractedInvoice(
        invoice_number=str(inv_num).strip() if inv_num is not None else None,
        invoice_date=inv_date,
        supplier_name=supplier,
        customer_name=customer,
        subtotal=subtotal,
        tax=tax,
        total=total,
        currency=currency,
        line_items=line_items,
        field_confidence=conf,
        extraction_method="spreadsheet_parser",
        notes=notes,
    )


def _extract_line_items_from_text(text: str) -> list[LineItem]:
    """Parse common tabular invoice lines: 'Description   2   100.00   200.00'."""
    items: list[LineItem] = []
    # Match rows with description + qty + unit_price + amount
    pattern_full = re.compile(
        r"^(?P<desc>[A-Za-z][A-Za-z0-9\s\-/&(),.#]+?)\s+"
        r"(?P<qty>\d+(?:\.\d{1,2})?)\s+"
        r"[$€£¥৳₹]?(?P<unit>\d{1,3}(?:,\d{3})+(?:\.\d{2})|\d+(?:\.\d{2}))\s+"
        r"[$€£¥৳₹]?(?P<amt>\d{1,3}(?:,\d{3})+(?:\.\d{2})|\d+(?:\.\d{2}))\s*$"
    )
    skip_words = ("subtotal", "sub total", "tax", "vat", "gst", "total", "amount due", "balance", "invoice")

    for raw_line in text.splitlines():
        line = raw_line.strip()
        if len(line) < 6:
            continue
        low = line.lower()
        if any(low.startswith(w) for w in skip_words):
            continue
        m = pattern_full.match(line)
        if m:
            items.append(
                LineItem(
                    description=m.group("desc").strip(),
                    quantity=_parse_number(m.group("qty")),
                    unit_price=_parse_number(m.group("unit")),
                    amount=_parse_number(m.group("amt")),
                    confidence=0.88,
                )
            )
    return items


def extract_rule_based(text: str) -> ExtractedInvoice:
    """Deterministic NLP/regex extractor that leaves missing fields as null."""
    if not text or not text.strip():
        return ExtractedInvoice(extraction_method="rule_based", notes="No text available for extraction.")

    conf: dict[str, float] = {}

    # 1. Invoice number
    inv_num = None
    inv_patterns = [
        r"(?:Invoice\s*(?:No\.?|Number|#)|INV\s*(?:No\.?|#))\s*[:\-]?\s*([A-Z0-9][A-Z0-9\-/]{2,29})",
        r"\b(INV[-\s]?20\d{2}[-\s]?\d{2,6})\b",
    ]
    for pat in inv_patterns:
        m = re.search(pat, text, flags=re.IGNORECASE)
        if m:
            candidate = m.group(1).strip()
            if candidate.lower() not in {"date", "number", "total"}:
                inv_num = candidate
                conf["invoice_number"] = 0.92
                break
    if not inv_num:
        conf["invoice_number"] = 0.0

    # 2. Invoice date
    inv_date = None
    date_patterns = [
        r"(?:Invoice\s*Date|Date\s*of\s*Issue|Issue\s*Date|Date)\s*[:\-]?\s*"
        r"(\d{4}[/\-]\d{1,2}[/\-]\d{1,2}|\d{1,2}[/\-]\d{1,2}[/\-]\d{4}|"
        r"[A-Za-z]{3,9}\s+\d{1,2},?\s+\d{4}|\d{1,2}\s+[A-Za-z]{3,9}\s+\d{4})",
    ]
    for pat in date_patterns:
        m = re.search(pat, text, flags=re.IGNORECASE)
        if m:
            parsed = _normalize_date(m.group(1))
            if parsed:
                inv_date = parsed
                conf["invoice_date"] = 0.92
                break
    if not inv_date:
        conf["invoice_date"] = 0.0

    # 3. Supplier name
    supplier = None
    sup_match = re.search(
        r"(?:Supplier|Vendor|From|Seller)\s*[:\-]?\s*([^\n\r]+)",
        text,
        flags=re.IGNORECASE,
    )
    if sup_match:
        supplier = _clean_party_name(sup_match.group(1))
        if supplier:
            conf["supplier_name"] = 0.90
    if not supplier:
        # Fallback: first non-empty non-header line if it looks like a company name
        for raw_line in text.splitlines()[:8]:
            line = raw_line.strip()
            if not line or line.startswith("--- Page") or line.lower() in {"invoice", "tax invoice", "receipt"}:
                continue
            if re.search(r"(?:invoice|date|bill to|customer|page\s+\d)", line, flags=re.IGNORECASE):
                continue
            if 3 <= len(line) <= 80 and not line[0].isdigit():
                supplier = _clean_party_name(line)
                conf["supplier_name"] = 0.65
                break
    if not supplier:
        conf["supplier_name"] = 0.0

    # 4. Customer name
    customer = None
    cust_match = re.search(
        r"(?:Bill\s*To|Customer(?:\s*Name)?|Client|Buyer|Sold\s*To)\s*[:\-]?\s*([^\n\r]+)",
        text,
        flags=re.IGNORECASE,
    )
    if cust_match:
        customer = _clean_party_name(cust_match.group(1))
        if customer:
            conf["customer_name"] = 0.90
    if not customer:
        conf["customer_name"] = 0.0

    # 5. Currency
    currency, curr_conf = _detect_currency(text)
    conf["currency"] = curr_conf

    # 6. Financial totals (strictly matched by label — never guessed)
    money_re = r"[$€£¥৳₹]?\s*(\(?\-?(?:\d{1,3}(?:,\d{3})+(?:\.\d{1,2})?|\d+(?:\.\d{1,2})?)\)?)"

    subtotal = None
    m_sub = re.search(rf"(?:Sub\s*[\- ]?\s*total|Net\s*Amount)\s*[:\-]?\s*{money_re}", text, flags=re.IGNORECASE)
    if m_sub:
        subtotal = _parse_number(m_sub.group(1))
        conf["subtotal"] = 0.93 if subtotal is not None else 0.0
    else:
        conf["subtotal"] = 0.0

    tax = None
    m_tax = re.search(
        rf"(?:Sales\s*Tax|Tax|VAT|GST)(?:\s*\(\s*\d+(?:\.\d+)?%\s*\)|\s+\d+(?:\.\d+)?%)?\s*[:\-]?\s*{money_re}",
        text,
        flags=re.IGNORECASE,
    )
    if m_tax:
        tax = _parse_number(m_tax.group(1))
        conf["tax"] = 0.92 if tax is not None else 0.0
    else:
        conf["tax"] = 0.0

    total = None
    # Match Grand Total / Total Due / standalone Total (not preceded by Sub)
    m_tot = re.search(
        rf"(?<!Sub)(?<!Sub )(?<!Sub-)(?:Grand\s*Total|Total\s*Due|Amount\s*Due|Invoice\s*Total|\bTotal\b)\s*[:\-]?\s*{money_re}",
        text,
        flags=re.IGNORECASE,
    )
    if m_tot:
        total = _parse_number(m_tot.group(1))
        conf["total"] = 0.93 if total is not None else 0.0
    else:
        conf["total"] = 0.0

    # 7. Line items
    line_items = _extract_line_items_from_text(text)

    return ExtractedInvoice(
        invoice_number=inv_num,
        invoice_date=inv_date,
        supplier_name=supplier,
        customer_name=customer,
        subtotal=subtotal,
        tax=tax,
        total=total,
        currency=currency,
        line_items=line_items,
        field_confidence=conf,
        extraction_method="rule_based",
    )


def _extract_with_openai(text: str) -> Optional[ExtractedInvoice]:
    if not OPENAI_API_KEY:
        return None
    try:
        resp = httpx.post(
            "https://api.openai.com/v1/chat/completions",
            headers={"Authorization": f"Bearer {OPENAI_API_KEY}"},
            json={
                "model": LLM_MODEL,
                "temperature": 0,
                "response_format": {"type": "json_object"},
                "messages": [
                    {"role": "system", "content": EXTRACTION_SYSTEM_PROMPT},
                    {"role": "user", "content": text[:14000]},
                ],
            },
            timeout=30.0,
        )
        resp.raise_for_status()
        content = resp.json()["choices"][0]["message"]["content"]
        data = json.loads(content)
        data["extraction_method"] = f"llm_openai:{LLM_MODEL}"
        data["field_confidence"] = {
            k: (0.95 if data.get(k) is not None else 0.0)
            for k in ("invoice_number", "invoice_date", "supplier_name", "customer_name", "subtotal", "tax", "total", "currency")
        }
        return ExtractedInvoice.model_validate(data)
    except Exception as exc:
        logger.warning("OpenAI extraction failed, falling back to rule-based: %s", exc)
        return None


def _extract_with_gemini(text: str) -> Optional[ExtractedInvoice]:
    if not GEMINI_API_KEY:
        return None
    try:
        url = f"https://generativelanguage.googleapis.com/v1beta/models/gemini-2.0-flash:generateContent?key={GEMINI_API_KEY}"
        resp = httpx.post(
            url,
            json={
                "contents": [
                    {
                        "parts": [
                            {"text": f"{EXTRACTION_SYSTEM_PROMPT}\n\nDOCUMENT TEXT:\n{text[:14000]}"}
                        ]
                    }
                ],
                "generationConfig": {"temperature": 0, "responseMimeType": "application/json"},
            },
            timeout=30.0,
        )
        resp.raise_for_status()
        content = resp.json()["candidates"][0]["content"]["parts"][0]["text"]
        data = json.loads(content)
        data["extraction_method"] = "llm_gemini:gemini-2.0-flash"
        data["field_confidence"] = {
            k: (0.95 if data.get(k) is not None else 0.0)
            for k in ("invoice_number", "invoice_date", "supplier_name", "customer_name", "subtotal", "tax", "total", "currency")
        }
        return ExtractedInvoice.model_validate(data)
    except Exception as exc:
        logger.warning("Gemini extraction failed, falling back to rule-based: %s", exc)
        return None


def extract_invoice_data(
    raw_text: str,
    file_type: str = "pdf",
    structured_rows: list[dict[str, Any]] | None = None,
) -> ExtractedInvoice:
    """Main entry point: uses structured parser for spreadsheets, LLM if configured, else deterministic extractor."""
    if file_type == "spreadsheet" and structured_rows:
        return extract_from_spreadsheet_rows(structured_rows)

    if GEMINI_API_KEY:
        res = _extract_with_gemini(raw_text)
        if res is not None:
            return res

    if OPENAI_API_KEY:
        res = _extract_with_openai(raw_text)
        if res is not None:
            return res

    return extract_rule_based(raw_text)
