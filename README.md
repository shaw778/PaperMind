# AI-Powered Document Intelligence System (`DocIntelligence`)

End-to-end financial document processing platform built for automated ingestion, OCR, structured AI/NLP extraction, validation, cross-verification (**PDF ↔ PDF** and **PDF ↔ Excel/CSV**), keyword & semantic search, and manual review.

## Features

- **Task 1 — Document Processing (`backend/app/services/processor.py`)**
  - Supports **PDF** (digital & scanned multi-page), **JPG, PNG, TIFF** (multi-frame), **XLSX, XLS** (multi-sheet), and **CSV**.
  - Image preprocessing pipeline (EXIF orientation, upscaling, autocontrast, median denoising, sharpening, quality scoring) before **EasyOCR**.
  - Graceful handling of corrupted, encrypted, and empty files (marked `failed` with clear error messages and eligible for reprocessing).
- **Task 2 — AI Information Extraction (`backend/app/services/extractor.py`)**
  - Extracts `invoice_number`, `invoice_date`, `supplier_name`, `customer_name`, `subtotal`, `tax`, `total`, `currency`, and `line_items` with per-field confidence scores.
  - **Strict no-hallucination policy:** missing or uncertain values return `null`.
  - Dual-mode: uses **Gemini** or **OpenAI** LLM API when `GEMINI_API_KEY` or `OPENAI_API_KEY` is set; automatically uses the deterministic NLP/regex & structured spreadsheet parser offline.
- **Task 3 — Data Validation & Cross-Verification (`backend/app/services/validator.py`)**
  - Detects missing required fields, invalid/negative numeric values, implausible dates, line-item math mismatches, `subtotal + tax != total`, and duplicate invoices.
  - Cross-verifies matching `invoice_number` records across documents (**PDF ↔ PDF** and **PDF ↔ Excel/CSV**) and flags discrepancies.
- **Task 4 — REST API & Background Queue (`backend/app/main.py`, `backend/app/services/worker.py`)**
  - Async background processing via worker thread pool so uploads return `202 Accepted` immediately.
  - Endpoints for upload, listing/filtering/search, inspection, manual corrections, failed-job reprocessing, deletion, cross-verification, and live metrics.
- **Task 5 — Database & Search (`backend/app/db.py`, `backend/app/services/search.py`)**
  - SQLite (WAL mode) storing document metadata, per-page text/rows, extracted invoices, validation issues, processing audit history, and cross-verification pairs.
  - **Keyword filtering** and **semantic vector search** (TF-IDF word/bigram cosine similarity index, swappable for pgvector/LLM embeddings).
- **Task 6 — React Dashboard (`frontend/src/App.jsx`)**
  - Drag-and-drop multi-file upload, live progress polling, keyword/semantic search, filters, inspection drawer, manual correction form, retry button for failed jobs, cross-verification view, and KPI metrics tab.
- **Task 7 — Automated Testing & Labeled Evaluation (`backend/tests/`, `evaluation/`)**
  - Automated `pytest` suite covering all pipelines, failure cases, validation rules, and REST endpoints.
  - Reproducible labeled dataset evaluation generating actual measured metrics in [docs/EVALUATION_REPORT.md](docs/EVALUATION_REPORT.md).

## Quick Start

### 1. Backend API
```bash
cd backend
pip install -r requirements.txt
uvicorn app.main:app --reload --port 8000
```
API docs: `http://127.0.0.1:8000/docs`

Optional LLM environment variables (works offline without them):
```bash
# Either one enables LLM extraction with automatic fallback to rule-based extraction
set GEMINI_API_KEY=your_key_here
# or
set OPENAI_API_KEY=your_key_here
```

### 2. Frontend UI
```bash
cd frontend
npm install
npm run dev
```
Open `http://localhost:5173`. Vite proxies `/api` requests to `http://127.0.0.1:8000`.

### 3. Tests & Labeled Evaluation
```bash
# Run automated tests (from project root)
python -m pytest backend/tests/test_pipeline.py -v

# Regenerate labeled dataset and run evaluation report
python evaluation/generate_dataset.py
python evaluation/evaluate.py
```

## REST API Summary

| Method | Endpoint | Description |
| --- | --- | --- |
| `GET` | `/api/health` | Health check |
| `POST` | `/api/documents/upload` | Upload multiple files (`multipart/form-data`); queues background jobs |
| `GET` | `/api/documents` | List/search documents (`q`, `mode=keyword\|semantic`, `status`, `file_type`, `needs_review`) |
| `GET` | `/api/documents/{id}` | Full document details, raw text, extracted JSON, issues, history |
| `PATCH` | `/api/documents/{id}/extract` | Save manual corrections, re-run validation & search index |
| `POST` | `/api/documents/{id}/reprocess` | Requeue a failed or completed document |
| `DELETE` | `/api/documents/{id}` | Delete document and stored file |
| `POST` | `/api/cross-verify` | Run PDF ↔ PDF and PDF ↔ Excel cross-verification |
| `GET` | `/api/cross-verify` | Retrieve cross-verification matches and discrepancies |
| `GET` | `/api/metrics` | Live processing metrics (success/failure rates, latency, counts) |

## Design Decisions

- **SQLite (WAL) + ThreadPoolExecutor by default** so the entire application runs locally with zero external infrastructure dependencies (Docker/Postgres/Redis not required to evaluate).
- For production scale (thousands of daily multi-page PDFs), [docker-compose.yml](docker-compose.yml) outlines the drop-in **PostgreSQL + pgvector + Redis** topology.
- **EasyOCR (CPU)** was chosen over Tesseract because it ships as a pure Python package without requiring a separate native binary install, while image preprocessing improves readability on noisy scans.

## Deliverables Index

- [Architecture & Database Schema](docs/ARCHITECTURE.md)
- [Measured Evaluation Report](docs/EVALUATION_REPORT.md)
- [AI Prompts & Development Disclosure](docs/AI_PROMPTS.md)
- [Walkthrough Recording Script](docs/WALKTHROUGH_SCRIPT.md)
