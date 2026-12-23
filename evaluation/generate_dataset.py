"""Generate a realistic labeled test dataset for DocIntelligence evaluation."""
from __future__ import annotations

import csv
import json
from pathlib import Path

import numpy as np
import pandas as pd
from PIL import Image, ImageDraw, ImageFont
from reportlab.lib.pagesizes import letter
from reportlab.pdfgen import canvas

OUT_DIR = Path(__file__).resolve().parent / "dataset"


def _load_font(size: int = 24) -> ImageFont.FreeTypeFont | ImageFont.ImageFont:
    for candidate in (
        "C:/Windows/Fonts/arial.ttf",
        "C:/Windows/Fonts/consola.ttf",
        "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf",
    ):
        if Path(candidate).exists():
            try:
                return ImageFont.truetype(candidate, size)
            except Exception:
                pass
    return ImageFont.load_default()


def _create_pdf_invoice(
    path: Path,
    inv_no: str,
    inv_date: str,
    supplier: str,
    customer: str,
    currency: str,
    items: list[tuple[str, float, float, float]],
    subtotal: float | None,
    tax: float | None,
    total: float | None,
    extra_page: bool = False,
) -> None:
    c = canvas.Canvas(str(path), pagesize=letter)
    y = 750
    c.setFont("Helvetica-Bold", 18)
    c.drawString(50, y, "INVOICE")
    y -= 30
    c.setFont("Helvetica", 11)
    c.drawString(50, y, f"Supplier: {supplier}")
    y -= 18
    c.drawString(50, y, f"Bill To: {customer}")
    y -= 24
    if inv_no:
        c.drawString(50, y, f"Invoice Number: {inv_no}")
        y -= 18
    if inv_date:
        c.drawString(50, y, f"Invoice Date: {inv_date}")
        y -= 18
    if currency:
        c.drawString(50, y, f"Currency: {currency}")
        y -= 24

    c.setFont("Helvetica-Bold", 10)
    c.drawString(50, y, "Description   Qty   Unit Price   Amount")
    y -= 16
    c.setFont("Helvetica", 10)
    for desc, qty, price, amt in items:
        c.drawString(50, y, f"{desc}   {qty:g}   {price:.2f}   {amt:.2f}")
        y -= 16

    y -= 16
    c.setFont("Helvetica-Bold", 11)
    if subtotal is not None:
        c.drawString(50, y, f"Subtotal: {subtotal:.2f}")
        y -= 18
    if tax is not None:
        c.drawString(50, y, f"Tax: {tax:.2f}")
        y -= 18
    if total is not None:
        c.drawString(50, y, f"Total: {total:.2f}")
        y -= 18

    if extra_page:
        c.showPage()
        c.setFont("Helvetica-Bold", 12)
        c.drawString(50, 740, "Terms and Conditions")
        c.setFont("Helvetica", 10)
        c.drawString(50, 715, "Payment due within 30 days of invoice date via wire transfer.")
        c.drawString(50, 695, f"Reference: {inv_no or 'N/A'}")
    c.save()


def _create_image_invoice(
    path: Path,
    inv_no: str,
    inv_date: str,
    supplier: str,
    customer: str,
    currency: str,
    subtotal: float,
    tax: float,
    total: float,
    low_quality: bool = False,
) -> None:
    w, h = 1100, 780
    bg = 235 if low_quality else 255
    img = Image.new("RGB", (w, h), (bg, bg, bg))
    draw = ImageDraw.Draw(img)
    font_lg = _load_font(36)
    font_md = _load_font(26)
    ink = (75, 75, 75) if low_quality else (15, 15, 15)

    lines = [
        ("INVOICE", font_lg),
        (f"Supplier: {supplier}", font_md),
        (f"Bill To: {customer}", font_md),
        (f"Invoice Number: {inv_no}", font_md),
        (f"Invoice Date: {inv_date}", font_md),
        (f"Currency: {currency}", font_md),
        ("", font_md),
        ("Cloud Hosting Package   1   500.00   500.00", font_md),
        ("Support Retainer   2   150.00   300.00", font_md),
        ("", font_md),
        (f"Subtotal: {subtotal:.2f}", font_md),
        (f"Tax: {tax:.2f}", font_md),
        (f"Total: {total:.2f}", font_md),
    ]
    y = 45
    for text, fnt in lines:
        if text:
            draw.text((60, y), text, fill=ink, font=fnt)
        y += 50

    if low_quality:
        # Simulate scan noise & slight blur
        arr = np.asarray(img, dtype=np.int16)
        rng = np.random.default_rng(42)
        noise = rng.integers(-18, 18, size=arr.shape, dtype=np.int16)
        noisy = np.clip(arr + noise, 0, 255).astype(np.uint8)
        img = Image.fromarray(noisy)

    img.save(str(path))


def generate() -> dict:
    OUT_DIR.mkdir(parents=True, exist_ok=True)

    # 1. Clean single-page digital PDF
    _create_pdf_invoice(
        OUT_DIR / "inv_001_clean.pdf",
        inv_no="INV-2026-001",
        inv_date="2026-03-10",
        supplier="Acme Logistics Ltd",
        customer="Northstar Retail Inc",
        currency="USD",
        items=[
            ("Freight Delivery", 2, 250.00, 500.00),
            ("Warehouse Handling", 5, 40.00, 200.00),
        ],
        subtotal=700.00,
        tax=70.00,
        total=770.00,
    )

    # 2. Multi-page digital PDF
    _create_pdf_invoice(
        OUT_DIR / "inv_002_multipage.pdf",
        inv_no="INV-2026-002",
        inv_date="2026-03-14",
        supplier="Summit Cloud Corp",
        customer="Evergreen Foods LLC",
        currency="USD",
        items=[
            ("GPU Compute Cluster", 10, 120.00, 1200.00),
            ("Managed Storage", 4, 75.00, 300.00),
        ],
        subtotal=1500.00,
        tax=150.00,
        total=1650.00,
        extra_page=True,
    )

    # 3. Digital PDF with tax/total mismatch (validation must flag)
    _create_pdf_invoice(
        OUT_DIR / "inv_003_math_error.pdf",
        inv_no="INV-2026-003",
        inv_date="2026-03-18",
        supplier="Delta Office Supplies",
        customer="Bluewave Tech",
        currency="USD",
        items=[("Standing Desk", 2, 300.00, 600.00)],
        subtotal=600.00,
        tax=60.00,
        total=695.00,  # Wrong! Expected 660.00
    )

    # 4. Digital PDF with missing required fields (invoice_number & total missing)
    _create_pdf_invoice(
        OUT_DIR / "inv_004_missing_fields.pdf",
        inv_no="",
        inv_date="2026-03-20",
        supplier="Papertrail Services",
        customer="Horizon Corp",
        currency="EUR",
        items=[("Consulting Hours", 3, 100.00, 300.00)],
        subtotal=300.00,
        tax=None,
        total=None,
    )

    # 5. Duplicate invoice PDF (matches INV-2026-001)
    _create_pdf_invoice(
        OUT_DIR / "inv_005_duplicate.pdf",
        inv_no="INV-2026-001",
        inv_date="2026-03-10",
        supplier="Acme Logistics Ltd",
        customer="Northstar Retail Inc",
        currency="USD",
        items=[
            ("Freight Delivery", 2, 250.00, 500.00),
            ("Warehouse Handling", 5, 40.00, 200.00),
        ],
        subtotal=700.00,
        tax=70.00,
        total=770.00,
    )

    # 6. Clean PNG invoice (OCR)
    _create_image_invoice(
        OUT_DIR / "inv_006_clean_scan.png",
        inv_no="INV-2026-006",
        inv_date="2026-03-22",
        supplier="Apex Hosting Inc",
        customer="Vertex Labs",
        currency="USD",
        subtotal=800.00,
        tax=80.00,
        total=880.00,
        low_quality=False,
    )

    # 7. Poor quality noisy JPG scan (OCR preprocessing)
    _create_image_invoice(
        OUT_DIR / "inv_007_noisy_scan.jpg",
        inv_no="INV-2026-007",
        inv_date="2026-03-25",
        supplier="Orion Security Co",
        customer="Metro Health",
        currency="USD",
        subtotal=800.00,
        tax=80.00,
        total=880.00,
        low_quality=True,
    )

    # 8. Multi-sheet Excel workbook (matches INV-2026-001 & has mismatch for INV-2026-002)
    xlsx_path = OUT_DIR / "ledger_008_multisheet.xlsx"
    with pd.ExcelWriter(xlsx_path, engine="openpyxl") as writer:
        pd.DataFrame(
            [
                {
                    "invoice_number": "INV-2026-001",
                    "invoice_date": "2026-03-10",
                    "supplier_name": "Acme Logistics Ltd",
                    "customer_name": "Northstar Retail Inc",
                    "description": "Freight Delivery",
                    "quantity": 2,
                    "unit_price": 250.00,
                    "amount": 500.00,
                    "subtotal": 700.00,
                    "tax": 70.00,
                    "total": 770.00,
                    "currency": "USD",
                },
                {
                    "invoice_number": "INV-2026-001",
                    "invoice_date": "2026-03-10",
                    "supplier_name": "Acme Logistics Ltd",
                    "customer_name": "Northstar Retail Inc",
                    "description": "Warehouse Handling",
                    "quantity": 5,
                    "unit_price": 40.00,
                    "amount": 200.00,
                    "subtotal": 700.00,
                    "tax": 70.00,
                    "total": 770.00,
                    "currency": "USD",
                },
            ]
        ).to_excel(writer, sheet_name="March_Matched", index=False)

        pd.DataFrame(
            [
                {
                    "invoice_number": "INV-2026-002",
                    "invoice_date": "2026-03-14",
                    "supplier_name": "Summit Cloud Corp",
                    "customer_name": "Evergreen Foods LLC",
                    "description": "Cloud Package",
                    "quantity": 1,
                    "unit_price": 1500.00,
                    "amount": 1500.00,
                    "subtotal": 1500.00,
                    "tax": 150.00,
                    "total": 1600.00,  # Intentional discrepancy vs PDF (1650.00)
                    "currency": "USD",
                }
            ]
        ).to_excel(writer, sheet_name="Discrepancies", index=False)

    # 9. CSV invoice file
    csv_path = OUT_DIR / "inv_009_export.csv"
    with csv_path.open("w", newline="", encoding="utf-8") as f:
        w = csv.writer(f)
        w.writerow(
            [
                "invoice_number", "invoice_date", "supplier_name", "customer_name",
                "description", "quantity", "unit_price", "amount",
                "subtotal", "tax", "total", "currency",
            ]
        )
        w.writerow(
            [
                "INV-2026-009", "2026-03-28", "GreenLeaf Packaging", "Urban Mart",
                "Biodegradable Boxes", 100, 2.50, 250.00,
                250.00, 25.00, 275.00, "USD",
            ]
        )

    # 10. Corrupted PDF (failure scenario)
    (OUT_DIR / "corrupted_010.pdf").write_bytes(b"%PDF-1.4 NOT A REAL PDF CONTENT %%%")

    # 11. Corrupted image (failure scenario)
    (OUT_DIR / "corrupted_011.png").write_bytes(b"THIS IS NOT A PNG FILE")

    ground_truth = {
        "inv_001_clean.pdf": {
            "expected_status": "completed",
            "expected_review": False,
            "fields": {
                "invoice_number": "INV-2026-001",
                "invoice_date": "2026-03-10",
                "supplier_name": "Acme Logistics Ltd",
                "customer_name": "Northstar Retail Inc",
                "subtotal": 700.00,
                "tax": 70.00,
                "total": 770.00,
                "currency": "USD",
            },
        },
        "inv_002_multipage.pdf": {
            "expected_status": "completed",
            "expected_review": False,
            "fields": {
                "invoice_number": "INV-2026-002",
                "invoice_date": "2026-03-14",
                "supplier_name": "Summit Cloud Corp",
                "customer_name": "Evergreen Foods LLC",
                "subtotal": 1500.00,
                "tax": 150.00,
                "total": 1650.00,
                "currency": "USD",
            },
        },
        "inv_003_math_error.pdf": {
            "expected_status": "completed",
            "expected_review": True,
            "expected_rule": "total_calculation_mismatch",
            "fields": {
                "invoice_number": "INV-2026-003",
                "invoice_date": "2026-03-18",
                "supplier_name": "Delta Office Supplies",
                "customer_name": "Bluewave Tech",
                "subtotal": 600.00,
                "tax": 60.00,
                "total": 695.00,
                "currency": "USD",
            },
        },
        "inv_004_missing_fields.pdf": {
            "expected_status": "completed",
            "expected_review": True,
            "expected_rule": "missing_required_field",
            "fields": {
                "invoice_number": None,
                "invoice_date": "2026-03-20",
                "supplier_name": "Papertrail Services",
                "customer_name": "Horizon Corp",
                "subtotal": 300.00,
                "tax": None,
                "total": None,
                "currency": "EUR",
            },
        },
        "inv_005_duplicate.pdf": {
            "expected_status": "completed",
            "expected_review": True,
            "expected_rule": "duplicate_invoice",
            "fields": {
                "invoice_number": "INV-2026-001",
                "invoice_date": "2026-03-10",
                "supplier_name": "Acme Logistics Ltd",
                "customer_name": "Northstar Retail Inc",
                "subtotal": 700.00,
                "tax": 70.00,
                "total": 770.00,
                "currency": "USD",
            },
        },
        "inv_006_clean_scan.png": {
            "expected_status": "completed",
            "expected_review": False,
            "fields": {
                "invoice_number": "INV-2026-006",
                "invoice_date": "2026-03-22",
                "supplier_name": "Apex Hosting Inc",
                "customer_name": "Vertex Labs",
                "subtotal": 800.00,
                "tax": 80.00,
                "total": 880.00,
                "currency": "USD",
            },
        },
        "inv_007_noisy_scan.jpg": {
            "expected_status": "completed",
            "expected_review": False,
            "fields": {
                "invoice_number": "INV-2026-007",
                "invoice_date": "2026-03-25",
                "supplier_name": "Orion Security Co",
                "customer_name": "Metro Health",
                "subtotal": 800.00,
                "tax": 80.00,
                "total": 880.00,
                "currency": "USD",
            },
        },
        "ledger_008_multisheet.xlsx": {
            "expected_status": "completed",
            "expected_review": False,
            "fields": {
                "invoice_number": "INV-2026-001",
                "invoice_date": "2026-03-10",
                "supplier_name": "Acme Logistics Ltd",
                "customer_name": "Northstar Retail Inc",
                "subtotal": 700.00,
                "tax": 70.00,
                "total": 770.00,
                "currency": "USD",
            },
        },
        "inv_009_export.csv": {
            "expected_status": "completed",
            "expected_review": False,
            "fields": {
                "invoice_number": "INV-2026-009",
                "invoice_date": "2026-03-28",
                "supplier_name": "GreenLeaf Packaging",
                "customer_name": "Urban Mart",
                "subtotal": 250.00,
                "tax": 25.00,
                "total": 275.00,
                "currency": "USD",
            },
        },
        "corrupted_010.pdf": {"expected_status": "failed"},
        "corrupted_011.png": {"expected_status": "failed"},
    }

    gt_path = OUT_DIR / "ground_truth.json"
    gt_path.write_text(json.dumps(ground_truth, indent=2), encoding="utf-8")
    print(f"Generated {len(ground_truth)} labeled documents in {OUT_DIR}")
    return ground_truth


if __name__ == "__main__":
    generate()
