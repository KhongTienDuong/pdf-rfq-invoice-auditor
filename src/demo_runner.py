"""
Live End-to-End Demo Runner for 2-Layer Freight Invoice Audit & Supplier RFQ Comparison
(Zero external dependencies, zero paid API keys required for local demo!)
"""
from __future__ import annotations

import csv
import json
import sys
from pathlib import Path

sys.stdout.reconfigure(encoding="utf-8", errors="replace")

from auditor import (
    ExtractedDocument,
    LineItem,
    audit_invoice_against_rate_card,
    compare_rfq_quotes,
    load_rate_card,
)


def main() -> None:
    root = Path(__file__).resolve().parent.parent
    rate_card = load_rate_card(root / "sample_data" / "contract_rate_card.csv")
    out_dir = root / "demo_output"
    out_dir.mkdir(parents=True, exist_ok=True)

    # 1. Sample 4-page Freight Invoice containing realistic hidden overcharges & scan blur
    freight_invoice = ExtractedDocument(
        document_id="INV-3PL-2026-8841",
        vendor_name="Pacific Freight Logistics LLC",
        document_type="FREIGHT_INVOICE",
        currency="USD",
        stated_subtotal=6780.00,
        stated_tax=0.00,
        stated_grand_total=6880.00,  # Intentional $100 grand-total discrepancy!
        items=[
            LineItem("FRT-OCEAN-40HC", "Ocean Freight 40ft HC (HPH->LAX)", 2, "CNTR", 2450.00, 4900.00, source_page=1, confidence=0.99),
            LineItem("THC-DEST", "Destination THC", 2, "CNTR", 420.00, 840.00, source_page=2, confidence=0.98),
            # Hidden +19.4% Fuel Surcharge overcharge vs $180 contract cap!
            LineItem("FSC-FUEL", "Emergency Fuel Surcharge", 2, "CNTR", 215.00, 430.00, source_page=2, confidence=0.96),
            # Disallowed Port Detention fee billed without pre-approval!
            LineItem("DET-WAIT", "Port Detention Waiting (3 hrs)", 1, "LOT", 275.00, 275.00, source_page=3, confidence=0.95),
            # Uncontracted mystery admin fee + blurry scan confidence 0.82 -> Human review!
            LineItem("MISC-DOC", "Manual Paperwork Handling Fee", 1, "LOT", 65.00, 65.00, source_page=4, confidence=0.82),
            LineItem("CUS-CLEAR", "Customs Brokerage Clearance", 2, "ENTRY", 135.00, 270.00, source_page=4, confidence=0.99),
        ],
    )

    audit = audit_invoice_against_rate_card(freight_invoice, rate_card)

    print("=== PART 1: 2-LAYER FREIGHT INVOICE AUDIT (VS CONTRACT RATE CARD) ===")
    print(f"Document: {audit['document_id']} | Vendor: {audit['vendor_name']}")
    print(f"Status:   {audit['status']} | Flags Found: {audit['flag_count']}")
    print(f"Billed:   ${audit['stated_grand_total']:,.2f} | Expected Clean Total: ${audit['computed_expected_total']:,.2f}")
    print(f"Detected Overcharges / Uncontracted Fees: ${audit['detected_overcharge_usd']:,.2f}\n")

    for f in audit["flags"]:
        print(f"  [{f['severity']:12s}] {f['rule']:26s} | {f['message']}")

    # Export Exceptions Queue JSON & Reconciliation CSV
    (out_dir / "exceptions_queue.json").write_text(
        json.dumps(audit["exceptions_queue"], indent=2), encoding="utf-8"
    )
    csv_out = out_dir / "freight_audit_report.csv"
    with csv_out.open("w", encoding="utf-8", newline="") as fh:
        w = csv.DictWriter(
            fh,
            fieldnames=["severity", "rule", "code", "source_page", "expected_value", "actual_value", "overcharge_usd", "message"],
        )
        w.writeheader()
        for f in audit["flags"]:
            w.writerow({k: f[k] for k in w.fieldnames})

    # 2. Sample 3-Vendor Manufacturing RFQ Comparison
    rfq_quotes = [
        ExtractedDocument(
            "RFQ-VN-01", "VietPack OEM Co., Ltd", "SUPPLIER_RFQ", "USD", 14200.0, 0.0, 14200.0,
            incoterm="FOB Hai Phong", lead_time_days=18,
            items=[LineItem("BOX-500", "Corrugated Export Box", 10000, "PCS", 1.42, 14200.0, 1)],
        ),
        ExtractedDocument(
            "RFQ-CN-02", "Shenzhen FlexBox Factory", "SUPPLIER_RFQ", "USD", 13900.0, 0.0, 14350.0,  # Math mismatch!
            incoterm="FOB Shenzhen", lead_time_days=24,
            items=[LineItem("BOX-500", "Corrugated Export Box", 10000, "PCS", 1.39, 13900.0, 1)],
        ),
        ExtractedDocument(
            "RFQ-MY-03", "Penang Industrial Packaging", "SUPPLIER_RFQ", "USD", 15100.0, 0.0, 15100.0,
            incoterm="CIF Los Angeles", lead_time_days=21,
            items=[LineItem("BOX-500", "Corrugated Export Box", 10000, "PCS", 1.51, 15100.0, 1)],
        ),
    ]
    ranked = compare_rfq_quotes(rfq_quotes)
    print("\n=== PART 2: MULTI-SUPPLIER RFQ QUOTE NORMALIZATION ===")
    for r in ranked:
        math_badge = "MATH_OK" if r["math_ok"] else "MATH_MISMATCH!"
        print(
            f"  #{r['rank']} | {r['vendor_name']:28s} | {r['incoterm']:15s} | "
            f"Lead={r['lead_time_days']}d | Verified=${r['verified_total_usd']:,.2f} ({math_badge})"
        )


if __name__ == "__main__":
    main()
