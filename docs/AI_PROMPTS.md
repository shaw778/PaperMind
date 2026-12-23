# AI Prompts & Development Disclosure

## 1. Runtime Extraction Prompt (`backend/app/services/extractor.py`)

Used whenever `GEMINI_API_KEY` or `OPENAI_API_KEY` is configured:

```text
You are a precise financial document information extraction engine.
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
2. Output JSON only, with no markdown fences or commentary.
```

## 2. Offline Fallback Extraction

When no LLM API key is provided (or if an API call fails), the system uses:
- **Spreadsheet Parser** (`extract_from_spreadsheet_rows`) for `.xlsx`, `.xls`, and `.csv` with header-synonym mapping.
- **Deterministic NLP/Regex Extractor** (`extract_rule_based`) for PDF/OCR text with strict label matching and `null` defaults for missing values.

## 3. AI-Assisted Development Disclosure

This project was developed with AI coding assistant support (Google Antigravity) to accelerate scaffolding of the FastAPI backend, React dashboard, documentation, synthetic labeled dataset generator, and automated tests. All extraction accuracy, OCR, processing latency, and validation metrics reported in [EVALUATION_REPORT.md](EVALUATION_REPORT.md) were measured directly by executing the automated test suite and `evaluation/evaluate.py` locally.
