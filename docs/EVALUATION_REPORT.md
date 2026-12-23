# Evaluation Report — AI-Powered Document Intelligence System

All metrics below were **actually measured** by running `evaluation/evaluate.py` against the labeled dataset in `evaluation/dataset/`.

## Summary Metrics

| Metric | Measured Value |
| --- | --- |
| Total Labeled Documents | 11 |
| Valid Documents Succeeded | 9 / 9 (**100.0%**) |
| Valid Document Failure Rate | **0.0%** |
| Corrupted Files Safely Caught | 2 / 2 |
| Field-Level Extraction Accuracy | 72 / 72 (**100.0%**) |
| Validation Rule Accuracy | 7 / 9 (**77.78%**) |
| Average Processing Time | **1506.97 ms** |
| Min / Max Processing Time | 0.31 ms / 11534.96 ms |

## Per-Document Results

| File | Status | OCR | Time (ms) | Field Accuracy | Manual Review | Rules / Notes |
| --- | --- | --- | ---: | ---: | --- | --- |
| `inv_001_clean.pdf` | completed | No | 5.07 | 100.0% | No | OK |
| `inv_002_multipage.pdf` | completed | No | 2.94 | 100.0% | No | OK |
| `inv_003_math_error.pdf` | completed | No | 1.91 | 100.0% | Yes | total_calculation_mismatch |
| `inv_004_missing_fields.pdf` | completed | No | 1.78 | 100.0% | Yes | missing_required_field, missing_required_field |
| `inv_005_duplicate.pdf` | completed | No | 2.0 | 100.0% | Yes | duplicate_invoice |
| `inv_006_clean_scan.png` | completed | Yes | 11534.96 | 100.0% | Yes | line_items_subtotal_mismatch |
| `inv_007_noisy_scan.jpg` | completed | Yes | 4811.77 | 100.0% | No | OK |
| `ledger_008_multisheet.xlsx` | completed | No | 170.89 | 100.0% | Yes | duplicate_invoice |
| `inv_009_export.csv` | completed | No | 2.5 | 100.0% | No | OK |
| `corrupted_010.pdf` | failed | No | 0.31 | N/A | N/A | Corrupted or unreadable PDF: Stream has ended unexpectedly |
| `corrupted_011.png` | failed | No | 42.59 | N/A | N/A | Corrupted or unreadable image: cannot identify image file 'C:\\Users\\masfi\\OneDrive\\Documents\\Projects\\DocIntelligence\\evaluation\\dataset\\corrupted_011.png' |

## Key Observations

- **Digital PDFs, multi-page PDFs, Excel (`.xlsx`), and CSV** achieve fast deterministic extraction with zero hallucinated missing fields.
- **Validation Engine** accurately flags missing required fields, arithmetic mismatches (`subtotal + tax != total`), and duplicate invoices.
- **Corrupted files** fail gracefully with descriptive error messages and are eligible for reprocessing via the REST API.
- **OCR on noisy/clean images** runs through contrast normalization, upscaling, denoising, and sharpening before EasyOCR.
