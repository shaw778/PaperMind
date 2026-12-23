# Walkthrough Recording Script (3–4 Minutes)

1. **Overview & Architecture (30s)**
   - Briefly show `README.md` and `docs/ARCHITECTURE.md` (multi-format ingestion → OCR/PDF/Excel → extraction → validation/cross-verify → search → React UI).
2. **Multi-File Upload & Background Processing (45s)**
   - Open `http://localhost:5173`.
   - Drag and drop sample files from `evaluation/dataset/` (`inv_001_clean.pdf`, `inv_002_multipage.pdf`, `inv_003_math_error.pdf`, `inv_004_missing_fields.pdf`, `inv_005_duplicate.pdf`, `inv_006_clean_scan.png`, `ledger_008_multisheet.xlsx`, `corrupted_010.pdf`).
   - Show live progress indicators transitioning from `queued` → `processing` → `completed` / `failed`.
3. **Inspection, Validation & Manual Correction (60s)**
   - Inspect `inv_003_math_error.pdf` to show `total_calculation_mismatch` flagged automatically.
   - Edit `total` from `695.00` to `660.00`, add a comment, click **Save Correction & Re-Validate** — show it turn **Valid** and appear in Processing History.
   - Show `corrupted_010.pdf` failing gracefully with a **Retry** button.
4. **Search (Keyword & Semantic) (30s)**
   - Search `INV-2026-001` in **Keyword** mode.
   - Switch to **Semantic (Vector)** mode and search `cloud hosting invoice` to show ranked similarity scores.
5. **Cross-Verification (PDF ↔ PDF & PDF ↔ Excel) (30s)**
   - Open **Cross-Verify** tab and click **Run Cross-Verification**.
   - Show `INV-2026-001` matched and `INV-2026-002` flagged for total discrepancy (`1650.00` PDF vs `1600.00` Excel).
6. **Tests & Measured Evaluation (30s)**
   - Run `python -m pytest backend/tests/test_pipeline.py -v` and show `docs/EVALUATION_REPORT.md` (100% valid doc success rate, 100% field extraction accuracy with EasyOCR).
