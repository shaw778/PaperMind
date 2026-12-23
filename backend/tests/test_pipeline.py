from __future__ import annotations

import os
import sys
import tempfile
import time
from pathlib import Path

import pandas as pd
import pytest
from fastapi.testclient import TestClient
from PIL import Image
from reportlab.pdfgen import canvas

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

# Isolate test database before importing app
_tmp = tempfile.TemporaryDirectory()
os.environ["PAPERMIND_DATA_DIR"] = _tmp.name
os.environ["PAPERMIND_DB_PATH"] = str(Path(_tmp.name) / "test.db")
os.environ["ENABLE_OCR"] = "false"  # Fast unit/API tests; OCR tested explicitly on preprocessing

from app.db import init_db
from app.main import app
from app.schemas import ExtractedInvoice, LineItem
from app.services.extractor import extract_from_spreadsheet_rows, extract_rule_based
from app.services.processor import (
    DocumentProcessingError,
    estimate_image_quality,
    preprocess_image_for_ocr,
    process_document,
)
from app.services.validator import run_cross_verification, validate_invoice

init_db()
client = TestClient(app)


def _make_sample_pdf(path: Path, inv_no: str = "INV-T1", total: float = 110.0) -> Path:
    c = canvas.Canvas(str(path))
    c.drawString(50, 750, "INVOICE")
    c.drawString(50, 725, "Supplier: Test Vendor Corp")
    c.drawString(50, 705, "Bill To: Sample Buyer LLC")
    c.drawString(50, 680, f"Invoice Number: {inv_no}")
    c.drawString(50, 660, "Invoice Date: 2026-04-01")
    c.drawString(50, 640, "Currency: USD")
    c.drawString(50, 610, "Widget Alpha   2   50.00   100.00")
    c.drawString(50, 580, "Subtotal: 100.00")
    c.drawString(50, 560, "Tax: 10.00")
    c.drawString(50, 540, f"Total: {total:.2f}")
    c.save()
    return path


def _wait_for_doc(doc_id: str, timeout: float = 10.0) -> dict:
    deadline = time.time() + timeout
    while time.time() < deadline:
        resp = client.get(f"/api/documents/{doc_id}")
        assert resp.status_code == 200
        data = resp.json()
        if data["status"] in ("completed", "failed"):
            return data
        time.sleep(0.1)
    raise AssertionError(f"Document {doc_id} did not finish processing within {timeout}s")


def test_pdf_processing_and_extraction(tmp_path: Path):
    pdf = _make_sample_pdf(tmp_path / "sample.pdf")
    processed = process_document(pdf)
    assert processed.file_type == "pdf"
    assert processed.page_count == 1
    assert "INV-T1" in processed.raw_text

    extracted = extract_rule_based(processed.raw_text)
    assert extracted.invoice_number == "INV-T1"
    assert extracted.invoice_date == "2026-04-01"
    assert extracted.supplier_name == "Test Vendor Corp"
    assert extracted.customer_name == "Sample Buyer LLC"
    assert extracted.subtotal == 100.0
    assert extracted.tax == 10.0
    assert extracted.total == 110.0
    assert extracted.currency == "USD"
    assert len(extracted.line_items) == 1


def test_no_hallucination_on_missing_fields():
    extracted = extract_rule_based("Simple memo without any invoice numbers or amounts.")
    assert extracted.invoice_number is None
    assert extracted.total is None
    assert extracted.subtotal is None
    assert extracted.tax is None
    assert extracted.currency is None


def test_image_preprocessing_and_quality(tmp_path: Path):
    img = Image.new("RGB", (400, 200), (240, 240, 240))
    q = estimate_image_quality(img)
    assert 0.0 <= q <= 1.0
    enhanced, q2 = preprocess_image_for_ocr(img)
    assert enhanced.size[0] >= 400
    assert q2 == q


def test_spreadsheet_multisheet_xlsx_and_csv(tmp_path: Path):
    xlsx = tmp_path / "multi.xlsx"
    with pd.ExcelWriter(xlsx, engine="openpyxl") as writer:
        pd.DataFrame(
            [
                {
                    "invoice_number": "INV-X1",
                    "invoice_date": "2026-04-02",
                    "supplier_name": "Excel Vendor",
                    "customer_name": "Excel Buyer",
                    "description": "Service A",
                    "quantity": 1,
                    "unit_price": 200.0,
                    "amount": 200.0,
                    "subtotal": 200.0,
                    "tax": 20.0,
                    "total": 220.0,
                    "currency": "USD",
                }
            ]
        ).to_excel(writer, sheet_name="SheetOne", index=False)
        pd.DataFrame([{"note": "Secondary sheet row"}]).to_excel(writer, sheet_name="SheetTwo", index=False)

    processed = process_document(xlsx)
    assert processed.file_type == "spreadsheet"
    assert processed.page_count == 2
    extracted = extract_from_spreadsheet_rows(processed.structured_rows)
    assert extracted.invoice_number == "INV-X1"
    assert extracted.total == 220.0

    csv_path = tmp_path / "test.csv"
    csv_path.write_text("invoice_number,total,currency\nINV-C1,99.50,EUR\n", encoding="utf-8")
    csv_proc = process_document(csv_path)
    assert csv_proc.file_type == "spreadsheet"
    assert csv_proc.structured_rows[0]["invoice_number"] == "INV-C1"


def test_corrupted_and_empty_files_fail_gracefully(tmp_path: Path):
    bad_pdf = tmp_path / "bad.pdf"
    bad_pdf.write_bytes(b"corrupted bytes")
    with pytest.raises(DocumentProcessingError):
        process_document(bad_pdf)

    bad_img = tmp_path / "bad.png"
    bad_img.write_bytes(b"not an image")
    with pytest.raises(DocumentProcessingError):
        process_document(bad_img)

    empty = tmp_path / "empty.csv"
    empty.write_bytes(b"")
    with pytest.raises(DocumentProcessingError):
        process_document(empty)


def test_validation_rules_and_cross_verification():
    inv = ExtractedInvoice(
        invoice_number="INV-BAD",
        invoice_date="2026-04-05",
        supplier_name="Bad Math Co",
        subtotal=100.0,
        tax=10.0,
        total=150.0,  # mismatch
        currency="USD",
        line_items=[LineItem(description="Item", quantity=2, unit_price=40.0, amount=80.0)],
    )
    issues, needs_review = validate_invoice(
        inv,
        existing_invoices=[{"document_id": "other", "invoice_number": "INV-BAD", "supplier_name": "Bad Math Co", "filename": "dup.pdf"}],
    )
    rules = {i.rule for i in issues}
    assert needs_review is True
    assert "total_calculation_mismatch" in rules
    assert "line_items_subtotal_mismatch" in rules
    assert "duplicate_invoice" in rules

    cv = run_cross_verification(
        [
            {"document_id": "d1", "filename": "a.pdf", "file_type": "pdf", "invoice_number": "INV-1", "subtotal": 100.0, "tax": 10.0, "total": 110.0, "invoice_date": "2026-04-01"},
            {"document_id": "d2", "filename": "b.xlsx", "file_type": "spreadsheet", "invoice_number": "INV-1", "subtotal": 100.0, "tax": 10.0, "total": 125.0, "invoice_date": "2026-04-01"},
        ]
    )
    assert len(cv) == 1
    assert cv[0]["match_status"] == "mismatch"


def test_api_upload_search_correction_reprocess_and_metrics(tmp_path: Path):
    health = client.get("/api/health")
    assert health.status_code == 200

    pdf = _make_sample_pdf(tmp_path / "api_inv.pdf", inv_no="INV-API-1", total=110.0)
    bad = tmp_path / "api_bad.pdf"
    bad.write_bytes(b"corrupted pdf payload")

    with pdf.open("rb") as f1, bad.open("rb") as f2:
        up = client.post(
            "/api/documents/upload",
            files=[
                ("files", ("api_inv.pdf", f1, "application/pdf")),
                ("files", ("api_bad.pdf", f2, "application/pdf")),
                ("files", ("unsupported.exe", b"mz", "application/octet-stream")),
            ],
        )
    assert up.status_code == 202
    body = up.json()
    assert len(body["documents"]) == 2
    assert len(body["rejected"]) == 1

    good_id = body["documents"][0]["id"]
    bad_id = body["documents"][1]["id"]

    good_doc = _wait_for_doc(good_id)
    assert good_doc["status"] == "completed"
    assert good_doc["extracted"]["invoice_number"] == "INV-API-1"

    bad_doc = _wait_for_doc(bad_id)
    assert bad_doc["status"] == "failed"

    # Keyword search
    kw = client.get("/api/documents?q=INV-API-1&mode=keyword")
    assert kw.status_code == 200
    assert kw.json()["total"] >= 1

    # Semantic search
    sem = client.get("/api/documents?q=Widget Alpha Vendor&mode=semantic")
    assert sem.status_code == 200
    assert any(i["id"] == good_id for i in sem.json()["items"])

    # Manual correction
    patch = client.patch(
        f"/api/documents/{good_id}/extract",
        json={"total": 110.0, "customer_name": "Updated Buyer Inc", "comment": "Verified with PO"},
    )
    assert patch.status_code == 200
    assert patch.json()["extracted"]["customer_name"] == "Updated Buyer Inc"
    assert patch.json()["extracted"]["is_manually_corrected"] is True

    # Reprocess failed job
    rep = client.post(f"/api/documents/{bad_id}/reprocess")
    assert rep.status_code == 202
    bad_after = _wait_for_doc(bad_id)
    assert bad_after["status"] == "failed"

    # Metrics
    metrics = client.get("/api/metrics")
    assert metrics.status_code == 200
    assert metrics.json()["total_documents"] >= 2
