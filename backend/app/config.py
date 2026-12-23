from __future__ import annotations

import os
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent.parent
DATA_DIR = Path(os.getenv("PAPERMIND_DATA_DIR", BASE_DIR / "data"))
UPLOAD_DIR = DATA_DIR / "uploads"
DB_PATH = Path(os.getenv("PAPERMIND_DB_PATH", DATA_DIR / "papermind.db"))

ALLOWED_EXTENSIONS = {
    ".pdf",
    ".jpg",
    ".jpeg",
    ".png",
    ".tiff",
    ".tif",
    ".xlsx",
    ".xls",
    ".csv",
}

IMAGE_EXTENSIONS = {".jpg", ".jpeg", ".png", ".tiff", ".tif"}
SPREADSHEET_EXTENSIONS = {".xlsx", ".xls", ".csv"}

MAX_FILE_SIZE_BYTES = int(os.getenv("MAX_FILE_SIZE_MB", "50")) * 1024 * 1024
MAX_WORKERS = int(os.getenv("PAPERMIND_WORKERS", "4"))
ENABLE_OCR = os.getenv("ENABLE_OCR", "true").lower() in {"1", "true", "yes"}
OCR_MIN_CHARS_PER_PAGE = int(os.getenv("OCR_MIN_CHARS_PER_PAGE", "40"))
AMOUNT_TOLERANCE = float(os.getenv("AMOUNT_TOLERANCE", "0.02"))

OPENAI_API_KEY = os.getenv("OPENAI_API_KEY", "").strip()
GEMINI_API_KEY = os.getenv("GEMINI_API_KEY", "").strip()
LLM_MODEL = os.getenv("PAPERMIND_LLM_MODEL", "gpt-4o-mini").strip()

UPLOAD_DIR.mkdir(parents=True, exist_ok=True)
DATA_DIR.mkdir(parents=True, exist_ok=True)
