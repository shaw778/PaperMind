# Architecture Diagram & Database Schema

## System Architecture

```mermaid
flowchart LR
    U[User / Reviewer] --> FE[React + Vite Dashboard]
    FE -->|REST API /api/*| API[FastAPI Backend]
    API -->|202 Accepted| Q[Background Worker Pool]
    API --> DB[(SQLite WAL / PostgreSQL)]
    API --> VEC[(Semantic Vector Index)]

    Q --> P[Document Processor]
    P -->|Digital PDF| PDF[pypdf Text Extractor]
    P -->|Scanned PDF / Image| PRE[Image Preprocessor]
    PRE --> OCR[EasyOCR Engine]
    P -->|XLSX / XLS / CSV| SS[pandas / openpyxl / xlrd]

    PDF --> EXT[AI / NLP Extractor]
    OCR --> EXT
    SS --> EXT
    EXT -.Optional API.-> LLM[Gemini / OpenAI LLM]

    EXT --> VAL[Validation & Cross-Verify Engine]
    VAL --> DB
    VAL --> VEC
```

### Production Scaling Path
For high-volume workloads (thousands of daily documents / ~1,000+ pages):
- Replace `ThreadPoolExecutor` with **Redis + Celery / BullMQ** distributed workers (horizontally scaled OCR containers with GPU support).
- Replace SQLite with **PostgreSQL + `pgvector`** for concurrent writes and scalable approximate nearest-neighbor semantic search.
- Store uploaded originals in object storage (**S3 / GCS / MinIO**) with presigned URLs and encryption at rest.

## Database Entity-Relationship Diagram

```mermaid
erDiagram
    documents ||--o{ document_pages : contains
    documents ||--o| extracted_invoices : has
    documents ||--o{ validation_issues : flags
    documents ||--o{ processing_history : logs
    documents ||--o{ cross_verifications : source_or_target

    documents {
        text id PK
        text filename
        text stored_path
        text file_ext
        text file_type
        int file_size_bytes
        text sha256
        text status
        int progress
        int page_count
        text raw_text
        int ocr_used
        int needs_manual_review
        real processing_time_ms
        text error_message
        text created_at
        text updated_at
    }

    document_pages {
        int id PK
        text document_id FK
        int page_number
        text source_label
        text extraction_method
        text text_content
        real quality_score
        text structured_rows_json
    }

    extracted_invoices {
        text document_id PK_FK
        text invoice_number
        text invoice_date
        text supplier_name
        text customer_name
        real subtotal
        real tax
        real total
        text currency
        text line_items_json
        text field_confidence_json
        text extraction_method
        text notes
        int is_manually_corrected
        text updated_at
    }

    validation_issues {
        int id PK
        text document_id FK
        text rule
        text severity
        text field
        text message
        text created_at
    }

    processing_history {
        int id PK
        text document_id FK
        text event
        text status
        text details
        text actor
        text created_at
    }

    cross_verifications {
        int id PK
        text source_document_id FK
        text target_document_id FK
        text invoice_number
        text pair_type
        text match_status
        text discrepancies_json
        text created_at
    }
```

## Security Controls

- Extension allowlist (`.pdf`, `.jpg`, `.jpeg`, `.png`, `.tiff`, `.tif`, `.xlsx`, `.xls`, `.csv`) and empty/size-limit enforcement.
- Filename sanitization and UUID-based storage paths prevent path traversal.
- Parameterized SQL queries across all database operations.
- No dynamic code execution (`eval`/`exec`) on uploaded content.
- SHA-256 checksum recorded for every ingested file for integrity & auditability.
