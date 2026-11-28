# 2-Layer AI + Python Freight Invoice & Supplier RFQ Auditor

A production-ready **2-layer document auditing architecture** for Logistics / 3PL / Manufacturing Sourcing / Wholesale B2B teams that breaks past the classic "85% OCR accuracy wall."

## Why 2 Layers Instead of Pure LLM / OCR?
Pure OCR or naive LLM prompts silently hallucinate totals, miss uncontracted surcharges hidden on page 3–4, and cannot be trusted to post directly into accounting/ERP systems.

This architecture separates extraction from financial verification:
1. **Layer 1 (Multimodal Extraction + Page Citations):** Extracts unstructured PDF line items via Gemini Multimodal API with mandatory `source_page` citations and `confidence` scores.
2. **Layer 2 (Deterministic Python Audit Engine):** Never trusts AI math. Independently verifies:
   - Line-item arithmetic (`qty × unit_price == stated_line_total`)
   - Grand-total reconciliation (`sum(lines) + tax == stated_grand_total`)
   - Contract Rate Card compliance (flags rate overcharges, disallowed detention/waiting fees, and uncontracted miscellaneous surcharges)
   - Mandatory **Human-in-the-Loop Exception Queue** (`exceptions_queue.json`) for any blurry/low-confidence field (`<90%`) before ERP import.

```mermaid
flowchart LR
    PDF["Messy Multi-Page PDF\n(Freight Invoice / Supplier RFQ)"] --> L1["Layer 1: Gemini Multimodal\nStructured JSON + Page Citations"]
    L1 --> L2["Layer 2: Deterministic Python\nMath + Contract Rate Card Audit"]
    L2 -->|"0 Flags & >=90% Conf"| ERP["AUTO_APPROVED\nCSV / Excel / ERP Export"]
    L2 -->|"Overcharge / Low Conf"| HITL["FLAG_HUMAN_REVIEW\nexceptions_queue.json + Page #"]
```

## Quick Start (Zero Paid API Keys Needed for Local Demo)
Requires Python 3.9+ (standard library only):

```bash
# 1. Run end-to-end freight overcharge audit + 3-vendor RFQ comparison
python src/demo_runner.py

# 2. Run automated unit & edge-case tests
python -m unittest discover -s tests -v
```
