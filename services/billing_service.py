import re
import json
import logging
from datetime import datetime
from difflib import SequenceMatcher

from core.extensions import db
from models.user import User, AuditTrailLog
from models.patient import Patient
from models.document import MedicalDocument, ExtractedField, BillingAuditRecord
from services.patient_service import normalize_test_name
from services.prescription_service import extract_prescription_details, compute_string_similarity

logger = logging.getLogger(__name__)

# Common diagnostic panels and their bundled components for unbundling detection
KNOWN_BUNDLED_PANELS = {
    "lipid profile": [
        "total cholesterol", "cholesterol", "hdl", "ldl", "vldl", "triglycerides", "lipid"
    ],
    "complete blood count": [
        "hemoglobin", "hb", "platelet count", "platelets", "wbc", "rbc", "hematocrit", "cbc"
    ],
    "liver function test": [
        "bilirubin", "sgot", "sgpt", "alkaline phosphatase", "total protein", "albumin", "lft"
    ],
    "kidney function test": [
        "serum creatinine", "creatinine", "blood urea", "bun", "uric acid", "kft"
    ],
    "thyroid profile": [
        "t3", "t4", "tsh", "free t3", "free t4"
    ],
    "health checkup package": [
        "hemoglobin", "glucose", "cholesterol", "creatinine", "cbc", "lipid"
    ],
    "surgical package": [
        "ot charges", "anesthesia", "surgeon fee", "dressing", "iv line"
    ],
}

# Standard clinical & hospital tariff reference benchmarks (INR ceiling per unit/session)
TARIFF_BENCHMARKS = {
    "consultation": {"default_max": 3000.0, "label": "Outpatient / Specialist Consultation"},
    "pharmacy": {"default_max": 2500.0, "label": "Standard Medication Line Item"},
    "investigation": {"default_max": 4000.0, "label": "Routine Laboratory Investigation"},
    "procedure_rules": {
        "dressing": 1200.0,
        "iv line": 1500.0,
        "cannulation": 1500.0,
        "catheter": 2500.0,
        "nebulization": 1000.0,
        "ecg": 1500.0,
        "x-ray": 2500.0,
        "ultrasound": 4000.0,
        "icu": 25000.0,
        "ward": 8000.0,
        "room": 10000.0,
        "surgery": 150000.0,
    },
}


def _infer_billing_category(desc_lower: str) -> str:
    if any(k in desc_lower for k in ("tab", "cap", "inj", "syrup", "ointment", "mg", "tablet", "capsule", "pharma", "medicine")):
        return "pharmacy"
    if any(k in desc_lower for k in ("test", "panel", "profile", "blood", "sugar", "glucose", "cholesterol", "cbc", "lft", "kft", "thyroid", "hb", "wbc", "rbc", "platelet")):
        return "investigation"
    if any(k in desc_lower for k in ("consultation", "visit", "doctor fee", "physician", "opd fee")):
        return "consultation"
    if any(k in desc_lower for k in ("room", "bed", "icu", "ward", "nursing", "admission")):
        return "room_charge"
    if any(k in desc_lower for k in ("surgery", "procedure", "dressing", "catheter", "iv line", "cannulation", "nebulization", "ecg", "x-ray", "ultrasound", "scan", "anesthesia")):
        return "procedure"
    if any(k in desc_lower for k in ("misc", "miscellaneous", "consumable", "supplies", "sundries")):
        return "miscellaneous"
    return "other"


def parse_currency_amount(val_str: str) -> float:
    """Safely extracts a float monetary amount from a formatted string (e.g. '$1,250.50' or 'Rs. 450.00')."""
    if not val_str:
        return 0.0
    cleaned = re.sub(r"[^\d.]", "", str(val_str))
    if not cleaned:
        return 0.0
    try:
        # Handle multiple decimal points if OCR misrecognized
        parts = cleaned.split(".")
        if len(parts) > 2:
            cleaned = parts[0] + "." + "".join(parts[1:])
        return float(cleaned)
    except Exception:
        return 0.0


def extract_billing_line_items(bill_doc: MedicalDocument) -> dict:
    """
    Extracts line items, billed subtotal/total, tax, and metadata from an uploaded medical bill.
    Supports structured ExtractedField entries as well as regex OCR line-by-line parsing.
    """
    fields = bill_doc.extracted_fields.all()
    line_items = []
    total_amount = 0.0
    subtotal_amount = 0.0
    tax_amount = 0.0
    bill_date = None
    patient_name = None

    for f in fields:
        cat = f.field_category
        val = f.display_value or ""
        lbl = (f.field_label or f.field_name or "").lower()

        if cat == "billing_total" or "total" in lbl or "grand total" in lbl:
            amt = parse_currency_amount(val)
            if amt > total_amount:
                total_amount = amt
        elif "subtotal" in lbl:
            subtotal_amount = parse_currency_amount(val)
        elif "tax" in lbl or "gst" in lbl or "vat" in lbl:
            tax_amount = parse_currency_amount(val)
        elif cat == "patient" and not patient_name:
            patient_name = val
        elif cat == "date" and not bill_date:
            try:
                bill_date = datetime.strptime(val.strip()[:10], "%Y-%m-%d")
            except Exception:
                pass
        elif cat in ("billing_item", "billing", "line_item"):
            item_name = f.field_label or f.field_name or "Service Item"
            cost = parse_currency_amount(f.extracted_value or val)
            qty = 1.0
            cat_type = _infer_billing_category(item_name.lower())

            line_items.append({
                "item_name": item_name.strip(),
                "canonical_name": normalize_test_name(item_name) if cat_type == "investigation" else item_name.strip().title(),
                "category": cat_type,
                "quantity": qty,
                "unit_price": cost,
                "total_price": round(cost * qty, 2),
            })

    # Fallback to OCR text parsing if structured items were sparse
    if len(line_items) == 0 and bill_doc.extracted_text_raw:
        lines = bill_doc.extracted_text_raw.splitlines()
        for line in lines:
            line_str = line.strip()
            if not line_str:
                continue
            # Support optional currency prefix & optional qty x unit price format
            qty = 1.0
            match_qty = re.search(r"^(.+?)\s+[xX×]\s*(\d+(?:\.\d+)?)\s+(?:Rs\.?|₹|INR|\$)?\s*(\d[\d,]*(?:\.\d{1,2})?)\s*$", line_str)
            match = match_qty or re.search(r"^(.+?)\s+(?:Rs\.?|₹|INR|\$)?\s*(\d[\d,]*(?:\.\d{1,2})?)\s*$", line_str)
            if match:
                desc = match.group(1).strip(" :-")
                if match_qty:
                    qty = float(match_qty.group(2))
                    total_val = parse_currency_amount(match_qty.group(3))
                    cost = round(total_val / max(qty, 1.0), 2)
                else:
                    total_val = parse_currency_amount(match.group(2))
                    cost = total_val
                if total_val > 0 and not any(term in desc.lower() for term in ("total", "subtotal", "tax", "gst", "balance", "paid", "invoice no", "bill no", "date")):
                    cat_type = _infer_billing_category(desc.lower())
                    line_items.append({
                        "item_name": desc,
                        "canonical_name": normalize_test_name(desc) if cat_type == "investigation" else desc.title(),
                        "category": cat_type,
                        "quantity": qty,
                        "unit_price": cost,
                        "total_price": round(total_val, 2),
                    })

    # If total_amount was not explicitly extracted, sum from items
    items_sum = sum(item["total_price"] for item in line_items)
    if total_amount == 0.0 and items_sum > 0:
        total_amount = round(items_sum + tax_amount, 2)

    return {
        "patient_name": patient_name or (bill_doc.patient.full_name if bill_doc.patient else "Patient"),
        "bill_date": bill_date or bill_doc.upload_timestamp or datetime.utcnow(),
        "total_amount": round(total_amount, 2),
        "subtotal_amount": round(subtotal_amount, 2),
        "tax_amount": round(tax_amount, 2),
        "line_items": line_items,
    }


def audit_medical_bill(bill_doc_id: int, prescription_doc_id: int = None, lab_doc_id: int = None) -> dict:
    """
    Performs forensic medical billing discrepancy audit:
    1. Mathematical Sum Verification: line items sum vs total billed.
    2. Duplicate Billing Items Check: redundant items on the bill.
    3. Bill vs Prescription Cross-Check: unprescribed medications or procedures billed.
    4. Bill vs Lab Report Cross-Check: diagnostic tests billed that were never performed.
    5. Unbundled Services Detection: package components billed individually alongside package.
    6. Computes Billing Discrepancy Score (0 - 100) and saves BillingAuditRecord.
    """
    bill_doc = MedicalDocument.query.get(bill_doc_id)
    if not bill_doc:
        raise ValueError(f"Medical Bill document #{bill_doc_id} not found.")

    prescription_doc = MedicalDocument.query.get(prescription_doc_id) if prescription_doc_id else None
    lab_doc = MedicalDocument.query.get(lab_doc_id) if lab_doc_id else None

    # Step 1: Extract bill details
    bill_info = extract_billing_line_items(bill_doc)
    line_items = bill_info["line_items"]
    total_billed = bill_info["total_amount"]
    calculated_sum = round(sum(item["total_price"] for item in line_items), 2)

    findings = []
    deductions = 0.0

    # 1. Mathematical Sum Verification
    # Account for optional tax
    expected_with_tax = round(calculated_sum + bill_info["tax_amount"], 2)
    math_diff = abs(total_billed - expected_with_tax)
    math_valid = math_diff <= 1.0  # Allow minor rounding tolerance

    if not math_valid and total_billed > 0 and calculated_sum > 0:
        deductions += 25.0
        findings.append({
            "code": "MATH_SUM_MISMATCH",
            "severity": "critical",
            "message": f"Mathematical sum mismatch: Total billed amount ({total_billed:.2f}) does not equal line items sum ({calculated_sum:.2f} + tax {bill_info['tax_amount']:.2f}). Unaccounted discrepancy: {math_diff:.2f}.",
            "discrepancy_amount": round(math_diff, 2),
        })

    # 2. Duplicate Billing Items Check
    seen_items = {}
    duplicate_items = []
    for item in line_items:
        key = item["item_name"].strip().lower()
        if key in seen_items:
            duplicate_items.append(item)
        else:
            seen_items[key] = item

    if duplicate_items:
        dup_cost = sum(d["total_price"] for d in duplicate_items)
        deduction = min(len(duplicate_items) * 20.0, 40.0)
        deductions += deduction
        dup_names = [d["item_name"] for d in duplicate_items]
        findings.append({
            "code": "DUPLICATE_LINE_ITEMS",
            "severity": "critical",
            "message": f"{len(duplicate_items)} duplicate service item(s) found on bill: {', '.join(dup_names)}. Redundant charge: {dup_cost:.2f}.",
            "discrepancy_amount": round(dup_cost, 2),
        })

    # 3. Bill vs Prescription Cross-Check (Unprescribed Medications / Tests)
    unprescribed_items = []
    if prescription_doc:
        rx_info = extract_prescription_details(prescription_doc)
        prescribed_meds = [m.lower() for m in rx_info["medicines"]]
        ordered_tests = [t.lower() for t in rx_info["ordered_tests"]]

        for item in line_items:
            item_name_lower = item["item_name"].lower()
            if item["category"] == "pharmacy":
                # Check if medication is prescribed
                is_prescribed = any(
                    compute_string_similarity(rx_m, item_name_lower) >= 60.0 or any(part in rx_m for part in item_name_lower.split() if len(part) > 3)
                    for rx_m in prescribed_meds
                )
                if not is_prescribed:
                    unprescribed_items.append(item)

        if unprescribed_items:
            unprescribed_cost = sum(u["total_price"] for u in unprescribed_items)
            deduction = min(len(unprescribed_items) * 15.0, 30.0)
            deductions += deduction
            unprescribed_names = [u["item_name"] for u in unprescribed_items]
            findings.append({
                "code": "UNPRESCRIBED_MEDICATIONS_BILLED",
                "severity": "warning",
                "message": f"{len(unprescribed_items)} medication(s) billed without corresponding physician prescription: {', '.join(unprescribed_names)}. Billed amount: {unprescribed_cost:.2f}.",
                "discrepancy_amount": round(unprescribed_cost, 2),
            })

    # 4. Bill vs Diagnostic Lab Report Cross-Check (Unperformed Tests / Phantom Billing)
    unperformed_tests = []
    if lab_doc:
        lab_fields = lab_doc.extracted_fields.all()
        performed_tests = []
        for f in lab_fields:
            if f.field_category == "lab_test":
                performed_tests.append(normalize_test_name(f.field_label or f.field_name).lower())

        for item in line_items:
            if item["category"] == "investigation":
                item_canon = item["canonical_name"].lower()
                was_performed = any(
                    p in item_canon or item_canon in p or compute_string_similarity(p, item_canon) >= 70.0
                    for p in performed_tests
                )
                if not was_performed:
                    unperformed_tests.append(item)

        if unperformed_tests:
            phantom_cost = sum(u["total_price"] for u in unperformed_tests)
            deduction = min(len(unperformed_tests) * 20.0, 40.0)
            deductions += deduction
            unperformed_names = [u["item_name"] for u in unperformed_tests]
            findings.append({
                "code": "UNPERFORMED_TESTS_BILLED",
                "severity": "critical",
                "message": f"Phantom billing detected: {len(unperformed_tests)} diagnostic investigation(s) billed were not found in clinical lab report: {', '.join(unperformed_names)}. Billed charge: {phantom_cost:.2f}.",
                "discrepancy_amount": round(phantom_cost, 2),
            })

    # 5. Unbundled Charges Detection (Unbundling Fraud)
    unbundled_items = []
    billed_names = [i["item_name"].lower() for i in line_items]
    for panel_name, sub_components in KNOWN_BUNDLED_PANELS.items():
        # Check if the overall panel is billed
        has_panel = any(panel_name in name for name in billed_names)
        if has_panel:
            # Check if any sub-components are ALSO billed separately
            for item in line_items:
                item_name_lower = item["item_name"].lower()
                if item_name_lower != panel_name and any(comp in item_name_lower for comp in sub_components):
                    unbundled_items.append(item)

    if unbundled_items:
        unbundled_cost = sum(u["total_price"] for u in unbundled_items)
        deductions += 20.0
        unbundled_names = [u["item_name"] for u in unbundled_items]
        findings.append({
            "code": "UNBUNDLED_CHARGES_DETECTED",
            "severity": "critical",
            "message": f"Unbundling detected: Components billed separately alongside comprehensive package: {', '.join(unbundled_names)}. Extra charged: {unbundled_cost:.2f}.",
            "discrepancy_amount": round(unbundled_cost, 2),
        })

    # 6. Repeated Similar Service Charge Detection (Fuzzy/Same-Category Repetition)
    repeated_charges = []
    exact_dup_names = {d["item_name"].strip().lower() for d in duplicate_items}
    for i_idx in range(len(line_items)):
        for j_idx in range(i_idx + 1, len(line_items)):
            n1 = line_items[i_idx]["item_name"].strip().lower()
            n2 = line_items[j_idx]["item_name"].strip().lower()
            if n1 == n2:
                continue  # Already covered under DUPLICATE_LINE_ITEMS
            if line_items[i_idx]["category"] == line_items[j_idx]["category"]:
                sim = compute_string_similarity(n1, n2)
                if sim >= 80.0:
                    repeated_charges.append({
                        "item_a": line_items[i_idx]["item_name"],
                        "item_b": line_items[j_idx]["item_name"],
                        "similarity": round(sim, 1),
                        "charge": line_items[j_idx]["total_price"],
                    })

    if repeated_charges:
        rep_cost = sum(r["charge"] for r in repeated_charges)
        deductions += min(len(repeated_charges) * 15.0, 30.0)
        findings.append({
            "code": "REPEATED_SERVICE_CHARGES",
            "severity": "warning",
            "message": f"{len(repeated_charges)} repeated/near-duplicate service charge(s) detected: " + "; ".join(f"'{r['item_a']}' & '{r['item_b']}'" for r in repeated_charges) + ".",
            "discrepancy_amount": round(rep_cost, 2),
        })

    # 7. Cross-Bill Duplicate Invoice Detection
    duplicate_bills = []
    try:
        from models.document import DuplicateRecord
        other_bills = MedicalDocument.query.filter(
            MedicalDocument.patient_id == bill_doc.patient_id,
            MedicalDocument.document_id != bill_doc.document_id,
            MedicalDocument.document_type.in_(["bill", "invoice"]),
        ).all()
        dup_links = DuplicateRecord.query.filter(
            (DuplicateRecord.document_id == bill_doc.document_id) | (DuplicateRecord.matched_document_id == bill_doc.document_id)
        ).all()
        dup_linked_ids = {
            (d.matched_document_id if d.document_id == bill_doc.document_id else d.document_id)
            for d in dup_links
        }
        for ob in other_bills:
            ob_info = extract_billing_line_items(ob)
            same_total = (total_billed > 0 and abs(ob_info["total_amount"] - total_billed) < 1.0)
            if ob.document_id in dup_linked_ids or (same_total and len(ob_info["line_items"]) == len(line_items) and len(line_items) > 0):
                duplicate_bills.append({
                    "matched_doc_id": ob.document_id,
                    "filename": ob.original_filename,
                    "matched_total": ob_info["total_amount"],
                })
    except Exception:
        pass

    if duplicate_bills:
        deductions += 30.0
        findings.append({
            "code": "DUPLICATE_BILL_SUBMISSION",
            "severity": "critical",
            "message": f"Cross-bill duplicate detected: Invoice matches {len(duplicate_bills)} prior bill(s) (#{', #'.join(str(b['matched_doc_id']) for b in duplicate_bills)}).",
            "discrepancy_amount": round(total_billed, 2),
        })

    # 8. Consultation Fee Analysis
    consult_items = [i for i in line_items if i["category"] == "consultation"]
    consult_total = round(sum(i["total_price"] for i in consult_items), 2)
    consult_overcharges = [
        i for i in consult_items if i["unit_price"] > TARIFF_BENCHMARKS["consultation"]["default_max"]
    ]
    consultation_analysis = {
        "count": len(consult_items),
        "total_amount": consult_total,
        "benchmark_ceiling": TARIFF_BENCHMARKS["consultation"]["default_max"],
        "overcharge_items": consult_overcharges,
        "status": "Flagged" if (consult_overcharges or len(consult_items) >= 3) else "Normal",
    }
    if consult_overcharges:
        excess = round(sum(i["unit_price"] - TARIFF_BENCHMARKS["consultation"]["default_max"] for i in consult_overcharges), 2)
        deductions += 15.0
        findings.append({
            "code": "CONSULTATION_FEE_OVERCHARGE",
            "severity": "warning",
            "message": f"High consultation fee detected ({len(consult_overcharges)} item(s) above benchmark ₹{TARIFF_BENCHMARKS['consultation']['default_max']:,.0f}). Excess: ₹{excess:,.2f}.",
            "discrepancy_amount": excess,
        })

    # 9. Procedure & Room Charge Comparison against Benchmarks
    proc_items = [i for i in line_items if i["category"] in ("procedure", "room_charge")]
    proc_overcharges = []
    proc_comparisons = []
    for p_item in proc_items:
        p_low = p_item["item_name"].lower()
        bench_max = None
        for kw, limit in TARIFF_BENCHMARKS["procedure_rules"].items():
            if kw in p_low:
                bench_max = limit
                break
        bench_max = bench_max or 15000.0
        is_high = p_item["unit_price"] > bench_max
        proc_comparisons.append({
            "item_name": p_item["item_name"],
            "billed_price": p_item["unit_price"],
            "benchmark_max": bench_max,
            "excess_amount": round(max(0.0, p_item["unit_price"] - bench_max), 2),
            "flagged": is_high,
        })
        if is_high:
            proc_overcharges.append(p_item)

    if proc_overcharges:
        excess_proc = round(sum(pc["excess_amount"] for pc in proc_comparisons if pc["flagged"]), 2)
        deductions += 15.0
        findings.append({
            "code": "PROCEDURE_CHARGE_OVERCHARGE",
            "severity": "warning",
            "message": f"{len(proc_overcharges)} procedure/room charge(s) exceed standard hospital tariff benchmark: {', '.join(i['item_name'] for i in proc_overcharges)}. Excess: ₹{excess_proc:,.2f}.",
            "discrepancy_amount": excess_proc,
        })

    # 10. Medicine Billing Comparison & Lab Billing Benchmark Summary
    med_items = [i for i in line_items if i["category"] == "pharmacy"]
    med_overcharges = [i for i in med_items if i["unit_price"] > TARIFF_BENCHMARKS["pharmacy"]["default_max"]]
    if med_overcharges:
        med_excess = round(sum(i["unit_price"] - TARIFF_BENCHMARKS["pharmacy"]["default_max"] for i in med_overcharges), 2)
        deductions += 10.0
        findings.append({
            "code": "MEDICINE_PRICE_ANOMALY",
            "severity": "warning",
            "message": f"{len(med_overcharges)} billed medicine item(s) exceed outpatient MRP benchmark (₹{TARIFF_BENCHMARKS['pharmacy']['default_max']:,.0f}).",
            "discrepancy_amount": med_excess,
        })

    lab_items = [i for i in line_items if i["category"] == "investigation"]
    lab_overcharges = [i for i in lab_items if i["unit_price"] > TARIFF_BENCHMARKS["investigation"]["default_max"]]
    if lab_overcharges:
        lab_excess = round(sum(i["unit_price"] - TARIFF_BENCHMARKS["investigation"]["default_max"] for i in lab_overcharges), 2)
        deductions += 10.0
        findings.append({
            "code": "LAB_TEST_OVERCHARGE",
            "severity": "warning",
            "message": f"{len(lab_overcharges)} billed lab investigation(s) exceed routine tariff benchmark (₹{TARIFF_BENCHMARKS['investigation']['default_max']:,.0f}).",
            "discrepancy_amount": lab_excess,
        })

    # 11. Unusual Billing Patterns (High Misc/Consumables or Round-Number Inflation)
    unusual_patterns = []
    misc_total = sum(i["total_price"] for i in line_items if i["category"] == "miscellaneous")
    if total_billed > 0 and misc_total > 0 and (misc_total / total_billed) > 0.25:
        unusual_patterns.append({
            "pattern": "High Unitemized Miscellaneous / Consumables",
            "detail": f"Miscellaneous/consumables account for {round((misc_total / total_billed) * 100.0, 1)}% (₹{misc_total:,.2f}) of total bill.",
        })
        deductions += 15.0
        findings.append({
            "code": "UNUSUAL_BILLING_PATTERN",
            "severity": "warning",
            "message": unusual_patterns[-1]["detail"],
            "discrepancy_amount": round(misc_total, 2),
        })

    large_round_items = [i for i in line_items if i["total_price"] >= 500.0 and (i["total_price"] % 500.0 == 0)]
    if len(line_items) >= 4 and len(large_round_items) == len(line_items):
        unusual_patterns.append({
            "pattern": "Uniform Round-Number Billing Clustering",
            "detail": f"All {len(line_items)} billed items are exact multiples of ₹500, suggesting estimated rather than itemized billing.",
        })
        deductions += 10.0
        findings.append({
            "code": "ROUND_NUMBER_CLUSTERING",
            "severity": "warning",
            "message": unusual_patterns[-1]["detail"],
            "discrepancy_amount": 0.0,
        })

    category_totals = {}
    for item in line_items:
        c = item["category"]
        category_totals[c] = round(category_totals.get(c, 0.0) + item["total_price"], 2)

    # Calculate final discrepancy score (100 = completely clean, <60 = flagged)
    discrepancy_score = max(round(100.0 - deductions, 1), 0.0)

    if discrepancy_score >= 85.0:
        audit_status = "clean"
    elif discrepancy_score >= 60.0:
        audit_status = "minor_discrepancy"
    else:
        audit_status = "flagged"

    # Persist audit record in database
    audit_record = BillingAuditRecord(
        bill_doc_id=bill_doc_id,
        prescription_doc_id=prescription_doc_id,
        lab_doc_id=lab_doc_id,
        patient_id=bill_doc.patient_id,
        total_billed_amount=total_billed,
        calculated_sum_amount=calculated_sum,
        math_discrepancy_amount=round(math_diff, 2),
        math_valid=math_valid,
        line_items_count=len(line_items),
        duplicate_items_count=len(duplicate_items),
        unprescribed_items_count=len(unprescribed_items),
        unperformed_lab_items_count=len(unperformed_tests),
        unbundled_items_count=len(unbundled_items),
        discrepancy_score=discrepancy_score,
        audit_status=audit_status,
        line_items_json=json.dumps(line_items),
        findings_json=json.dumps(findings),
        audited_at=datetime.utcnow(),
    )
    db.session.add(audit_record)
    db.session.commit()

    return {
        "audit_id": audit_record.audit_id,
        "bill_doc_id": bill_doc_id,
        "patient_name": bill_info["patient_name"],
        "bill_date": bill_info["bill_date"].strftime("%Y-%m-%d"),
        "total_billed_amount": total_billed,
        "calculated_sum_amount": calculated_sum,
        "math_discrepancy_amount": round(math_diff, 2),
        "math_valid": math_valid,
        "line_items": line_items,
        "duplicate_items": duplicate_items,
        "unprescribed_items": unprescribed_items,
        "unperformed_tests": unperformed_tests,
        "unbundled_items": unbundled_items,
        "repeated_charges": repeated_charges,
        "duplicate_bills": duplicate_bills,
        "consultation_analysis": consultation_analysis,
        "procedure_comparison": proc_comparisons,
        "medicine_comparison": {
            "count": len(med_items),
            "total_amount": round(sum(i["total_price"] for i in med_items), 2),
            "unprescribed_count": len(unprescribed_items),
            "overcharge_items": med_overcharges,
        },
        "lab_verification": {
            "count": len(lab_items),
            "total_amount": round(sum(i["total_price"] for i in lab_items), 2),
            "unperformed_count": len(unperformed_tests),
            "overcharge_items": lab_overcharges,
        },
        "unusual_patterns": unusual_patterns,
        "category_totals": category_totals,
        "discrepancy_score": discrepancy_score,
        "audit_status": audit_status,
        "findings": findings,
        "audited_at": audit_record.audited_at.strftime("%Y-%m-%d %H:%M:%S"),
    }
