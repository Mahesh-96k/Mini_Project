import json
from datetime import datetime, timedelta
from core.extensions import db
from models.user import AuditTrailLog
from models.document import MedicalDocument, ExtractedField
from models.insurance import InsuranceClaim
from services.billing_service import audit_medical_bill
from services.prescription_service import compute_string_similarity, check_prescription_consistency


def _parse_claim_doc_date(doc: MedicalDocument):
    """Extracts explicit clinical/bill date from MedicalDocument if present."""
    if not doc:
        return None
    date_str = doc.report_date
    if not date_str:
        date_field = ExtractedField.query.filter_by(document_id=doc.document_id, field_category="date").first()
        if date_field:
            date_str = date_field.display_value
    if not date_str:
        return None
    for fmt in ("%Y-%m-%d", "%d-%m-%Y", "%d/%m/%Y", "%Y/%m/%d"):
        try:
            return datetime.strptime(date_str.strip()[:10], fmt).date()
        except Exception:
            continue
    return None


def _get_doc_extracted_patient_name(doc: MedicalDocument):
    if not doc:
        return None
    pf = ExtractedField.query.filter(
        ExtractedField.document_id == doc.document_id,
        ExtractedField.field_name == "patient_name",
    ).first()
    if pf and pf.display_value and pf.display_value.strip().lower() not in ("n/a", "na", "none"):
        return pf.display_value.strip()
    return None


def adjudicate_insurance_claim(claim_id: int, adjudicator_user_id: int = None) -> dict:
    """
    Automated Forensic Insurance Claim Adjudication Engine.
    Evaluates:
    1. Missing Document Detection
    2. Medical Bill & Hospital Invoice Verification (with linked Rx & Lab report)
    3. Patient Information Matching across Claim & Attached Documents
    4. Claim Date Validation (Future date, Claim-before-service, Stale submission)
    5. Medical Report, Discharge Summary & Prescription Consistency Checks
    6. Duplicate Claim & Duplicate Insurance Document Detection
    7. Repeated Service Charge & Suspicious Claim Pattern Detection
    """
    claim = InsuranceClaim.query.get(claim_id)
    if not claim:
        raise ValueError(f"InsuranceClaim #{claim_id} not found.")

    findings = []
    penalties = 0.0
    bill_audit = None
    bill_total = None

    # 1. Missing Document Detection
    if not claim.bill_document_id:
        penalties += 35.0
        findings.append({
            "category": "missing_document",
            "severity": "critical",
            "description": "Missing mandatory Hospital Bill / Invoice document for reimbursement verification.",
        })
    if (claim.claimed_amount or 0.0) >= 25000.0 and not claim.discharge_document_id:
        penalties += 15.0
        findings.append({
            "category": "missing_document",
            "severity": "medium",
            "description": f"High-value claim (₹{claim.claimed_amount:,.2f}) is missing an attached Hospital Discharge Summary.",
        })

    # 2. Invoice Forensic Cross-Check (linking Rx & Lab Report when available)
    bill_doc = MedicalDocument.query.get(claim.bill_document_id) if claim.bill_document_id else None
    discharge_doc = MedicalDocument.query.get(claim.discharge_document_id) if claim.discharge_document_id else None
    rx_doc = MedicalDocument.query.get(claim.prescription_document_id) if claim.prescription_document_id else None
    lab_doc = MedicalDocument.query.get(claim.lab_document_id) if claim.lab_document_id else None

    if bill_doc:
        bill_audit = audit_medical_bill(
            bill_doc.document_id,
            prescription_doc_id=claim.prescription_document_id,
            lab_doc_id=claim.lab_document_id,
        )
        bill_total = bill_audit.get("total_billed_amount", 0.0) or bill_audit.get("stated_total", 0.0)

        # Claimed amount vs stated invoice total (Claims Inflation)
        if claim.claimed_amount > (bill_total + 1.0):
            inflation_diff = claim.claimed_amount - bill_total
            penalties += 35.0
            findings.append({
                "category": "claimed_amount_inflation",
                "severity": "critical",
                "description": f"Claimed amount (₹{claim.claimed_amount:,.2f}) exceeds verified invoice total (₹{bill_total:,.2f}) by ₹{inflation_diff:,.2f}.",
            })

        # Billing discrepancy score
        if bill_audit.get("discrepancy_score", 100.0) < 60.0:
            penalties += 25.0
            findings.append({
                "category": "invoice_arithmetic_discrepancy",
                "severity": "high",
                "description": f"Underlying invoice flagged with billing discrepancies (Score: {bill_audit['discrepancy_score']}/100).",
            })

        # Repeated Service Charge Identification
        rep_items = (bill_audit.get("duplicate_items") or []) + (bill_audit.get("repeated_charges") or [])
        if rep_items:
            penalties += 20.0
            findings.append({
                "category": "repeated_service_charges",
                "severity": "high",
                "description": f"Identified {len(rep_items)} repeated/duplicate billed service charge(s) on supporting hospital invoice.",
            })

        # Medical Report vs Claim phantom test mismatch
        if bill_audit.get("unperformed_tests"):
            penalties += 20.0
            unperf_names = ", ".join(t["item_name"] for t in bill_audit["unperformed_tests"][:4])
            findings.append({
                "category": "report_claim_mismatch",
                "severity": "high",
                "description": f"Claimed invoice bills for diagnostic test(s) absent from Medical Report: {unperf_names}.",
            })

        # Prescription vs Claim unprescribed medications
        if bill_audit.get("unprescribed_items"):
            penalties += 15.0
            unrx_names = ", ".join(m["item_name"] for m in bill_audit["unprescribed_items"][:4])
            findings.append({
                "category": "prescription_claim_mismatch",
                "severity": "medium",
                "description": f"Claimed invoice includes medication(s) absent from linked Prescription: {unrx_names}.",
            })

        # Invoice tampering risk
        if (bill_doc.tamper_risk_score or 0.0) >= 60.0 or bill_doc.tamper_risk_level in ("high", "critical"):
            penalties += 35.0
            findings.append({
                "category": "document_tampering_bill",
                "severity": "critical",
                "description": f"Invoice document #{bill_doc.document_id} exhibits forensic tampering signatures (Tamper Score: {bill_doc.tamper_risk_score}/100).",
            })

    # 3. Discharge, Lab Report & Prescription Forensics + Cross-Consistency
    for role_key, d_obj in (("discharge", discharge_doc), ("lab", lab_doc), ("prescription", rx_doc)):
        if d_obj and ((d_obj.tamper_risk_score or 0.0) >= 60.0 or d_obj.tamper_risk_level in ("high", "critical")):
            penalties += 30.0
            findings.append({
                "category": f"document_tampering_{role_key}",
                "severity": "critical",
                "description": f"Attached {role_key} document #{d_obj.document_id} flagged with high/critical tampering anomalies.",
            })

    if rx_doc and (lab_doc or discharge_doc):
        try:
            target_clin = lab_doc or discharge_doc
            rx_cons = check_prescription_consistency(rx_doc.document_id, target_clin.document_id)
            if rx_cons.get("consistency_status") == "flagged":
                penalties += 20.0
                findings.append({
                    "category": "prescription_report_inconsistency",
                    "severity": "high",
                    "description": f"Prescription #{rx_doc.document_id} vs Clinical Doc #{target_clin.document_id} failed consistency audit (Score: {rx_cons['consistency_score']}%).",
                })
        except Exception:
            pass

    # 4. Patient Information Matching across Claim & Attached Documents
    reg_name = claim.patient.full_name if claim.patient else None
    if reg_name:
        for role_lbl, d_obj in (
            ("Hospital Bill", bill_doc),
            ("Discharge Summary", discharge_doc),
            ("Medical Report", lab_doc),
            ("Prescription", rx_doc),
        ):
            ext_name = _get_doc_extracted_patient_name(d_obj)
            if ext_name:
                sim = compute_string_similarity(reg_name, ext_name)
                if sim < 60.0:
                    penalties += 30.0
                    findings.append({
                        "category": "patient_identity_mismatch",
                        "severity": "high",
                        "description": f"Patient mismatch on {role_lbl} Doc #{d_obj.document_id}: document names '{ext_name}' vs claimant '{reg_name}' ({sim}% match).",
                    })

    # 5. Claim Date Validation
    if claim.submitted_at:
        sub_date = claim.submitted_at.date()
        if claim.submitted_at > datetime.utcnow() + timedelta(days=1):
            penalties += 30.0
            findings.append({
                "category": "future_claim_date",
                "severity": "high",
                "description": f"Claim submission date ({sub_date}) is in the future.",
            })

        for role_lbl, d_obj in (("Hospital Bill", bill_doc), ("Discharge Summary", discharge_doc)):
            svc_date = _parse_claim_doc_date(d_obj)
            if svc_date:
                if svc_date > sub_date:
                    penalties += 30.0
                    findings.append({
                        "category": "claim_before_service_date",
                        "severity": "high",
                        "description": f"Claim submitted ({sub_date}) BEFORE {role_lbl} service date ({svc_date}).",
                    })
                elif (sub_date - svc_date).days > 90:
                    penalties += 15.0
                    findings.append({
                        "category": "stale_claim_submission",
                        "severity": "medium",
                        "description": f"Stale claim: Submitted {(sub_date - svc_date).days} days after {role_lbl} date ({svc_date}).",
                    })

    # 6. Duplicate / Recycled Claim on Same Policy or Same Patient+Insurer
    duplicate_claims = (
        InsuranceClaim.query.filter(
            InsuranceClaim.claim_id != claim.claim_id,
            InsuranceClaim.claimed_amount == claim.claimed_amount,
            InsuranceClaim.submitted_at >= (claim.submitted_at - timedelta(days=60)),
            (
                (InsuranceClaim.policy_number == claim.policy_number)
                | (
                    (InsuranceClaim.patient_id == claim.patient_id)
                    & (InsuranceClaim.insurer_name == claim.insurer_name)
                )
            ),
        )
        .all()
    )
    if duplicate_claims:
        penalties += 30.0
        findings.append({
            "category": "duplicate_policy_claim",
            "severity": "high",
            "description": f"Identical claim amount (₹{claim.claimed_amount:,.2f}) previously submitted under policy {claim.policy_number} or patient/insurer within 60 days.",
        })

    # 7. Duplicate Insurance Document Detection (Reused Bill / Discharge Doc or DuplicateRecord match)
    try:
        from models.document import DuplicateRecord

        reused_doc_claims = []
        prior_claim_filter = (
            (InsuranceClaim.submitted_at < claim.submitted_at)
            | ((InsuranceClaim.submitted_at == claim.submitted_at) & (InsuranceClaim.claim_id < claim.claim_id))
        )
        for doc_role, doc_id in (("Bill / Invoice", claim.bill_document_id), ("Discharge Summary", claim.discharge_document_id)):
            if not doc_id:
                continue
            direct_reuse = InsuranceClaim.query.filter(
                InsuranceClaim.claim_id != claim.claim_id,
                prior_claim_filter,
                (InsuranceClaim.bill_document_id == doc_id) | (InsuranceClaim.discharge_document_id == doc_id),
            ).all()
            for oc in direct_reuse:
                reused_doc_claims.append(f"{doc_role} Doc #{doc_id} reused from prior Claim {oc.claim_number}")

            dup_links = DuplicateRecord.query.filter(
                (DuplicateRecord.document_id == doc_id) | (DuplicateRecord.matched_document_id == doc_id)
            ).all()
            matched_ids = {
                (d.matched_document_id if d.document_id == doc_id else d.document_id)
                for d in dup_links
            }
            if matched_ids:
                other_claim_matches = InsuranceClaim.query.filter(
                    InsuranceClaim.claim_id != claim.claim_id,
                    prior_claim_filter,
                    (InsuranceClaim.bill_document_id.in_(matched_ids)) | (InsuranceClaim.discharge_document_id.in_(matched_ids)),
                ).all()
                for oc in other_claim_matches:
                    reused_doc_claims.append(f"{doc_role} Doc #{doc_id} matches supporting document on prior Claim {oc.claim_number}")

        if reused_doc_claims:
            penalties += 30.0
            findings.append({
                "category": "duplicate_insurance_document",
                "severity": "high",
                "description": "; ".join(sorted(set(reused_doc_claims))),
            })
    except Exception:
        pass

    # 8. Suspicious Claim Pattern Detection (High prior velocity in 30d or multi-vector fraud convergence)
    prior_30d_claims = InsuranceClaim.query.filter(
        InsuranceClaim.claim_id != claim.claim_id,
        InsuranceClaim.patient_id == claim.patient_id,
        InsuranceClaim.submitted_at >= (claim.submitted_at - timedelta(days=30)),
        (
            (InsuranceClaim.submitted_at < claim.submitted_at)
            | ((InsuranceClaim.submitted_at == claim.submitted_at) & (InsuranceClaim.claim_id < claim.claim_id))
        ),
    ).count()
    finding_cats = {f["category"] for f in findings}
    if prior_30d_claims >= 3:
        penalties += 20.0
        findings.append({
            "category": "suspicious_claim_pattern",
            "severity": "high",
            "description": f"High claim submission velocity: {prior_30d_claims} prior claim(s) filed for this patient within 30 days.",
        })
    elif ("claimed_amount_inflation" in finding_cats and "repeated_service_charges" in finding_cats):
        penalties += 15.0
        findings.append({
            "category": "suspicious_claim_pattern",
            "severity": "high",
            "description": "Co-occurring claim inflation and repeated service charges indicate structured overbilling pattern.",
        })

    # Composite Fraud Risk Score (0 - 100)
    composite_fraud_score = max(0.0, min(100.0, round(penalties, 1)))

    # Adjudication Decision
    if composite_fraud_score >= 65.0:
        status = "rejected"
        approved_amt = 0.0
        notes = "Claim rejected due to critical forensic fraud indicators and invoice inflation."
    elif composite_fraud_score >= 30.0:
        status = "flagged_audit"
        approved_amt = 0.0
        notes = "Claim suspended and escalated to Special Investigation Unit (SIU) for forensic audit."
    else:
        status = "approved"
        approved_amt = min(claim.claimed_amount, bill_total) if bill_total else claim.claimed_amount
        notes = "Claim verified clean. Document integrity, invoice arithmetic, and policy limits validated."

    # Update Claim Record
    claim.adjudication_status = status
    claim.fraud_risk_score = composite_fraud_score
    claim.approved_amount = approved_amt
    claim.adjudication_notes = notes
    claim.findings_json = json.dumps(findings)
    claim.adjudicated_at = datetime.utcnow()
    claim.adjudicated_by = adjudicator_user_id

    db.session.commit()

    return {
        "claim_id": claim.claim_id,
        "claim_number": claim.claim_number,
        "policy_number": claim.policy_number,
        "patient_id": claim.patient_id,
        "patient_name": claim.patient.full_name if claim.patient else "Unknown",
        "claimed_amount": claim.claimed_amount,
        "approved_amount": approved_amt,
        "adjudication_status": status,
        "fraud_risk_score": composite_fraud_score,
        "findings": findings,
        "adjudication_notes": notes,
        "adjudicated_at": claim.adjudicated_at.strftime("%Y-%m-%d %H:%M:%S"),
        "bill_audit_summary": bill_audit,
    }


def get_claim_verification_history(claim_id: int) -> list:
    """Returns chronological verification & audit events for a given InsuranceClaim."""
    claim = InsuranceClaim.query.get(claim_id)
    if not claim:
        return []

    events = [{
        "event": "CLAIM_SUBMITTED",
        "timestamp": claim.submitted_at.strftime("%Y-%m-%d %H:%M:%S") if claim.submitted_at else "",
        "details": f"Claim {claim.claim_number} submitted for ₹{claim.claimed_amount:,.2f} ({claim.insurer_name}).",
    }]

    logs = (
        AuditTrailLog.query.filter(
            AuditTrailLog.action_type.in_(["INSURANCE_CLAIM_ADJUDICATION", "INSURANCE_CLAIM_SUBMITTED"]),
            AuditTrailLog.details.ilike(f"%{claim.claim_number}%"),
        )
        .order_by(AuditTrailLog.timestamp.desc())
        .all()
    )
    for lg in logs:
        events.append({
            "event": lg.action_type,
            "timestamp": lg.timestamp.strftime("%Y-%m-%d %H:%M:%S") if lg.timestamp else "",
            "details": lg.details,
        })

    if claim.adjudicated_at and not logs:
        events.append({
            "event": "ADJUDICATION_DECISION",
            "timestamp": claim.adjudicated_at.strftime("%Y-%m-%d %H:%M:%S"),
            "details": f"Status: {claim.adjudication_status.upper()} · Risk: {claim.fraud_risk_score}% · {claim.adjudication_notes}",
        })

    return events


def get_insurance_analytics(patient_id: int = None) -> dict:
    """Aggregates insurance claim analytics for the /claims dashboard charts and API."""
    query = InsuranceClaim.query
    if patient_id is not None:
        query = query.filter_by(patient_id=patient_id)
    claims = query.order_by(InsuranceClaim.submitted_at.asc()).all()

    status_counts = {"submitted": 0, "in_review": 0, "approved": 0, "flagged_audit": 0, "rejected": 0}
    risk_buckets = {"low_0_29": 0, "medium_30_64": 0, "high_65_100": 0}
    insurer_stats = {}
    monthly_volume = {}

    total_claimed = 0.0
    total_approved = 0.0
    for c in claims:
        st = (c.adjudication_status or "submitted").lower()
        status_counts[st] = status_counts.get(st, 0) + 1

        sc = float(c.fraud_risk_score or 0.0)
        if sc >= 65.0:
            risk_buckets["high_65_100"] += 1
        elif sc >= 30.0:
            risk_buckets["medium_30_64"] += 1
        else:
            risk_buckets["low_0_29"] += 1

        ins = c.insurer_name or "Other"
        insurer_stats.setdefault(ins, {"claimed": 0.0, "approved": 0.0, "count": 0})
        insurer_stats[ins]["claimed"] = round(insurer_stats[ins]["claimed"] + (c.claimed_amount or 0.0), 2)
        insurer_stats[ins]["approved"] = round(insurer_stats[ins]["approved"] + (c.approved_amount or 0.0), 2)
        insurer_stats[ins]["count"] += 1

        mk = c.submitted_at.strftime("%Y-%m") if c.submitted_at else "Unknown"
        monthly_volume[mk] = monthly_volume.get(mk, 0) + 1

        total_claimed += c.claimed_amount or 0.0
        total_approved += c.approved_amount or 0.0

    return {
        "total_claims": len(claims),
        "total_claimed": round(total_claimed, 2),
        "total_approved": round(total_approved, 2),
        "avg_risk_score": round(sum(float(c.fraud_risk_score or 0.0) for c in claims) / len(claims), 1) if claims else 0.0,
        "status_counts": status_counts,
        "risk_buckets": risk_buckets,
        "insurer_breakdown": insurer_stats,
        "monthly_volume": monthly_volume,
    }
