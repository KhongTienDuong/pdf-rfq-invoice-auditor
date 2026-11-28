"""Automated unit & edge-case tests for 2-layer PDF/RFQ & Freight Invoice Auditor."""
from __future__ import annotations

import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))

from auditor import (
    ExtractedDocument,
    LineItem,
    audit_invoice_against_rate_card,
    compare_rfq_quotes,
    load_rate_card,
)


class TestTwoLayerAuditor(unittest.TestCase):
    def setUp(self) -> None:
        self.root = Path(__file__).resolve().parent.parent
        self.rate_card = load_rate_card(self.root / "sample_data" / "contract_rate_card.csv")

    def test_clean_invoice_auto_approves_with_zero_flags(self) -> None:
        doc = ExtractedDocument(
            "INV-CLEAN", "Good Carrier", "FREIGHT_INVOICE", "USD", 2870.0, 0.0, 2870.0,
            items=[
                LineItem("FRT-OCEAN-40HC", "Ocean", 1, "CNTR", 2450.0, 2450.0, 1, 0.99),
                LineItem("THC-DEST", "THC", 1, "CNTR", 420.0, 420.0, 1, 0.98),
            ],
        )
        res = audit_invoice_against_rate_card(doc, self.rate_card)
        self.assertEqual(res["status"], "AUTO_APPROVED")
        self.assertEqual(res["flag_count"], 0)
        self.assertEqual(res["detected_overcharge_usd"], 0.0)

    def test_detects_rate_card_overcharge_and_disallowed_fee(self) -> None:
        doc = ExtractedDocument(
            "INV-OVER", "Bad Carrier", "FREIGHT_INVOICE", "USD", 705.0, 0.0, 705.0,
            items=[
                LineItem("FSC-FUEL", "Fuel", 2, "CNTR", 215.0, 430.0, 2, 0.97),  # +$70 overcharge
                LineItem("DET-WAIT", "Detention", 1, "LOT", 275.0, 275.0, 3, 0.96),  # Disallowed
            ],
        )
        res = audit_invoice_against_rate_card(doc, self.rate_card)
        rules = {f["rule"] for f in res["flags"]}
        self.assertIn("RATE_CARD_OVERCHARGE", rules)
        self.assertIn("DISALLOWED_CONTRACT_FEE", rules)
        self.assertEqual(res["detected_overcharge_usd"], 345.0)

    def test_detects_line_math_and_grand_total_mismatch(self) -> None:
        doc = ExtractedDocument(
            "INV-MATH", "Typo Carrier", "FREIGHT_INVOICE", "USD", 500.0, 0.0, 600.0,
            items=[LineItem("CUS-CLEAR", "Customs", 2, "ENTRY", 135.0, 300.0, 1, 0.99)],
        )
        res = audit_invoice_against_rate_card(doc, self.rate_card)
        rules = {f["rule"] for f in res["flags"]}
        self.assertIn("LINE_MATH_MISMATCH", rules)
        self.assertIn("GRAND_TOTAL_MISMATCH", rules)

    def test_low_confidence_routes_to_human_exception_queue(self) -> None:
        doc = ExtractedDocument(
            "INV-BLUR", "Scan Carrier", "FREIGHT_INVOICE", "USD", 135.0, 0.0, 135.0,
            items=[LineItem("CUS-CLEAR", "Customs", 1, "ENTRY", 135.0, 135.0, 4, 0.78)],
        )
        res = audit_invoice_against_rate_card(doc, self.rate_card)
        self.assertEqual(res["status"], "FLAG_HUMAN_REVIEW")
        self.assertEqual(res["exceptions_queue"][0]["rule"], "LOW_EXTRACTION_CONFIDENCE")
        self.assertEqual(res["exceptions_queue"][0]["source_page"], 4)

    def test_rfq_comparison_ranks_cheapest_and_flags_math_error(self) -> None:
        quotes = [
            ExtractedDocument("Q1", "Vendor A", "SUPPLIER_RFQ", "USD", 5000.0, 0.0, 5000.0, "FOB", 15,
                              [LineItem("SKU1", "Part", 1000, "PCS", 5.0, 5000.0, 1)]),
            ExtractedDocument("Q2", "Vendor B", "SUPPLIER_RFQ", "USD", 4500.0, 0.0, 4800.0, "FOB", 20,
                              [LineItem("SKU1", "Part", 1000, "PCS", 4.5, 4500.0, 1)]),
        ]
        ranked = compare_rfq_quotes(quotes)
        self.assertEqual(ranked[0]["vendor_name"], "Vendor B")
        self.assertFalse(ranked[0]["math_ok"])
        self.assertTrue(ranked[1]["math_ok"])


if __name__ == "__main__":
    unittest.main(verbosity=2)
