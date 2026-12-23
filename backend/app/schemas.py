from __future__ import annotations

from typing import Any, Literal, Optional
from pydantic import BaseModel, Field


class LineItem(BaseModel):
    description: Optional[str] = None
    quantity: Optional[float] = None
    unit_price: Optional[float] = None
    amount: Optional[float] = None
    confidence: float = 0.0


class ExtractedInvoice(BaseModel):
    invoice_number: Optional[str] = None
    invoice_date: Optional[str] = None
    supplier_name: Optional[str] = None
    customer_name: Optional[str] = None
    subtotal: Optional[float] = None
    tax: Optional[float] = None
    total: Optional[float] = None
    currency: Optional[str] = None
    line_items: list[LineItem] = Field(default_factory=list)
    field_confidence: dict[str, float] = Field(default_factory=dict)
    extraction_method: str = "rule_based"
    notes: Optional[str] = None


class ValidationIssue(BaseModel):
    rule: str
    severity: Literal["error", "warning"]
    field: Optional[str] = None
    message: str


class ManualCorrectionRequest(BaseModel):
    invoice_number: Optional[str] = None
    invoice_date: Optional[str] = None
    supplier_name: Optional[str] = None
    customer_name: Optional[str] = None
    subtotal: Optional[float] = None
    tax: Optional[float] = None
    total: Optional[float] = None
    currency: Optional[str] = None
    line_items: Optional[list[LineItem]] = None
    corrected_by: str = "reviewer"
    comment: Optional[str] = None


class UploadResponseItem(BaseModel):
    id: str
    filename: str
    file_type: str
    status: str
    message: str


class UploadResponse(BaseModel):
    documents: list[UploadResponseItem]
    rejected: list[dict[str, Any]] = Field(default_factory=list)
