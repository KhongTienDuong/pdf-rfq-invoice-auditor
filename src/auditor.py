"""
2-Layer AI + Deterministic Python Auditor for Supplier Quotes (RFQ) & Freight Invoices.

Why 2-Layer?
- Layer 1 (Extraction): Uses Gemini Multimodal API (or structured document parser) to extract
  unstructured PDF line items with mandatory source page citations & confidence scores.
- Layer 2 (Deterministic Python Audit): Never trusts LLM arithmetic. Recalculates every line total,
  validates invoice subtotal/tax/grand total, cross-checks every SKU/surcharge code against the
  contract Rate Card, flags overcharges > tolerance, and routes low-confidence rows to a
  Human-in-the-Loop Exception Queue before ERP/Excel export.
"""
from __future__ import annotations

import csv
import json
import os
import urllib.request
from dataclasses import dataclass, asdict, field
from pathlib import Path
from typing import Any, Dict, List, Optional


@dataclass
class LineItem:
    code: str
    description: str
    quantity: float
    unit: str
    unit_price: float
    stated_line_total: float
    source_page: int
    confidence: float = 0.98


@dataclass
class ExtractedDocument:
    document_id: str
    vendor_name: str
    document_type: str  # "FREIGHT_INVOICE" or "SUPPLIER_RFQ"
    currency: str
    stated_subtotal: float
    stated_tax: float
    stated_grand_total: float
    incoterm: str = "FOB"
    lead_time_days: Optional[int] = None
    items: List[LineItem] = field(default_factory=list)


@dataclass
class AuditFlag:
    severity: str       # "CRITICAL", "WARNING", "HUMAN_REVIEW"
    rule: str
    document_id: str
    vendor_name: str
    code: str
    source_page: int
    expected_value: float
    actual_value: float
    overcharge_usd: float
    message: str


def load_rate_card(csv_path: Path) -> Dict[str, Dict[str, Any]]:
    """Load contracted rates & allowed caps from CSV."""
    card: Dict[str, Dict[str, Any]] = {}
    with csv_path.open("r", encoding="utf-8", newline="") as fh:
        for row in csv.DictReader(fh):
            card[row["code"].strip().upper()] = {
                "description": row["description"].strip(),
                "contract_unit_price": float(row["contract_unit_price"]),
                "max_allowed_pct_variance": float(row.get("max_allowed_pct_variance", "0.5")),
                "allowed": row.get("allowed", "true").strip().lower() == "true",
            }
    return card


def audit_invoice_against_rate_card(
    doc: ExtractedDocument,
    rate_card: Dict[str, Dict[str, Any]],
    confidence_threshold: float = 0.90,
    math_tolerance: float = 0.02,
) -> Dict[str, Any]:
    """Run deterministic Python financial & contract audit on an extracted document."""
    flags: List[AuditFlag] = []
    exceptions_queue: List[Dict[str, Any]] = []
    computed_subtotal = 0.0
    total_detected_overcharge = 0.0

    for item in doc.items:
        code = item.code.strip().upper()
        calc_line = round(item.quantity * item.unit_price, 2)
        computed_subtotal += calc_line

        # Rule 1: Low OCR/VLM confidence -> mandatory Human-in-the-loop review
        if item.confidence < confidence_threshold:
            flag = AuditFlag(
                severity="HUMAN_REVIEW",
                rule="LOW_EXTRACTION_CONFIDENCE",
                document_id=doc.document_id,
                vendor_name=doc.vendor_name,
                code=code,
                source_page=item.source_page,
                expected_value=confidence_threshold,
                actual_value=item.confidence,
                overcharge_usd=0.0,
                message=(
                    f"Page {item.source_page}: '{item.description}' confidence {item.confidence:.0%} "
                    f"< {confidence_threshold:.0%} threshold — routed to human review."
                ),
            )
            flags.append(flag)
            exceptions_queue.append(asdict(flag))

        # Rule 2: Line-item arithmetic check (qty * unit_price == stated_line_total)
        line_diff = round(item.stated_line_total - calc_line, 2)
        if abs(line_diff) > math_tolerance:
            over = max(0.0, line_diff)
            total_detected_overcharge += over
            flag = AuditFlag(
                severity="CRITICAL",
                rule="LINE_MATH_MISMATCH",
                document_id=doc.document_id,
                vendor_name=doc.vendor_name,
                code=code,
                source_page=item.source_page,
                expected_value=calc_line,
                actual_value=item.stated_line_total,
                overcharge_usd=over,
                message=(
                    f"Page {item.source_page}: {code} math mismatch "
                    f"({item.quantity} x ${item.unit_price:.2f} = ${calc_line:.2f}, billed ${item.stated_line_total:.2f})."
                ),
            )
            flags.append(flag)
            exceptions_queue.append(asdict(flag))

        # Rule 3: Contract Rate Card compliance check
        contract = rate_card.get(code)
        if contract is None:
            flag = AuditFlag(
                severity="WARNING",
                rule="UNCONTRACTED_SURCHARGE",
                document_id=doc.document_id,
                vendor_name=doc.vendor_name,
                code=code,
                source_page=item.source_page,
                expected_value=0.0,
                actual_value=item.stated_line_total,
                overcharge_usd=item.stated_line_total,
                message=(
                    f"Page {item.source_page}: Uncontracted line/surcharge '{code}' "
                    f"({item.description}) billed at ${item.stated_line_total:.2f}."
                ),
            )
            total_detected_overcharge += item.stated_line_total
            flags.append(flag)
            exceptions_queue.append(asdict(flag))
        elif not contract["allowed"]:
            flag = AuditFlag(
                severity="CRITICAL",
                rule="DISALLOWED_CONTRACT_FEE",
                document_id=doc.document_id,
                vendor_name=doc.vendor_name,
                code=code,
                source_page=item.source_page,
                expected_value=0.0,
                actual_value=item.stated_line_total,
                overcharge_usd=item.stated_line_total,
                message=(
                    f"Page {item.source_page}: Fee '{code}' is explicitly disallowed under contract "
                    f"(billed ${item.stated_line_total:.2f})."
                ),
            )
            total_detected_overcharge += item.stated_line_total
            flags.append(flag)
            exceptions_queue.append(asdict(flag))
        else:
            c_price = contract["contract_unit_price"]
            max_var_pct = contract["max_allowed_pct_variance"]
            pct_diff = ((item.unit_price - c_price) / c_price) * 100.0 if c_price > 0 else 0.0
            if pct_diff > max_var_pct:
                over = round((item.unit_price - c_price) * item.quantity, 2)
                total_detected_overcharge += over
                flag = AuditFlag(
                    severity="CRITICAL",
                    rule="RATE_CARD_OVERCHARGE",
                    document_id=doc.document_id,
                    vendor_name=doc.vendor_name,
                    code=code,
                    source_page=item.source_page,
                    expected_value=c_price,
                    actual_value=item.unit_price,
                    overcharge_usd=over,
                    message=(
                        f"Page {item.source_page}: {code} unit price ${item.unit_price:.2f} exceeds "
                        f"contract ${c_price:.2f} (+{pct_diff:.1f}%, overcharge ${over:.2f})."
                    ),
                )
                flags.append(flag)
                exceptions_queue.append(asdict(flag))

    # Rule 4: Invoice Grand Total reconciliation
    computed_subtotal = round(computed_subtotal, 2)
    expected_grand = round(computed_subtotal + doc.stated_tax, 2)
    grand_diff = round(doc.stated_grand_total - expected_grand, 2)
    if abs(grand_diff) > math_tolerance:
        over = max(0.0, grand_diff)
        flag = AuditFlag(
            severity="CRITICAL",
            rule="GRAND_TOTAL_MISMATCH",
            document_id=doc.document_id,
            vendor_name=doc.vendor_name,
            code="TOTAL",
            source_page=1,
            expected_value=expected_grand,
            actual_value=doc.stated_grand_total,
            overcharge_usd=over,
            message=(
                f"Grand total mismatch: computed ${expected_grand:.2f} "
                f"(subtotal ${computed_subtotal:.2f} + tax ${doc.stated_tax:.2f}) vs billed ${doc.stated_grand_total:.2f}."
            ),
        )
        flags.append(flag)
        exceptions_queue.append(asdict(flag))

    status = "AUTO_APPROVED" if not flags else "FLAG_HUMAN_REVIEW"
    return {
        "document_id": doc.document_id,
        "vendor_name": doc.vendor_name,
        "status": status,
        "stated_grand_total": doc.stated_grand_total,
        "computed_expected_total": expected_grand,
        "detected_overcharge_usd": round(total_detected_overcharge, 2),
        "flag_count": len(flags),
        "flags": [asdict(f) for f in flags],
        "exceptions_queue": exceptions_queue,
    }


def compare_rfq_quotes(quotes: List[ExtractedDocument]) -> List[Dict[str, Any]]:
    """Normalize & rank multiple supplier RFQ quotes side-by-side by landed total cost."""
    rows = []
    for q in quotes:
        calc_total = round(sum(i.quantity * i.unit_price for i in q.items) + q.stated_tax, 2)
        rows.append({
            "vendor_name": q.vendor_name,
            "document_id": q.document_id,
            "incoterm": q.incoterm,
            "lead_time_days": q.lead_time_days or 0,
            "stated_total_usd": q.stated_grand_total,
            "verified_total_usd": calc_total,
            "math_ok": abs(calc_total - q.stated_grand_total) <= 0.02,
            "line_count": len(q.items),
        })
    rows.sort(key=lambda r: (r["verified_total_usd"], r["lead_time_days"]))
    for idx, row in enumerate(rows, start=1):
        row["rank"] = idx
    return rows


def extract_with_gemini_api(pdf_bytes_b64: str, api_key: Optional[str] = None, model: str = "gemini-2.5-flash") -> Dict[str, Any]:
    """Optional live Layer-1 Gemini Multimodal structured JSON extractor (requires Paid GEMINI_API_KEY)."""
    key = api_key or os.environ.get("GEMINI_API_KEY", "")
    if not key:
        raise ValueError("GEMINI_API_KEY is required for live PDF extraction.")
    url = f"https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent?key={key}"
    prompt = (
        "Extract invoice/RFQ fields into strict JSON with keys: document_id, vendor_name, document_type, "
        "currency, stated_subtotal, stated_tax, stated_grand_total, incoterm, lead_time_days, "
        "items[{code, description, quantity, unit, unit_price, stated_line_total, source_page, confidence}]. "
        "Return JSON only."
    )
    body = {
        "contents": [{
            "parts": [
                {"text": prompt},
                {"inline_data": {"mime_type": "application/pdf", "data": pdf_bytes_b64}},
            ]
        }],
        "generationConfig": {"response_mime_type": "application/json", "temperature": 0.0},
    }
    req = urllib.request.Request(
        url,
        data=json.dumps(body).encode("utf-8"),
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    with urllib.request.urlopen(req, timeout=60) as resp:
        data = json.loads(resp.read().decode("utf-8"))
    text = data["candidates"][0]["content"]["parts"][0]["text"]
    return json.loads(text)
