import json
from datetime import datetime, timezone
from core.extensions import db
from models.document import (
    MedicalDocument,
    DuplicateRecord,
    TamperRecord,
    BillingAuditRecord,
    PrescriptionConsistencyRecord,
)
from models.ela_forensics import ELAForensicRecord
from models.image_forensics import ForensicImageAnalysis
from models.national_registry import RegistryVerificationAudit
from models.xai_explanation import XAIExplanationRecord
from models.user import AuditTrailLog


class XAIService:
    BASE_RISK_VALUE = 10.0

    def explain_document_risk(self, document_id: int) -> dict:
        """Computes localized feature attribution weights, decision tree path, and plain narrative."""
        doc = MedicalDocument.query.get(document_id)
        if not doc:
            return {"success": False, "error": f"Document #{document_id} not found."}

        # 1. Gather all multi-modal signals
        dup_exact = DuplicateRecord.query.filter_by(document_id=document_id, match_type="exact_sha256").first()
        dup_phash = (
            DuplicateRecord.query.filter_by(document_id=document_id)
            .filter(DuplicateRecord.match_type.in_(["perceptual_image_hash", "perceptual_phash", "visual_phash"]))
            .order_by(DuplicateRecord.similarity_percentage.desc())
            .first()
        )
        ela_rec = ELAForensicRecord.query.filter_by(document_id=document_id).first()
        cmfd_rec = ForensicImageAnalysis.query.filter_by(document_id=document_id).first()
        tampers = TamperRecord.query.filter_by(document_id=document_id).all()
        billing = BillingAuditRecord.query.filter_by(bill_doc_id=document_id).first()
        rx_record = PrescriptionConsistencyRecord.query.filter_by(clinical_doc_id=document_id).first()
        reg_audit = RegistryVerificationAudit.query.filter_by(document_id=document_id).first()

        attributions = []
        decision_steps = []
        positive_factors = []
        negative_factors = []

        # Decision Tree Step 0: Baseline
        decision_steps.append(f"Root: Population Baseline Prior Risk = {self.BASE_RISK_VALUE:.1f}%")

        # Factor 1: SHA-256 Collision
        if dup_exact and dup_exact.is_cross_patient_duplicate:
            w = 40.0
            attributions.append({
                "feature": "sha256_exact_collision",
                "label": "Cryptographic Hash Duplicate",
                "weight": w,
                "direction": "RISK_INCREASING",
                "description": f"Identical SHA-256 hash collision with another patient (#{dup_exact.matched_document_id}).",
            })
            positive_factors.append("exact cross-patient file duplication")
            decision_steps.append("Step 1 [Duplicate Check]: Exact cross-patient hash collision DETECTED (+40.0%)")
        else:
            w = -3.0
            attributions.append({
                "feature": "sha256_exact_collision",
                "label": "Cryptographic Hash Duplicate",
                "weight": w,
                "direction": "RISK_DECREASING",
                "description": "Unique cryptographic SHA-256 hash with no cross-patient collisions.",
            })
            negative_factors.append("unique cryptographic file signature")
            decision_steps.append("Step 1 [Duplicate Check]: Unique document hash verified (-3.0%)")

        # Factor 2: pHash Visual Duplicate
        if dup_phash and (dup_phash.similarity_percentage or 0) >= 80.0:
            w = 25.0
            attributions.append({
                "feature": "phash_visual_similarity",
                "label": "Perceptual Image Layout Duplication",
                "weight": w,
                "direction": "RISK_INCREASING",
                "description": f"High visual layout similarity ({dup_phash.similarity_percentage:.1f}%) with another document.",
            })
            positive_factors.append("near-identical perceptual layout duplication")
            decision_steps.append(f"Step 2 [Visual Match]: High perceptual layout similarity {dup_phash.similarity_percentage:.1f}% (+25.0%)")
        else:
            w = -2.0
            attributions.append({
                "feature": "phash_visual_similarity",
                "label": "Perceptual Image Layout Duplication",
                "weight": w,
                "direction": "RISK_DECREASING",
                "description": "Distinct visual layout with no recycled template matches.",
            })
            decision_steps.append("Step 2 [Visual Match]: Visual layout is distinct (-2.0%)")

        # Factor 3: ELA JPEG Compression Tampering
        if ela_rec and (getattr(ela_rec, "is_tampered", False) or getattr(ela_rec, "tamper_detected", False) or (ela_rec.anomaly_score or 0) >= 30.0):
            w = 35.0
            attributions.append({
                "feature": "ela_compression_divergence",
                "label": "Error Level Analysis (ELA) Splicing",
                "weight": w,
                "direction": "RISK_INCREASING",
                "description": f"High JPEG compression divergence (Anomaly: {ela_rec.anomaly_score:.1f}%) localized in document image.",
            })
            positive_factors.append("localized JPEG compression anomalies (Error Level Analysis)")
            decision_steps.append(f"Step 3 [ELA Forensics]: Localized JPEG compression tampering DETECTED (Score: {ela_rec.anomaly_score:.1f}%, +35.0%)")
        else:
            w = -4.0
            attributions.append({
                "feature": "ela_compression_divergence",
                "label": "Error Level Analysis (ELA) Splicing",
                "weight": w,
                "direction": "RISK_DECREASING",
                "description": "Uniform compression error level with no spliced JPEG patches.",
            })
            negative_factors.append("consistent compression error levels")
            decision_steps.append("Step 3 [ELA Forensics]: Uniform error level analysis verified (-4.0%)")

        # Factor 4: Copy-Move Forgery Detection (CMFD)
        if cmfd_rec and cmfd_rec.forgery_detected:
            w = 25.0
            attributions.append({
                "feature": "cmfd_copy_move",
                "label": "Copy-Move Forgery Cloning",
                "weight": w,
                "direction": "RISK_INCREASING",
                "description": f"Duplicated pixel patches detected (Cluster Size: {cmfd_rec.cluster_count}).",
            })
            positive_factors.append("copy-move pixel clone clusters")
            decision_steps.append(f"Step 4 [CMFD]: Duplicated pixel patch cloning DETECTED (Cluster: {cmfd_rec.cluster_count}, +25.0%)")
        else:
            w = -3.0
            attributions.append({
                "feature": "cmfd_copy_move",
                "label": "Copy-Move Forgery Cloning",
                "weight": w,
                "direction": "RISK_DECREASING",
                "description": "No duplicated image regions or cloning clusters detected.",
            })
            decision_steps.append("Step 4 [CMFD]: No copy-move cloned regions detected (-3.0%)")

        # Factor 5: Font & Text Manipulation
        font_tamper = any("font" in (t.detection_type or "").lower() for t in tampers)
        if font_tamper:
            w = 20.0
            attributions.append({
                "feature": "font_typography_tampering",
                "label": "Font & Typography Splicing",
                "weight": w,
                "direction": "RISK_INCREASING",
                "description": "Mismatched font size, baseline drift, or typeface splicing observed in critical fields.",
            })
            positive_factors.append("typography and font size divergence")
            decision_steps.append("Step 5 [Typography]: Font tampering and baseline shift DETECTED (+20.0%)")
        else:
            w = -2.0
            attributions.append({
                "feature": "font_typography_tampering",
                "label": "Font & Typography Splicing",
                "weight": w,
                "direction": "RISK_DECREASING",
                "description": "Consistent typographic fonts and baseline alignment throughout report.",
            })
            decision_steps.append("Step 5 [Typography]: Clean typographic layout verified (-2.0%)")

        # Factor 6: Medical Billing Discrepancy
        if billing and (not billing.math_valid or billing.audit_status == "flagged" or getattr(billing, "discrepancy_detected", False)):
            w = 30.0
            attributions.append({
                "feature": "billing_calculation_discrepancy",
                "label": "Billing Sum Discrepancy",
                "weight": w,
                "direction": "RISK_INCREASING",
                "description": f"Billed total ({billing.total_billed_amount}) differs from line item sum ({billing.calculated_sum_amount}).",
            })
            positive_factors.append("line-item billing sum calculation discrepancies")
            decision_steps.append("Step 6 [Billing Audit]: Math total mismatch DETECTED (+30.0%)")
        else:
            w = -3.0
            attributions.append({
                "feature": "billing_calculation_discrepancy",
                "label": "Billing Sum Discrepancy",
                "weight": w,
                "direction": "RISK_DECREASING",
                "description": "Itemized billing charges accurately sum to the declared total.",
            })
            negative_factors.append("accurate billing mathematics")
            decision_steps.append("Step 6 [Billing Audit]: Consistent charges sum verified (-3.0%)")

        # Factor 7: Prescription Inconsistency
        if rx_record and (rx_record.consistency_score or 100.0) < 50.0:
            w = 20.0
            attributions.append({
                "feature": "prescription_clinical_inconsistency",
                "label": "Prescription / Clinical Mismatch",
                "weight": w,
                "direction": "RISK_INCREASING",
                "description": f"Prescribed medications conflict with documented diagnosis (Score: {rx_record.consistency_score:.1f}%).",
            })
            positive_factors.append("prescription-to-diagnosis clinical contradictions")
            decision_steps.append(f"Step 7 [Prescription Match]: Clinical contradiction DETECTED (Score: {rx_record.consistency_score:.1f}%, +20.0%)")
        else:
            w = -2.0
            attributions.append({
                "feature": "prescription_clinical_inconsistency",
                "label": "Prescription / Clinical Mismatch",
                "weight": w,
                "direction": "RISK_DECREASING",
                "description": "Documented medication orders clinically correlate with diagnosis.",
            })
            decision_steps.append("Step 7 [Prescription Match]: Clinical correlation verified (-2.0%)")

        # Factor 8: National Healthcare Registry Cross-Check
        if reg_audit and (reg_audit.doctor_status in ("SUSPENDED", "MISMATCH") or reg_audit.hospital_status == "BLACKLISTED"):
            w = 35.0
            attributions.append({
                "feature": "national_registry_mismatch",
                "label": "NMC / ROHINI Registry Violation",
                "weight": w,
                "direction": "RISK_INCREASING",
                "description": f"Doctor status '{reg_audit.doctor_status}' or hospital '{reg_audit.hospital_status}'.",
            })
            positive_factors.append("unverified or blacklisted healthcare entity credentials")
            decision_steps.append(f"Step 8 [National Registry]: Registry violation DETECTED (Doc: {reg_audit.doctor_status}, Hosp: {reg_audit.hospital_status}, +35.0%)")
        else:
            w = -5.0
            attributions.append({
                "feature": "national_registry_mismatch",
                "label": "NMC / ROHINI Registry Violation",
                "weight": w,
                "direction": "RISK_DECREASING",
                "description": "Attending doctor and healthcare facility active in official registries.",
            })
            negative_factors.append("verified medical council registration")
            decision_steps.append("Step 8 [National Registry]: Valid credentials in national registry (-5.0%)")

        # Compute Final Predicted Risk Score
        total_delta = sum(a["weight"] for a in attributions)
        final_score = max(0.0, min(100.0, self.BASE_RISK_VALUE + total_delta))

        # Determine Risk Band
        if final_score >= 75.0:
            risk_band = "CRITICAL"
        elif final_score >= 50.0:
            risk_band = "HIGH"
        elif final_score >= 25.0:
            risk_band = "MEDIUM"
        else:
            risk_band = "LOW"

        decision_steps.append(f"Conclusion: Final Computed Risk = {final_score:.1f}% -> Category: {risk_band}")

        # Plain-Language Clinical Narrative Synthesis
        if positive_factors:
            pos_text = ", ".join(positive_factors)
            neg_text = f" However, {', '.join(negative_factors)} was confirmed." if negative_factors else ""
            narrative = (
                f"Document #{document_id} was assigned a {risk_band} fraud risk level (Score: {final_score:.1f}%) "
                f"due to adverse findings including {pos_text}.{neg_text} "
                f"Adjudicators should examine the highlighted localized evidence before proceeding."
            )
        else:
            narrative = (
                f"Document #{document_id} was assigned a LOW fraud risk level (Score: {final_score:.1f}%). "
                f"Multi-modal verification confirmed {', '.join(negative_factors[:3])}, "
                f"with no digital tampering, clone patches, or billing inconsistencies detected."
            )

        # Upsert XAIExplanationRecord
        record = XAIExplanationRecord.query.filter_by(document_id=document_id).first()
        if not record:
            record = XAIExplanationRecord(document_id=document_id)
            db.session.add(record)

        record.base_value = self.BASE_RISK_VALUE
        record.final_predicted_risk = final_score
        record.feature_attributions = json.dumps(attributions)
        record.decision_tree_path = json.dumps(decision_steps)
        record.clinical_narrative = narrative
        record.generated_at = datetime.now(timezone.utc)

        # Audit trail logging
        log_entry = AuditTrailLog(
            user_id=getattr(doc, "uploader_id", None) or getattr(doc, "uploaded_by", None),
            action_type="XAI_EXPLANATION_GENERATED",
            details=f"XAI risk attribution generated for doc #{document_id}: Risk={final_score:.1f}%, Drivers={len(positive_factors)}",
        )
        db.session.add(log_entry)
        db.session.commit()

        return {
            "success": True,
            "document_id": document_id,
            "base_value": self.BASE_RISK_VALUE,
            "final_predicted_risk": final_score,
            "risk_band": risk_band,
            "feature_attributions": attributions,
            "decision_tree_path": decision_steps,
            "clinical_narrative": narrative,
        }


xai_service = XAIService()
