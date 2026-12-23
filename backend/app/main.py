from __future__ import annotations

import json
import re
import uuid
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any, Optional

from fastapi import FastAPI, File, HTTPException, Query, UploadFile
from fastapi.middleware.cors import CORSMiddleware

from .config import ALLOWED_EXTENSIONS, MAX_FILE_SIZE_BYTES, UPLOAD_DIR
from .db import db_session, init_db, log_history, parse_json_field, utc_now_iso
from .schemas import ExtractedInvoice, ManualCorrectionRequest, UploadResponse, UploadResponseItem
from .services.processor import classify_file_type, compute_sha256
from .services.search import search_index
from .services.validator import validate_invoice
from .services.worker import (
    enqueue_document,
    get_full_document_dict,
    refresh_search_index,
    run_and_store_cross_verification,
)


def _sanitize_filename(name: str) -> str:
    base = Path(name or "document").name
    cleaned = re.sub(r"[^\w.\-() ]+", "_", base).strip()
    return cleaned or "document"


@asynccontextmanager
async def lifespan(_: FastAPI):
    init_db()
    refresh_search_index()
    yield


app = FastAPI(
    title="AI-Powered Document Intelligence System API",
    version="1.0.0",
    description=(
        "REST API for multi-format document ingestion (PDF, images, Excel, CSV), "
        "OCR preprocessing, AI/NLP invoice extraction, validation, cross-verification, "
        "and keyword/semantic search."
    ),
    lifespan=lifespan,
)

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=False,
    allow_methods=["*"],
    allow_headers=["*"],
)


@app.get("/api/health")
def health_check() -> dict[str, str]:
    return {"status": "ok", "service": "doc-intelligence-api"}


@app.post("/api/documents/upload", response_model=UploadResponse, status_code=202)
async def upload_documents(files: list[UploadFile] = File(...)) -> UploadResponse:
    if not files:
        raise HTTPException(status_code=400, detail="No files provided.")

    UPLOAD_DIR.mkdir(parents=True, exist_ok=True)
    accepted: list[UploadResponseItem] = []
    rejected: list[dict[str, Any]] = []

    for upload in files:
        safe_name = _sanitize_filename(upload.filename or "document")
        ext = Path(safe_name).suffix.lower()
        if ext not in ALLOWED_EXTENSIONS:
            rejected.append({"filename": safe_name, "reason": f"Unsupported file extension '{ext}'."})
            continue

        content = await upload.read()
        if len(content) == 0:
            rejected.append({"filename": safe_name, "reason": "Uploaded file is empty (0 bytes)."})
            continue
        if len(content) > MAX_FILE_SIZE_BYTES:
            rejected.append({"filename": safe_name, "reason": "File exceeds maximum allowed size."})
            continue

        doc_id = uuid.uuid4().hex[:16]
        stored_path = UPLOAD_DIR / f"{doc_id}{ext}"
        stored_path.write_bytes(content)

        sha256 = compute_sha256(stored_path)
        file_type = classify_file_type(ext)
        now = utc_now_iso()

        with db_session() as conn:
            conn.execute(
                """
                INSERT INTO documents (
                    id, filename, stored_path, file_ext, file_type, file_size_bytes,
                    sha256, status, progress, created_at, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, 'queued', 0, ?, ?)
                """,
                (doc_id, safe_name, str(stored_path), ext, file_type, len(content), sha256, now, now),
            )
            log_history(conn, doc_id, "uploaded", "queued", f"Received {safe_name} ({len(content)} bytes)")

        enqueue_document(doc_id)
        accepted.append(
            UploadResponseItem(
                id=doc_id,
                filename=safe_name,
                file_type=file_type,
                status="queued",
                message="Queued for background processing.",
            )
        )

    return UploadResponse(documents=accepted, rejected=rejected)


@app.get("/api/documents")
def list_documents(
    q: Optional[str] = Query(default=None, description="Keyword or semantic search query"),
    mode: str = Query(default="keyword", pattern="^(keyword|semantic)$"),
    status: Optional[str] = Query(default=None),
    file_type: Optional[str] = Query(default=None),
    needs_review: Optional[bool] = Query(default=None),
    limit: int = Query(default=50, ge=1, le=200),
    offset: int = Query(default=0, ge=0),
) -> dict[str, Any]:
    semantic_scores: dict[str, float] = {}
    semantic_ids: list[str] | None = None

    if q and mode == "semantic":
        hits = search_index.query(q, top_k=limit + offset)
        semantic_scores = {doc_id: score for doc_id, score in hits}
        semantic_ids = [doc_id for doc_id, _ in hits]
        if not semantic_ids:
            return {"items": [], "total": 0, "mode": mode, "query": q}

    conditions: list[str] = []
    params: list[Any] = []

    if status:
        conditions.append("d.status = ?")
        params.append(status)
    if file_type:
        conditions.append("d.file_type = ?")
        params.append(file_type)
    if needs_review is not None:
        conditions.append("d.needs_manual_review = ?")
        params.append(1 if needs_review else 0)

    if q and mode == "keyword":
        like = f"%{q}%"
        conditions.append(
            "(d.filename LIKE ? OR d.raw_text LIKE ? OR e.invoice_number LIKE ? "
            "OR e.supplier_name LIKE ? OR e.customer_name LIKE ?)"
        )
        params.extend([like, like, like, like, like])
    elif semantic_ids is not None:
        placeholders = ",".join("?" for _ in semantic_ids)
        conditions.append(f"d.id IN ({placeholders})")
        params.extend(semantic_ids)

    where_sql = f"WHERE {' AND '.join(conditions)}" if conditions else ""

    with db_session() as conn:
        total = conn.execute(
            f"""
            SELECT COUNT(*) FROM documents d
            LEFT JOIN extracted_invoices e ON e.document_id = d.id
            {where_sql}
            """,
            params,
        ).fetchone()[0]

        rows = conn.execute(
            f"""
            SELECT d.id, d.filename, d.file_ext, d.file_type, d.file_size_bytes,
                   d.status, d.progress, d.page_count, d.ocr_used,
                   d.needs_manual_review, d.processing_time_ms, d.error_message,
                   d.created_at, d.updated_at,
                   e.invoice_number, e.invoice_date, e.supplier_name, e.customer_name,
                   e.subtotal, e.tax, e.total, e.currency, e.is_manually_corrected,
                   (SELECT COUNT(*) FROM validation_issues v WHERE v.document_id = d.id AND v.severity = 'error') AS error_count,
                   (SELECT COUNT(*) FROM validation_issues v WHERE v.document_id = d.id AND v.severity = 'warning') AS warning_count
            FROM documents d
            LEFT JOIN extracted_invoices e ON e.document_id = d.id
            {where_sql}
            ORDER BY d.created_at DESC
            LIMIT ? OFFSET ?
            """,
            [*params, limit, offset],
        ).fetchall()

    items = []
    for r in rows:
        item = dict(r)
        item["ocr_used"] = bool(item["ocr_used"])
        item["needs_manual_review"] = bool(item["needs_manual_review"])
        item["is_manually_corrected"] = bool(item["is_manually_corrected"]) if item["is_manually_corrected"] is not None else False
        if item["id"] in semantic_scores:
            item["similarity_score"] = semantic_scores[item["id"]]
        items.append(item)

    if q and mode == "semantic":
        items.sort(key=lambda x: x.get("similarity_score", 0.0), reverse=True)

    return {"items": items, "total": total, "mode": mode, "query": q}


@app.get("/api/documents/{doc_id}")
def get_document(doc_id: str) -> dict[str, Any]:
    doc = get_full_document_dict(doc_id)
    if not doc:
        raise HTTPException(status_code=404, detail="Document not found.")
    return doc


@app.patch("/api/documents/{doc_id}/extract")
def manual_correction(doc_id: str, payload: ManualCorrectionRequest) -> dict[str, Any]:
    with db_session() as conn:
        doc = conn.execute("SELECT id, status FROM documents WHERE id = ?", (doc_id,)).fetchone()
        if not doc:
            raise HTTPException(status_code=404, detail="Document not found.")

        existing_row = conn.execute(
            "SELECT * FROM extracted_invoices WHERE document_id = ?", (doc_id,)
        ).fetchone()

        current = dict(existing_row) if existing_row else {}
        merged = {
            "invoice_number": payload.invoice_number if payload.invoice_number is not None else current.get("invoice_number"),
            "invoice_date": payload.invoice_date if payload.invoice_date is not None else current.get("invoice_date"),
            "supplier_name": payload.supplier_name if payload.supplier_name is not None else current.get("supplier_name"),
            "customer_name": payload.customer_name if payload.customer_name is not None else current.get("customer_name"),
            "subtotal": payload.subtotal if payload.subtotal is not None else current.get("subtotal"),
            "tax": payload.tax if payload.tax is not None else current.get("tax"),
            "total": payload.total if payload.total is not None else current.get("total"),
            "currency": payload.currency if payload.currency is not None else current.get("currency"),
            "line_items": (
                [li.model_dump() for li in payload.line_items]
                if payload.line_items is not None
                else parse_json_field(current.get("line_items_json"), [])
            ),
            "field_confidence": parse_json_field(current.get("field_confidence_json"), {}),
            "extraction_method": current.get("extraction_method") or "manual",
            "notes": payload.comment or current.get("notes"),
        }

        extracted = ExtractedInvoice.model_validate(merged)

        other_rows = conn.execute(
            """
            SELECT e.document_id, e.invoice_number, e.supplier_name, d.filename
            FROM extracted_invoices e JOIN documents d ON d.id = e.document_id
            WHERE d.status = 'completed' AND e.document_id != ?
            """,
            (doc_id,),
        ).fetchall()
        issues, needs_review = validate_invoice(
            extracted, existing_invoices=[dict(r) for r in other_rows], current_doc_id=doc_id
        )

        now = utc_now_iso()
        conn.execute(
            """
            INSERT INTO extracted_invoices (
                document_id, invoice_number, invoice_date, supplier_name, customer_name,
                subtotal, tax, total, currency, line_items_json, field_confidence_json,
                extraction_method, notes, is_manually_corrected, updated_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 1, ?)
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
                notes=excluded.notes,
                is_manually_corrected=1,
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

        conn.execute("DELETE FROM validation_issues WHERE document_id = ? AND rule != 'processing_warning'", (doc_id,))
        for issue in issues:
            conn.execute(
                """
                INSERT INTO validation_issues (document_id, rule, severity, field, message, created_at)
                VALUES (?, ?, ?, ?, ?, ?)
                """,
                (doc_id, issue.rule, issue.severity, issue.field, issue.message, now),
            )

        conn.execute(
            "UPDATE documents SET needs_manual_review = ?, updated_at = ? WHERE id = ?",
            (1 if needs_review else 0, now, doc_id),
        )
        log_history(
            conn,
            doc_id,
            "manual_correction",
            "completed",
            payload.comment or "Updated extracted invoice fields manually.",
            actor=payload.corrected_by,
        )

    refresh_search_index()
    return get_full_document_dict(doc_id)  # type: ignore[return-value]


@app.post("/api/documents/{doc_id}/reprocess", status_code=202)
def reprocess_document(doc_id: str) -> dict[str, Any]:
    with db_session() as conn:
        doc = conn.execute("SELECT id, stored_path, filename FROM documents WHERE id = ?", (doc_id,)).fetchone()
        if not doc:
            raise HTTPException(status_code=404, detail="Document not found.")
        conn.execute(
            "UPDATE documents SET status = 'queued', progress = 0, error_message = NULL, updated_at = ? WHERE id = ?",
            (utc_now_iso(), doc_id),
        )
        log_history(conn, doc_id, "reprocess_requested", "queued", f"Requeued {doc['filename']}", actor="user")

    enqueue_document(doc_id)
    return {"id": doc_id, "status": "queued", "message": "Document queued for reprocessing."}


@app.delete("/api/documents/{doc_id}")
def delete_document(doc_id: str) -> dict[str, Any]:
    with db_session() as conn:
        doc = conn.execute("SELECT stored_path FROM documents WHERE id = ?", (doc_id,)).fetchone()
        if not doc:
            raise HTTPException(status_code=404, detail="Document not found.")
        stored_path = Path(doc["stored_path"])
        conn.execute("DELETE FROM documents WHERE id = ?", (doc_id,))

    if stored_path.exists():
        try:
            stored_path.unlink()
        except OSError:
            pass
    refresh_search_index()
    return {"deleted": True, "id": doc_id}


@app.post("/api/cross-verify")
def cross_verify_documents() -> dict[str, Any]:
    results = run_and_store_cross_verification()
    matched = sum(1 for r in results if r["match_status"] == "matched")
    mismatched = sum(1 for r in results if r["match_status"] == "mismatch")
    return {
        "total_pairs": len(results),
        "matched": matched,
        "mismatched": mismatched,
        "results": results,
    }


@app.get("/api/cross-verify")
def list_cross_verifications() -> dict[str, Any]:
    with db_session() as conn:
        rows = conn.execute(
            """
            SELECT cv.*, sd.filename AS source_filename, td.filename AS target_filename
            FROM cross_verifications cv
            JOIN documents sd ON sd.id = cv.source_document_id
            JOIN documents td ON td.id = cv.target_document_id
            ORDER BY cv.id DESC
            """
        ).fetchall()
    results = []
    for r in rows:
        item = dict(r)
        item["discrepancies"] = parse_json_field(item.pop("discrepancies_json", None), [])
        results.append(item)
    return {
        "total_pairs": len(results),
        "matched": sum(1 for r in results if r["match_status"] == "matched"),
        "mismatched": sum(1 for r in results if r["match_status"] == "mismatch"),
        "results": results,
    }


@app.get("/api/metrics")
def get_metrics() -> dict[str, Any]:
    with db_session() as conn:
        total = conn.execute("SELECT COUNT(*) FROM documents").fetchone()[0]
        by_status = {
            r["status"]: r["cnt"]
            for r in conn.execute("SELECT status, COUNT(*) AS cnt FROM documents GROUP BY status").fetchall()
        }
        by_type = {
            r["file_type"]: r["cnt"]
            for r in conn.execute("SELECT file_type, COUNT(*) AS cnt FROM documents GROUP BY file_type").fetchall()
        }
        avg_ms = conn.execute(
            "SELECT AVG(processing_time_ms) FROM documents WHERE processing_time_ms IS NOT NULL"
        ).fetchone()[0]
        review_count = conn.execute(
            "SELECT COUNT(*) FROM documents WHERE needs_manual_review = 1"
        ).fetchone()[0]
        corrected_count = conn.execute(
            "SELECT COUNT(*) FROM extracted_invoices WHERE is_manually_corrected = 1"
        ).fetchone()[0]
        ocr_count = conn.execute(
            "SELECT COUNT(*) FROM documents WHERE ocr_used = 1"
        ).fetchone()[0]

    completed = by_status.get("completed", 0)
    failed = by_status.get("failed", 0)
    finished = completed + failed
    success_rate = round((completed / finished) * 100.0, 2) if finished else 0.0
    failure_rate = round((failed / finished) * 100.0, 2) if finished else 0.0

    return {
        "total_documents": total,
        "by_status": by_status,
        "by_type": by_type,
        "success_rate_pct": success_rate,
        "failure_rate_pct": failure_rate,
        "avg_processing_time_ms": round(float(avg_ms), 2) if avg_ms is not None else 0.0,
        "needs_manual_review_count": review_count,
        "manually_corrected_count": corrected_count,
        "ocr_documents_count": ocr_count,
    }
