from __future__ import annotations

import math
from datetime import datetime
from typing import Any

from ..config import AMOUNT_TOLERANCE
from ..schemas import ExtractedInvoice, ValidationIssue

REQUIRED_FIELDS = ("invoice_number", "invoice_date", "supplier_name", "total", "currency")


def _is_valid_number(val: Any) -> bool:
    if val is None:
        return True
    try:
        f = float(val)
        return not (math.isnan(f) or math.isinf(f))
    except (TypeError, ValueError):
        return False


def validate_invoice(
    invoice: ExtractedInvoice,
    existing_invoices: list[dict[str, Any]] | None = None,
    current_doc_id: str | None = None,
) -> tuple[list[ValidationIssue], bool]:
    """
    Validate extracted invoice data.
    Returns (issues, needs_manual_review).
    """
    issues: list[ValidationIssue] = []

    # 1. Missing required fields
    for field in REQUIRED_FIELDS:
        val = getattr(invoice, field, None)
        if val is None or (isinstance(val, str) and not val.strip()):
            issues.append(
                ValidationIssue(
                    rule="missing_required_field",
                    severity="error",
                    field=field,
                    message=f"Required field '{field}' is missing or uncertain.",
                )
            )

    # 2. Numeric sanity checks
    for num_field in ("subtotal", "tax", "total"):
        val = getattr(invoice, num_field, None)
        if val is not None:
            if not _is_valid_number(val):
                issues.append(
                    ValidationIssue(
                        rule="invalid_numeric_value",
                        severity="error",
                        field=num_field,
                        message=f"Field '{num_field}' is not a valid finite number: {val}.",
                    )
                )
            elif float(val) < 0:
                issues.append(
                    ValidationIssue(
                        rule="negative_amount",
                        severity="error",
                        field=num_field,
                        message=f"Field '{num_field}' has a negative value ({val}).",
                    )
                )

    # 3. Date format check
    if invoice.invoice_date:
        try:
            dt = datetime.strptime(invoice.invoice_date, "%Y-%m-%d")
            if dt.year < 2000 or dt.year > 2035:
                issues.append(
                    ValidationIssue(
                        rule="implausible_date",
                        severity="warning",
                        field="invoice_date",
                        message=f"Invoice date '{invoice.invoice_date}' is outside expected range (2000–2035).",
                    )
                )
        except ValueError:
            issues.append(
                ValidationIssue(
                    rule="invalid_date_format",
                    severity="error",
                    field="invoice_date",
                    message=f"Invoice date '{invoice.invoice_date}' could not be parsed as YYYY-MM-DD.",
                )
            )

    # 4. Line-item math checks
    line_sum = 0.0
    countable_lines = 0
    for idx, item in enumerate(invoice.line_items, start=1):
        if item.quantity is not None and item.unit_price is not None and item.amount is not None:
            expected = round(item.quantity * item.unit_price, 2)
            if abs(expected - item.amount) > AMOUNT_TOLERANCE:
                issues.append(
                    ValidationIssue(
                        rule="line_item_math_mismatch",
                        severity="error",
                        field=f"line_items[{idx - 1}]",
                        message=(
                            f"Line {idx} ('{item.description or 'item'}'): "
                            f"{item.quantity} × {item.unit_price:.2f} = {expected:.2f}, "
                            f"but amount is {item.amount:.2f}."
                        ),
                    )
                )
        if item.amount is not None and _is_valid_number(item.amount):
            line_sum += float(item.amount)
            countable_lines += 1

    if countable_lines > 0 and invoice.subtotal is not None and _is_valid_number(invoice.subtotal):
        if abs(round(line_sum, 2) - invoice.subtotal) > AMOUNT_TOLERANCE:
            issues.append(
                ValidationIssue(
                    rule="line_items_subtotal_mismatch",
                    severity="error",
                    field="subtotal",
                    message=(
                        f"Sum of line items ({line_sum:.2f}) does not match subtotal ({invoice.subtotal:.2f})."
                    ),
                )
            )

    # 5. Subtotal + Tax == Total check
    if (
        invoice.subtotal is not None
        and invoice.tax is not None
        and invoice.total is not None
        and _is_valid_number(invoice.subtotal)
        and _is_valid_number(invoice.tax)
        and _is_valid_number(invoice.total)
    ):
        expected_total = round(invoice.subtotal + invoice.tax, 2)
        if abs(expected_total - invoice.total) > AMOUNT_TOLERANCE:
            issues.append(
                ValidationIssue(
                    rule="total_calculation_mismatch",
                    severity="error",
                    field="total",
                    message=(
                        f"Subtotal ({invoice.subtotal:.2f}) + Tax ({invoice.tax:.2f}) = "
                        f"{expected_total:.2f}, but Total is {invoice.total:.2f}."
                    ),
                )
            )

    # 6. Duplicate invoice detection
    if invoice.invoice_number and existing_invoices:
        inv_num_norm = invoice.invoice_number.strip().lower()
        sup_norm = (invoice.supplier_name or "").strip().lower()
        for other in existing_invoices:
            if current_doc_id and other.get("document_id") == current_doc_id:
                continue
            other_num = (other.get("invoice_number") or "").strip().lower()
            other_sup = (other.get("supplier_name") or "").strip().lower()
            if other_num and other_num == inv_num_norm:
                if not sup_norm or not other_sup or sup_norm == other_sup:
                    issues.append(
                        ValidationIssue(
                            rule="duplicate_invoice",
                            severity="warning",
                            field="invoice_number",
                            message=(
                                f"Possible duplicate invoice '{invoice.invoice_number}' "
                                f"matching document '{other.get('filename', other.get('document_id'))}'."
                            ),
                        )
                    )
                    break

    # 7. Low-confidence warning
    low_conf_fields = [
        k for k, v in (invoice.field_confidence or {}).items()
        if v is not None and 0.0 < v < 0.7
    ]
    if low_conf_fields:
        issues.append(
            ValidationIssue(
                rule="low_confidence_extraction",
                severity="warning",
                field=",".join(low_conf_fields),
                message=f"Low extraction confidence on: {', '.join(low_conf_fields)}.",
            )
        )

    needs_review = any(i.severity == "error" for i in issues) or any(
        i.rule == "duplicate_invoice" for i in issues
    )
    return issues, needs_review


def run_cross_verification(records: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """
    Compare records sharing the same invoice_number across documents
    (PDF <-> PDF and PDF <-> Excel/CSV reconciliation).
    """
    by_inv: dict[str, list[dict[str, Any]]] = {}
    for rec in records:
        inv_num = (rec.get("invoice_number") or "").strip().upper()
        if not inv_num:
            continue
        by_inv.setdefault(inv_num, []).append(rec)

    results: list[dict[str, Any]] = []
    for inv_num, group in by_inv.items():
        if len(group) < 2:
            continue
        for i in range(len(group)):
            for j in range(i + 1, len(group)):
                a, b = group[i], group[j]
                if a["document_id"] == b["document_id"]:
                    continue
                pair_type = f"{a['file_type']}_vs_{b['file_type']}"
                discrepancies: list[str] = []

                for num_field in ("subtotal", "tax", "total"):
                    va = a.get(num_field)
                    vb = b.get(num_field)
                    if va is not None and vb is not None:
                        if abs(float(va) - float(vb)) > AMOUNT_TOLERANCE:
                            discrepancies.append(
                                f"{num_field}: {va:.2f} ({a['filename']}) vs {vb:.2f} ({b['filename']})"
                            )

                da, db = a.get("invoice_date"), b.get("invoice_date")
                if da and db and da != db:
                    discrepancies.append(f"invoice_date: {da} vs {db}")

                match_status = "mismatch" if discrepancies else "matched"
                results.append(
                    {
                        "source_document_id": a["document_id"],
                        "target_document_id": b["document_id"],
                        "source_filename": a["filename"],
                        "target_filename": b["filename"],
                        "invoice_number": inv_num,
                        "pair_type": pair_type,
                        "match_status": match_status,
                        "discrepancies": discrepancies,
                    }
                )
    return results
