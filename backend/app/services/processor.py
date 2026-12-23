from __future__ import annotations

import hashlib
import io
import logging
import threading
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import numpy as np
import pandas as pd
from PIL import Image, ImageEnhance, ImageFilter, ImageOps
from pypdf import PdfReader
from pypdf.errors import PdfReadError

from ..config import ENABLE_OCR, IMAGE_EXTENSIONS, OCR_MIN_CHARS_PER_PAGE, SPREADSHEET_EXTENSIONS

logger = logging.getLogger(__name__)

_ocr_reader_lock = threading.Lock()
_ocr_reader: Any = None
_ocr_init_failed = False


class DocumentProcessingError(Exception):
    """Raised when a document cannot be parsed or is corrupted."""


@dataclass
class PageResult:
    page_number: int
    source_label: str
    extraction_method: str  # "pdf_text" | "ocr" | "spreadsheet" | "metadata_only"
    text_content: str
    quality_score: float = 1.0
    structured_rows: list[dict[str, Any]] = field(default_factory=list)


@dataclass
class ProcessedDocument:
    file_type: str  # "pdf" | "image" | "spreadsheet"
    page_count: int
    raw_text: str
    ocr_used: bool
    pages: list[PageResult] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)
    structured_rows: list[dict[str, Any]] = field(default_factory=list)


def compute_sha256(file_path: Path) -> str:
    h = hashlib.sha256()
    with file_path.open("rb") as f:
        for chunk in iter(lambda: f.read(65536), b""):
            h.update(chunk)
    return h.hexdigest()


def classify_file_type(ext: str) -> str:
    ext = ext.lower()
    if ext == ".pdf":
        return "pdf"
    if ext in IMAGE_EXTENSIONS:
        return "image"
    if ext in SPREADSHEET_EXTENSIONS:
        return "spreadsheet"
    raise DocumentProcessingError(f"Unsupported file extension: {ext}")


def _get_ocr_reader() -> Any:
    global _ocr_reader, _ocr_init_failed
    if not ENABLE_OCR or _ocr_init_failed:
        return None
    with _ocr_reader_lock:
        if _ocr_reader is not None:
            return _ocr_reader
        if _ocr_init_failed:
            return None
        try:
            import easyocr

            logger.info("Initializing EasyOCR reader (CPU mode)...")
            _ocr_reader = easyocr.Reader(["en"], gpu=False, verbose=False)
            return _ocr_reader
        except Exception as exc:
            logger.warning("EasyOCR initialization failed: %s", exc)
            _ocr_init_failed = True
            return None


def estimate_image_quality(img: Image.Image) -> float:
    """Heuristic 0..1 quality score based on resolution, contrast, and sharpness."""
    gray = np.asarray(img.convert("L"), dtype=np.float32)
    h, w = gray.shape
    if h < 10 or w < 10:
        return 0.0
    res_score = min(1.0, (w * h) / (1000 * 1000))
    contrast_score = min(1.0, float(np.std(gray)) / 64.0)
    # Laplacian-like variance for sharpness
    dx = np.abs(np.diff(gray, axis=1))
    dy = np.abs(np.diff(gray, axis=0))
    sharpness = float(np.mean(dx) + np.mean(dy)) / 30.0
    sharp_score = min(1.0, sharpness)
    return round(0.35 * res_score + 0.35 * contrast_score + 0.30 * sharp_score, 3)


def preprocess_image_for_ocr(img: Image.Image) -> tuple[Image.Image, float]:
    """Enhance poor-quality scans: EXIF orientation, upscale, autocontrast, denoise, sharpen."""
    img = ImageOps.exif_transpose(img)
    quality = estimate_image_quality(img)
    gray = img.convert("L")

    # Upscale low-resolution images so OCR can read small invoice text
    w, h = gray.size
    min_dim = min(w, h)
    if min_dim < 900:
        scale = min(2.5, 1200.0 / max(1, min_dim))
        gray = gray.resize((int(w * scale), int(h * scale)), Image.Resampling.LANCZOS)

    # Stretch contrast & reduce light noise
    enhanced = ImageOps.autocontrast(gray, cutoff=1)
    if quality < 0.55:
        enhanced = enhanced.filter(ImageFilter.MedianFilter(size=3))
        enhanced = ImageEnhance.Contrast(enhanced).enhance(1.6)
        enhanced = enhanced.filter(ImageFilter.SHARPEN)

    return enhanced, quality


def run_ocr_on_image(img: Image.Image) -> tuple[str, float, str]:
    """Run OCR on a PIL image. Returns (text, quality_score, method_used)."""
    processed, quality = preprocess_image_for_ocr(img)
    reader = _get_ocr_reader()
    if reader is None:
        return "", quality, "metadata_only"

    arr = np.asarray(processed)
    try:
        # Sort results roughly top-to-bottom, left-to-right to preserve invoice line structure
        results = reader.readtext(arr, detail=1, paragraph=False)
        if not results:
            return "", quality, "ocr"

        # Group text boxes into lines by vertical center proximity
        items: list[tuple[float, float, str, float]] = []
        heights: list[float] = []
        for bbox, text, conf in results:
            ys = [p[1] for p in bbox]
            xs = [p[0] for p in bbox]
            cy = sum(ys) / 4.0
            lx = min(xs)
            heights.append(max(ys) - min(ys))
            items.append((cy, lx, str(text).strip(), float(conf)))

        avg_h = float(np.median(heights)) if heights else 20.0
        line_tol = max(10.0, avg_h * 0.6)
        items.sort(key=lambda t: t[0])

        lines: list[list[tuple[float, float, str, float]]] = []
        for item in items:
            if not lines or abs(item[0] - lines[-1][0][0]) > line_tol:
                lines.append([item])
            else:
                lines[-1].append(item)

        text_lines = []
        for line in lines:
            line.sort(key=lambda t: t[1])
            text_lines.append("  ".join(t[2] for t in line if t[2]))

        return "\n".join(text_lines), quality, "ocr"
    except Exception as exc:
        logger.warning("OCR failed on image: %s", exc)
        return "", quality, "metadata_only"


def process_pdf(file_path: Path) -> ProcessedDocument:
    try:
        reader = PdfReader(str(file_path))
    except (PdfReadError, OSError, ValueError, Exception) as exc:
        raise DocumentProcessingError(f"Corrupted or unreadable PDF: {exc}") from exc

    if reader.is_encrypted:
        try:
            reader.decrypt("")
        except Exception as exc:
            raise DocumentProcessingError(f"Encrypted PDF cannot be opened: {exc}") from exc

    num_pages = len(reader.pages)
    if num_pages == 0:
        raise DocumentProcessingError("PDF contains zero pages.")

    pages: list[PageResult] = []
    warnings: list[str] = []
    ocr_used = False

    for idx, page in enumerate(reader.pages, start=1):
        try:
            text = (page.extract_text() or "").strip()
        except Exception as exc:
            text = ""
            warnings.append(f"Page {idx}: text extraction error ({exc})")

        method = "pdf_text"
        quality = 1.0 if len(text) >= OCR_MIN_CHARS_PER_PAGE else 0.5

        # Attempt OCR on embedded images if page has little/no digital text
        if len(text) < OCR_MIN_CHARS_PER_PAGE:
            ocr_chunks: list[str] = []
            try:
                images = list(page.images)
            except Exception:
                images = []

            for img_file in images:
                try:
                    with Image.open(io.BytesIO(img_file.data)) as img:
                        ocr_text, q, used_method = run_ocr_on_image(img)
                        quality = min(quality, q) if ocr_chunks else q
                        if ocr_text.strip():
                            ocr_chunks.append(ocr_text.strip())
                            if used_method == "ocr":
                                ocr_used = True
                except Exception as exc:
                    warnings.append(f"Page {idx}: embedded image OCR failed ({exc})")

            if ocr_chunks:
                text = (text + "\n" + "\n".join(ocr_chunks)).strip()
                method = "ocr"
            elif not text:
                warnings.append(f"Page {idx}: no selectable text or readable embedded image found.")

        pages.append(
            PageResult(
                page_number=idx,
                source_label=f"Page {idx}",
                extraction_method=method,
                text_content=text,
                quality_score=quality,
            )
        )

    combined = "\n\n".join(
        f"--- Page {p.page_number} ---\n{p.text_content}" for p in pages if p.text_content
    )
    return ProcessedDocument(
        file_type="pdf",
        page_count=num_pages,
        raw_text=combined,
        ocr_used=ocr_used,
        pages=pages,
        warnings=warnings,
    )


def process_image(file_path: Path) -> ProcessedDocument:
    pages: list[PageResult] = []
    warnings: list[str] = []
    ocr_used = False

    try:
        with Image.open(file_path) as img:
            frame_count = getattr(img, "n_frames", 1)
            for frame_idx in range(frame_count):
                img.seek(frame_idx)
                frame = img.copy()
                text, quality, method = run_ocr_on_image(frame)
                if method == "ocr":
                    ocr_used = True
                else:
                    warnings.append(
                        f"Frame {frame_idx + 1}: OCR engine unavailable; only image quality metadata recorded."
                    )
                if quality < 0.45:
                    warnings.append(
                        f"Frame {frame_idx + 1}: poor image quality detected (score={quality:.2f})."
                    )
                pages.append(
                    PageResult(
                        page_number=frame_idx + 1,
                        source_label=f"Image Frame {frame_idx + 1}",
                        extraction_method=method,
                        text_content=text,
                        quality_score=quality,
                    )
                )
    except Exception as exc:
        raise DocumentProcessingError(f"Corrupted or unreadable image: {exc}") from exc

    combined = "\n\n".join(p.text_content for p in pages if p.text_content)
    return ProcessedDocument(
        file_type="image",
        page_count=len(pages),
        raw_text=combined,
        ocr_used=ocr_used,
        pages=pages,
        warnings=warnings,
    )


def _clean_cell(val: Any) -> Any:
    if val is None or (isinstance(val, float) and np.isnan(val)):
        return None
    if pd.isna(val):
        return None
    if isinstance(val, (pd.Timestamp,)):
        return val.strftime("%Y-%m-%d")
    if isinstance(val, (np.integer,)):
        return int(val)
    if isinstance(val, (np.floating,)):
        return round(float(val), 4)
    return str(val).strip()


def _dataframe_to_records(df: pd.DataFrame) -> list[dict[str, Any]]:
    df = df.dropna(how="all")
    if df.empty:
        return []
    df.columns = [str(c).strip() if str(c).strip() else f"col_{i}" for i, c in enumerate(df.columns)]
    records: list[dict[str, Any]] = []
    for _, row in df.iterrows():
        cleaned = {col: _clean_cell(row[col]) for col in df.columns}
        if any(v is not None and v != "" for v in cleaned.values()):
            records.append(cleaned)
    return records


def process_spreadsheet(file_path: Path, ext: str) -> ProcessedDocument:
    ext = ext.lower()
    pages: list[PageResult] = []
    all_rows: list[dict[str, Any]] = []
    warnings: list[str] = []

    try:
        if ext == ".csv":
            df = None
            last_err: Exception | None = None
            for enc in ("utf-8-sig", "utf-8", "latin-1", "cp1252"):
                try:
                    df = pd.read_csv(file_path, encoding=enc)
                    break
                except Exception as exc:
                    last_err = exc
            if df is None:
                raise DocumentProcessingError(f"Failed to parse CSV: {last_err}")
            records = _dataframe_to_records(df)
            text_lines = [" | ".join(str(c) for c in df.columns)]
            for r in records:
                text_lines.append(" | ".join("" if r[k] is None else str(r[k]) for k in df.columns))
            pages.append(
                PageResult(
                    page_number=1,
                    source_label="CSV Sheet",
                    extraction_method="spreadsheet",
                    text_content="\n".join(text_lines),
                    quality_score=1.0,
                    structured_rows=records,
                )
            )
            all_rows.extend(records)
        else:
            engine = "openpyxl" if ext == ".xlsx" else "xlrd"
            excel = pd.ExcelFile(file_path, engine=engine)
            for idx, sheet_name in enumerate(excel.sheet_names, start=1):
                try:
                    df = excel.parse(sheet_name=sheet_name)
                except Exception as exc:
                    warnings.append(f"Sheet '{sheet_name}' parse error: {exc}")
                    continue
                records = _dataframe_to_records(df)
                if not records:
                    warnings.append(f"Sheet '{sheet_name}' is empty.")
                    continue
                text_lines = [f"[Sheet: {sheet_name}]", " | ".join(str(c) for c in df.columns)]
                for r in records:
                    text_lines.append(
                        " | ".join("" if r.get(str(k).strip()) is None else str(r.get(str(k).strip())) for k in df.columns)
                    )
                pages.append(
                    PageResult(
                        page_number=idx,
                        source_label=str(sheet_name),
                        extraction_method="spreadsheet",
                        text_content="\n".join(text_lines),
                        quality_score=1.0,
                        structured_rows=records,
                    )
                )
                for r in records:
                    r_copy = dict(r)
                    r_copy["_sheet"] = str(sheet_name)
                    all_rows.append(r_copy)
    except DocumentProcessingError:
        raise
    except Exception as exc:
        raise DocumentProcessingError(f"Corrupted or unreadable spreadsheet: {exc}") from exc

    if not pages:
        raise DocumentProcessingError("Spreadsheet contains no readable sheets or rows.")

    combined = "\n\n".join(p.text_content for p in pages if p.text_content)
    return ProcessedDocument(
        file_type="spreadsheet",
        page_count=len(pages),
        raw_text=combined,
        ocr_used=False,
        pages=pages,
        warnings=warnings,
        structured_rows=all_rows,
    )


def process_document(file_path: Path, ext: str | None = None) -> ProcessedDocument:
    if not file_path.exists():
        raise DocumentProcessingError(f"File not found: {file_path}")
    if file_path.stat().st_size == 0:
        raise DocumentProcessingError("File is empty (0 bytes).")

    resolved_ext = (ext or file_path.suffix).lower()
    file_type = classify_file_type(resolved_ext)

    if file_type == "pdf":
        return process_pdf(file_path)
    if file_type == "image":
        return process_image(file_path)
    return process_spreadsheet(file_path, resolved_ext)
