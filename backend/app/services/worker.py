from __future__ import annotations

import json
import logging
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Any

from ..config import MAX_WORKERS
from ..db import db_session, log_history, parse_json_field, utc_now_iso
from .extractor import extract_invoice_data
from .processor import DocumentProcessingError, process_document
from .search import search_index
from .validator import run_cross_verification, validate_invoice

logger = logging.getLogger(__name__)

_executor = ThreadPoolExecutor(max_workers=MAX_WORKERS, thread_name_prefix="papermind-worker")


def refresh_search_index() -> int:
    with db_session() as conn:
        rows = conn.execute(
            """
            SELECT d.id, d.filename, d.raw_text,
                   e.invoice_number, e.supplier_name, e.customer_name, e.currency
            FROM documents d
            LEFT JOIN extracted_invoices e ON e.document_id = d.id
            WHERE d.status = 'completed'
            """
        ).fetchall()
        docs = [dict(r) for r in rows]
        count = search_index.rebuild(docs)
        conn.execute(
            """
            INSERT INTO search_index_meta (id, updated_at, doc_count)
            VALUES (1, ?, ?)
            ON CONFLICT(id) DO UPDATE SET updated_at=excluded.updated_at, doc_count=excluded.doc_count
            """,
            (utc_now_iso(), count),
        )
        return count


def _load_existing_invoices(conn: Any) -> list[dict[str, Any]]:
    rows = conn.execute(
        """
        SELECT e.document_id, e.invoice_number, e.supplier_name, e.invoice_date,
               e.subtotal, e.tax, e.total, d.filename, d.file_type
        FROM extracted_invoices e
        JOIN documents d ON d.id = e.document_id
        WHERE d.status = 'completed'
        """
    ).fetchall()
    return [dict(r) for r in rows]


def _update_progress(doc_id: str, status: str, progress: int, event: str | None = None, details: str | None = None) -> None:
    with db_session() as conn:
        conn.execute(
            "UPDATE documents SET status = ?, progress = ?, updated_at = ? WHERE id = ?",
            (status, progress, utc_now_iso(), doc_id),
        )
        if event:
            log_history(conn, doc_id, event, status, details)


def execute_document_job(doc_id: str) -> None:
    start = time.perf_counter()
    with db_session() as conn:
        doc = conn.execute("SELECT * FROM documents WHERE id = ?", (doc_id,)).fetchone()
        if not doc:
            return
        stored_path = Path(doc["stored_path"])
        file_ext = doc["file_ext"]

    try:
        _update_progress(doc_id, "processing", 15, "processing_started", f"Started parsing {stored_path.name}")

        # Task 1: Document Processing (PDF / OCR / Spreadsheet)
        processed = process_document(stored_path, ext=file_ext)
        _update_progress(
            doc_id,
            "processing",
            55,
            "text_extracted",
            f"Extracted {processed.page_count} page(s)/sheet(s), ocr_used={processed.ocr_used}",
        )

        # Task 2: AI Information Extraction
        extracted = extract_invoice_data(
            raw_text=processed.raw_text,
            file_type=processed.file_type,
            structured_rows=processed.structured_rows,
        )
        _update_progress(
            doc_id,
            "processing",
            80,
            "information_extracted",
            f"Extracted via {extracted.extraction_method} (invoice={extracted.invoice_number})",
        )

        # Task 3: Data Validation
        with db_session() as conn:
            existing = _load_existing_invoices(conn)
            issues, needs_review = validate_invoice(extracted, existing_invoices=existing, current_doc_id=doc_id)

            # Persist pages
            conn.execute("DELETE FROM document_pages WHERE document_id = ?", (doc_id,))
            for p in processed.pages:
                conn.execute(
                    """
                    INSERT INTO document_pages (
                        document_id, page_number, source_label, extraction_method,
                        text_content, quality_score, structured_rows_json
                    ) VALUES (?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        doc_id,
                        p.page_number,
                        p.source_label,
                        p.extraction_method,
                        p.text_content,
                        p.quality_score,
                        json.dumps(p.structured_rows) if p.structured_rows else None,
                    ),
                )

            # Persist extracted invoice
            now = utc_now_iso()
            conn.execute(
                """
                INSERT INTO extracted_invoices (
                    document_id, invoice_number, invoice_date, supplier_name, customer_name,
                    subtotal, tax, total, currency, line_items_json, field_confidence_json,
                    extraction_method, notes, is_manually_corrected, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 0, ?)
                ON CONFLICT(document_id) DO UPDATE SET
                    invoice_number=excluded.invoice_number,
                    invoice_date=excluded.invoice_date,
                    supplier_name=excluded.supplier_name,
                    customer_name=excluded.customer_name,
                    subtotal=excluded.subtotal,
                    tax=excluded.tax,
                    total=excluded.total,
                    currency=excluded.currency,
                    line_items_json=excluded.line_items_json,
                    field_confidence_json=excluded.field_confidence_json,
                    extraction_method=excluded.extraction_method,
                    notes=excluded.notes,
                    is_manually_corrected=0,
                    updated_at=excluded.updated_at
                """,
                (
                    doc_id,
                    extracted.invoice_number,
                    extracted.invoice_date,
                    extracted.supplier_name,
                    extracted.customer_name,
                    extracted.subtotal,
                    extracted.tax,
                    extracted.total,
                    extracted.currency,
                    json.dumps([li.model_dump() for li in extracted.line_items]),
                    json.dumps(extracted.field_confidence),
                    extracted.extraction_method,
                    extracted.notes,
                    now,
                ),
            )

            # Persist validation issues + processing warnings
            conn.execute("DELETE FROM validation_issues WHERE document_id = ?", (doc_id,))
            for issue in issues:
                conn.execute(
                    """
                    INSERT INTO validation_issues (document_id, rule, severity, field, message, created_at)
                    VALUES (?, ?, ?, ?, ?, ?)
                    """,
                    (doc_id, issue.rule, issue.severity, issue.field, issue.message, now),
                )
            for w in processed.warnings:
                conn.execute(
                    """
                    INSERT INTO validation_issues (document_id, rule, severity, field, message, created_at)
                    VALUES (?, ?, ?, ?, ?, ?)
                    """,
                    (doc_id, "processing_warning", "warning", None, w, now),
                )

            elapsed_ms = round((time.perf_counter() - start) * 1000.0, 2)
            conn.execute(
                """
                UPDATE documents
                SET status = 'completed',
                    progress = 100,
                    page_count = ?,
                    raw_text = ?,
                    ocr_used = ?,
                    needs_manual_review = ?,
                    processing_time_ms = ?,
                    error_message = NULL,
                    updated_at = ?
                WHERE id = ?
                """,
                (
                    processed.page_count,
                    processed.raw_text,
                    1 if processed.ocr_used else 0,
                    1 if needs_review else 0,
                    elapsed_ms,
                    now,
                    doc_id,
                ),
            )
            log_history(
                conn,
                doc_id,
                "processing_completed",
                "completed",
                f"Done in {elapsed_ms:.1f} ms; issues={len(issues)}, needs_review={needs_review}",
            )

        refresh_search_index()

    except DocumentProcessingError as exc:
        elapsed_ms = round((time.perf_counter() - start) * 1000.0, 2)
        with db_session() as conn:
            conn.execute(
                """
                UPDATE documents
                SET status = 'failed', progress = 100, processing_time_ms = ?,
                    error_message = ?, updated_at = ?
                WHERE id = ?
                """,
                (elapsed_ms, str(exc), utc_now_iso(), doc_id),
            )
            log_history(conn, doc_id, "processing_failed", "failed", str(exc))
    except Exception as exc:
        elapsed_ms = round((time.perf_counter() - start) * 1000.0, 2)
        logger.exception("Unexpected error processing document %s", doc_id)
        with db_session() as conn:
            conn.execute(
                """
                UPDATE documents
                SET status = 'failed', progress = 100, processing_time_ms = ?,
                    error_message = ?, updated_at = ?
                WHERE id = ?
                """,
                (elapsed_ms, f"Unexpected error: {exc}", utc_now_iso(), doc_id),
            )
            log_history(conn, doc_id, "processing_failed", "failed", str(exc))


def enqueue_document(doc_id: str) -> None:
    _executor.submit(execute_document_job, doc_id)


def _load_cross_verification_records(conn: Any) -> list[dict[str, Any]]:
    records = _load_existing_invoices(conn)
    seen_keys = {
        (r["document_id"], (r.get("invoice_number") or "").strip().upper())
        for r in records
        if r.get("invoice_number")
    }

    # Expand multi-invoice spreadsheet sheets so every invoice row participates in reconciliation
    sheet_rows = conn.execute(
        """
        SELECT dp.document_id, dp.source_label, dp.structured_rows_json, d.filename, d.file_type
        FROM document_pages dp
        JOIN documents d ON d.id = dp.document_id
        WHERE d.status = 'completed' AND d.file_type = 'spreadsheet' AND dp.structured_rows_json IS NOT NULL
        """
    ).fetchall()

    def _pick(row: dict[str, Any], candidates: list[str]) -> Any:
        lower_map = {str(k).lower().strip(): v for k, v in row.items()}
        for c in candidates:
            if c in lower_map and lower_map[c] not in (None, ""):
                return lower_map[c]
        for k, v in lower_map.items():
            for c in candidates:
                if c in k and v not in (None, ""):
                    return v
        return None

    for sr in sheet_rows:
        parsed_rows = parse_json_field(sr["structured_rows_json"], [])
        for row in parsed_rows:
            inv_num = _pick(row, ["invoice_number", "invoice no", "invoice #", "inv_no", "invoice_id"])
            if not inv_num:
                continue
            inv_norm = str(inv_num).strip().upper()
            key = (sr["document_id"], inv_norm)
            if key in seen_keys:
                continue
            seen_keys.add(key)

            def _to_float(val: Any) -> float | None:
                try:
                    return float(val) if val not in (None, "") else None
                except (TypeError, ValueError):
                    return None

            inv_date = _pick(row, ["invoice_date", "date", "inv_date", "issue_date"])
            records.append(
                {
                    "document_id": sr["document_id"],
                    "filename": f"{sr['filename']} ({sr['source_label']})",
                    "file_type": sr["file_type"],
                    "invoice_number": inv_norm,
                    "invoice_date": str(inv_date).strip() if inv_date else None,
                    "subtotal": _to_float(_pick(row, ["subtotal", "sub_total", "net_amount"])),
                    "tax": _to_float(_pick(row, ["tax", "vat", "gst", "tax_amount"])),
                    "total": _to_float(_pick(row, ["total", "grand_total", "total_amount", "amount_due"])),
                }
            )
    return records


def run_and_store_cross_verification() -> list[dict[str, Any]]:
    with db_session() as conn:
        records = _load_cross_verification_records(conn)
        results = run_cross_verification(records)
        now = utc_now_iso()
        conn.execute("DELETE FROM cross_verifications")
        for r in results:
            conn.execute(
                """
                INSERT INTO cross_verifications (
                    source_document_id, target_document_id, invoice_number,
                    pair_type, match_status, discrepancies_json, created_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    r["source_document_id"],
                    r["target_document_id"],
                    r["invoice_number"],
                    r["pair_type"],
                    r["match_status"],
                    json.dumps(r["discrepancies"]),
                    now,
                ),
            )
        return results


def get_full_document_dict(doc_id: str) -> dict[str, Any] | None:
    with db_session() as conn:
        doc_row = conn.execute("SELECT * FROM documents WHERE id = ?", (doc_id,)).fetchone()
        if not doc_row:
            return None
        doc = dict(doc_row)
        doc["ocr_used"] = bool(doc["ocr_used"])
        doc["needs_manual_review"] = bool(doc["needs_manual_review"])
        doc.pop("stored_path", None)

        inv_row = conn.execute(
            "SELECT * FROM extracted_invoices WHERE document_id = ?", (doc_id,)
        ).fetchone()
        if inv_row:
            inv = dict(inv_row)
            inv["line_items"] = parse_json_field(inv.pop("line_items_json", None), [])
            inv["field_confidence"] = parse_json_field(inv.pop("field_confidence_json", None), {})
            inv["is_manually_corrected"] = bool(inv["is_manually_corrected"])
            doc["extracted"] = inv
        else:
            doc["extracted"] = None

        pages = conn.execute(
            "SELECT page_number, source_label, extraction_method, text_content, quality_score, structured_rows_json "
            "FROM document_pages WHERE document_id = ? ORDER BY page_number",
            (doc_id,),
        ).fetchall()
        doc["pages"] = [
            {
                **dict(p),
                "structured_rows": parse_json_field(p["structured_rows_json"], None),
            }
            for p in pages
        ]
        for p in doc["pages"]:
            p.pop("structured_rows_json", None)

        issues = conn.execute(
            "SELECT id, rule, severity, field, message, created_at FROM validation_issues "
            "WHERE document_id = ? ORDER BY severity ASC, id ASC",
            (doc_id,),
        ).fetchall()
        doc["validation_issues"] = [dict(i) for i in issues]

        history = conn.execute(
            "SELECT id, event, status, details, actor, created_at FROM processing_history "
            "WHERE document_id = ? ORDER BY id DESC",
            (doc_id,),
        ).fetchall()
        doc["processing_history"] = [dict(h) for h in history]

        matches = conn.execute(
            """
            SELECT cv.*, sd.filename AS source_filename, td.filename AS target_filename
            FROM cross_verifications cv
            JOIN documents sd ON sd.id = cv.source_document_id
            JOIN documents td ON td.id = cv.target_document_id
            WHERE cv.source_document_id = ? OR cv.target_document_id = ?
            """,
            (doc_id, doc_id),
        ).fetchall()
        doc["cross_verifications"] = [
            {
                **dict(m),
                "discrepancies": parse_json_field(m["discrepancies_json"], []),
            }
            for m in matches
        ]
        for m in doc["cross_verifications"]:
            m.pop("discrepancies_json", None)

        return doc
