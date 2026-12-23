from __future__ import annotations

import json
import sqlite3
import threading
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterator

from .config import DB_PATH

_lock = threading.RLock()


def utc_now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def get_connection(db_path: Path | None = None) -> sqlite3.Connection:
    path = db_path or DB_PATH
    path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(str(path), timeout=30.0, check_same_thread=False)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode=WAL;")
    conn.execute("PRAGMA foreign_keys=ON;")
    return conn


@contextmanager
def db_session(db_path: Path | None = None) -> Iterator[sqlite3.Connection]:
    with _lock:
        conn = get_connection(db_path)
        try:
            yield conn
            conn.commit()
        except Exception:
            conn.rollback()
            raise
        finally:
            conn.close()


def init_db(db_path: Path | None = None) -> None:
    with db_session(db_path) as conn:
        conn.executescript(
            """
            CREATE TABLE IF NOT EXISTS documents (
                id TEXT PRIMARY KEY,
                filename TEXT NOT NULL,
                stored_path TEXT NOT NULL,
                file_ext TEXT NOT NULL,
                file_type TEXT NOT NULL,
                file_size_bytes INTEGER NOT NULL,
                sha256 TEXT,
                status TEXT NOT NULL DEFAULT 'queued',
                progress INTEGER NOT NULL DEFAULT 0,
                page_count INTEGER DEFAULT 0,
                raw_text TEXT DEFAULT '',
                ocr_used INTEGER NOT NULL DEFAULT 0,
                needs_manual_review INTEGER NOT NULL DEFAULT 0,
                processing_time_ms REAL,
                error_message TEXT,
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL
            );

            CREATE TABLE IF NOT EXISTS document_pages (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                document_id TEXT NOT NULL,
                page_number INTEGER NOT NULL,
                source_label TEXT,
                extraction_method TEXT NOT NULL,
                text_content TEXT NOT NULL DEFAULT '',
                quality_score REAL,
                structured_rows_json TEXT,
                FOREIGN KEY (document_id) REFERENCES documents(id) ON DELETE CASCADE
            );

            CREATE TABLE IF NOT EXISTS extracted_invoices (
                document_id TEXT PRIMARY KEY,
                invoice_number TEXT,
                invoice_date TEXT,
                supplier_name TEXT,
                customer_name TEXT,
                subtotal REAL,
                tax REAL,
                total REAL,
                currency TEXT,
                line_items_json TEXT NOT NULL DEFAULT '[]',
                field_confidence_json TEXT NOT NULL DEFAULT '{}',
                extraction_method TEXT NOT NULL DEFAULT 'rule_based',
                notes TEXT,
                is_manually_corrected INTEGER NOT NULL DEFAULT 0,
                updated_at TEXT NOT NULL,
                FOREIGN KEY (document_id) REFERENCES documents(id) ON DELETE CASCADE
            );

            CREATE TABLE IF NOT EXISTS validation_issues (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                document_id TEXT NOT NULL,
                rule TEXT NOT NULL,
                severity TEXT NOT NULL,
                field TEXT,
                message TEXT NOT NULL,
                created_at TEXT NOT NULL,
                FOREIGN KEY (document_id) REFERENCES documents(id) ON DELETE CASCADE
            );

            CREATE TABLE IF NOT EXISTS processing_history (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                document_id TEXT NOT NULL,
                event TEXT NOT NULL,
                status TEXT NOT NULL,
                details TEXT,
                actor TEXT NOT NULL DEFAULT 'system',
                created_at TEXT NOT NULL,
                FOREIGN KEY (document_id) REFERENCES documents(id) ON DELETE CASCADE
            );

            CREATE TABLE IF NOT EXISTS cross_verifications (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                source_document_id TEXT NOT NULL,
                target_document_id TEXT NOT NULL,
                invoice_number TEXT,
                pair_type TEXT NOT NULL,
                match_status TEXT NOT NULL,
                discrepancies_json TEXT NOT NULL DEFAULT '[]',
                created_at TEXT NOT NULL,
                FOREIGN KEY (source_document_id) REFERENCES documents(id) ON DELETE CASCADE,
                FOREIGN KEY (target_document_id) REFERENCES documents(id) ON DELETE CASCADE
            );

            CREATE TABLE IF NOT EXISTS search_index_meta (
                id INTEGER PRIMARY KEY CHECK (id = 1),
                updated_at TEXT NOT NULL,
                doc_count INTEGER NOT NULL DEFAULT 0
            );

            CREATE INDEX IF NOT EXISTS idx_documents_status ON documents(status);
            CREATE INDEX IF NOT EXISTS idx_documents_type ON documents(file_type);
            CREATE INDEX IF NOT EXISTS idx_invoices_number ON extracted_invoices(invoice_number);
            CREATE INDEX IF NOT EXISTS idx_invoices_supplier ON extracted_invoices(supplier_name);
            CREATE INDEX IF NOT EXISTS idx_history_doc ON processing_history(document_id);
            CREATE INDEX IF NOT EXISTS idx_validation_doc ON validation_issues(document_id);
            """
        )


def log_history(
    conn: sqlite3.Connection,
    document_id: str,
    event: str,
    status: str,
    details: str | None = None,
    actor: str = "system",
) -> None:
    conn.execute(
        """
        INSERT INTO processing_history (document_id, event, status, details, actor, created_at)
        VALUES (?, ?, ?, ?, ?, ?)
        """,
        (document_id, event, status, details, actor, utc_now_iso()),
    )


def row_to_dict(row: sqlite3.Row | None) -> dict[str, Any] | None:
    if row is None:
        return None
    return dict(row)


def parse_json_field(value: str | None, default: Any) -> Any:
    if not value:
        return default
    try:
        return json.loads(value)
    except (TypeError, json.JSONDecodeError):
        return default
