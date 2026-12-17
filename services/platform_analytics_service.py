from datetime import datetime, timezone, timedelta
from core.extensions import db
from models.document import MedicalDocument, ExtractedField, TamperRecord, DuplicateRecord, VerificationCase
from models.insurance import InsuranceClaim
from models.national_registry import HospitalRegistryEntry, RegistryVerificationAudit
from models.platform_analytics import ReviewerSLALog
from models.user import User


class PlatformAnalyticsService:
    def get_executive_fraud_summary(self) -> dict:
        """Aggregates platform-wide fraud intelligence metrics."""
        docs = MedicalDocument.query.all()
        total_docs = len(docs)

        high_risk_count = 0
        critical_risk_count = 0
        medium_risk_count = 0
        low_risk_count = 0

        for doc in docs:
            score = doc.unified_risk_score if doc.unified_risk_score is not None else (doc.tamper_risk_score or 0.0)
            if score >= 75.0 or doc.unified_risk_level == "critical" or doc.tamper_risk_level == "critical":
                critical_risk_count += 1
            elif score >= 50.0 or doc.unified_risk_level == "high" or doc.tamper_risk_level == "high":
                high_risk_count += 1
            elif score >= 20.0 or doc.unified_risk_level == "medium" or doc.tamper_risk_level == "medium":
                medium_risk_count += 1
            else:
                low_risk_count += 1

        total_flagged = high_risk_count + critical_risk_count
        fraud_rate = round((total_flagged / total_docs * 100.0), 1) if total_docs > 0 else 0.0

        tamper_records_count = TamperRecord.query.count()
        duplicate_records_count = DuplicateRecord.query.count()

        # Claims exposure calculation
        claims = InsuranceClaim.query.all()
        total_claims_amount = sum(c.claimed_amount or 0.0 for c in claims)
        prevented_fraud_amount = sum(
            c.claimed_amount or 0.0
            for c in claims
            if getattr(c, "adjudication_decision", "") in ("REJECTED", "FLAGGED_FOR_INVESTIGATION")
        )

        return {
            "total_documents": total_docs,
            "low_risk_count": low_risk_count,
            "medium_risk_count": medium_risk_count,
            "high_risk_count": high_risk_count,
            "critical_risk_count": critical_risk_count,
            "total_flagged": total_flagged,
            "fraud_rate_pct": fraud_rate,
            "tamper_records_count": tamper_records_count,
            "duplicate_records_count": duplicate_records_count,
            "total_claims_count": len(claims),
            "total_claims_amount": round(total_claims_amount, 2),
            "prevented_fraud_amount": round(prevented_fraud_amount, 2),
        }

    def get_facility_risk_heatmap(self) -> list:
        """Aggregates fraud incidence, mean risk score, and outlier flags by healthcare facility."""
        facility_map = {}

        # 1. From RegistryVerificationAudit
        audits = RegistryVerificationAudit.query.all()
        for a in audits:
            fac = (a.hospital_name_extracted or "Unknown Diagnostic Lab").strip()
            if fac not in facility_map:
                facility_map[fac] = {
                    "facility_name": fac,
                    "document_count": 0,
                    "total_risk": 0.0,
                    "flagged_count": 0,
                    "blacklisted": (a.hospital_status == "BLACKLISTED"),
                    "city": "Unknown",
                    "state": "National",
                }
            facility_map[fac]["document_count"] += 1
            facility_map[fac]["total_risk"] += (a.fraud_risk_score or 0.0)
            if (a.fraud_risk_score or 0.0) >= 40.0:
                facility_map[fac]["flagged_count"] += 1

        # 2. Enrich from HospitalRegistryEntry
        for hosp in HospitalRegistryEntry.query.all():
            for fac_name, data in facility_map.items():
                if hosp.hospital_name.lower() in fac_name.lower():
                    data["city"] = hosp.city or "Unknown"
                    data["state"] = hosp.state or "National"
                    if hosp.status == "Blacklisted":
                        data["blacklisted"] = True

        # Build list with computed mean risk
        results = []
        for fac_name, d in facility_map.items():
            mean_risk = round(d["total_risk"] / d["document_count"], 1) if d["document_count"] > 0 else 0.0
            incidence_pct = round(d["flagged_count"] / d["document_count"] * 100, 1) if d["document_count"] > 0 else 0.0
            results.append({
                "facility_name": d["facility_name"],
                "city": d["city"],
                "state": d["state"],
                "document_count": d["document_count"],
                "flagged_count": d["flagged_count"],
                "fraud_incidence_pct": incidence_pct,
                "mean_risk_score": mean_risk,
                "blacklisted": d["blacklisted"],
                "is_outlier": (incidence_pct >= 30.0 or d["blacklisted"]),
            })

        results.sort(key=lambda x: (x["blacklisted"], x["mean_risk_score"]), reverse=True)
        return results

    def get_sla_turnaround_metrics(self) -> dict:
        """Measures adjudication turnaround time (TAT) and SLA threshold compliance."""
        logs = ReviewerSLALog.query.all()

        tat_list = []
        met_count = 0
        breached_count = 0

        if logs:
            for log in logs:
                tat_list.append(log.turnaround_hours)
                if log.sla_status == "MET":
                    met_count += 1
                elif log.sla_status == "BREACHED":
                    breached_count += 1
        else:
            # Derive from MedicalDocument verified documents as synthetic fallback
            docs = MedicalDocument.query.filter(
                MedicalDocument.verification_status.in_(["verified", "rejected"])
            ).all()
            for doc in docs:
                upload_time = doc.upload_timestamp or datetime.now(timezone.utc)
                verify_time = doc.verified_at or (upload_time + timedelta(hours=2.5))
                # Ensure tz consistency
                if hasattr(upload_time, "tzinfo") and upload_time.tzinfo is None:
                    upload_time = upload_time.replace(tzinfo=timezone.utc)
                if hasattr(verify_time, "tzinfo") and verify_time.tzinfo is None:
                    verify_time = verify_time.replace(tzinfo=timezone.utc)

                diff_hrs = max(0.1, (verify_time - upload_time).total_seconds() / 3600.0)
                tat_list.append(diff_hrs)
                if diff_hrs <= 24.0:
                    met_count += 1
                else:
                    breached_count += 1

        total_audited = len(tat_list)
        avg_tat = round(sum(tat_list) / total_audited, 2) if total_audited > 0 else 0.0

        sorted_tat = sorted(tat_list)
        median_tat = round(sorted_tat[len(sorted_tat) // 2], 2) if total_audited > 0 else 0.0
        compliance_pct = round(met_count / total_audited * 100.0, 1) if total_audited > 0 else 100.0

        return {
            "total_audited": total_audited,
            "sla_met_count": met_count,
            "sla_breached_count": breached_count,
            "sla_compliance_pct": compliance_pct,
            "average_tat_hours": avg_tat,
            "median_tat_hours": median_tat,
            "target_sla_hours": 24.0,
        }

    def get_reviewer_performance_metrics(self) -> list:
        """Calculates workload distribution and decision breakdown per human adjudicator."""
        reviewers = User.query.filter(User.role.in_(["admin", "auditor", "verifier"])).all()
        results = []

        for rev in reviewers:
            docs = MedicalDocument.query.filter_by(verified_by=rev.user_id).all()
            sla_entries = ReviewerSLALog.query.filter_by(reviewer_id=rev.user_id).all()

            verified_count = sum(1 for d in docs if d.verification_status == "verified")
            rejected_count = sum(1 for d in docs if d.verification_status == "rejected")
            total = len(docs)

            avg_tat = 0.0
            if sla_entries:
                avg_tat = round(sum(s.turnaround_hours for s in sla_entries) / len(sla_entries), 2)

            results.append({
                "reviewer_id": rev.user_id,
                "full_name": rev.full_name or rev.username,
                "role": rev.role,
                "total_cases_resolved": total,
                "verified_count": verified_count,
                "rejected_count": rejected_count,
                "rejection_rate_pct": round(rejected_count / total * 100, 1) if total > 0 else 0.0,
                "avg_tat_hours": avg_tat,
            })

        results.sort(key=lambda x: x["total_cases_resolved"], reverse=True)
        return results

    def get_ai_human_alignment_metrics(self) -> dict:
        """Measures alignment between algorithmic risk screening and final human adjudication."""
        docs = MedicalDocument.query.filter(
            MedicalDocument.verification_status.in_(["verified", "rejected"])
        ).all()

        tp = 0  # AI flagged high/critical & Human rejected
        fp = 0  # AI flagged high/critical & Human verified
        tn = 0  # AI flagged low/medium & Human verified
        fn = 0  # AI flagged low/medium & Human rejected

        for doc in docs:
            score = doc.unified_risk_score if doc.unified_risk_score is not None else (doc.tamper_risk_score or 0.0)
            ai_flagged = score >= 50.0 or doc.unified_risk_level in ("high", "critical")
            human_rejected = (doc.verification_status == "rejected")

            if ai_flagged and human_rejected:
                tp += 1
            elif ai_flagged and not human_rejected:
                fp += 1
            elif not ai_flagged and not human_rejected:
                tn += 1
            elif not ai_flagged and human_rejected:
                fn += 1

        total = tp + fp + tn + fn
        agreement_rate = round((tp + tn) / total * 100.0, 1) if total > 0 else 100.0
        precision = round(tp / (tp + fp) * 100.0, 1) if (tp + fp) > 0 else 100.0

        return {
            "total_evaluated": total,
            "true_positive": tp,
            "false_positive": fp,
            "true_negative": tn,
            "false_negative": fn,
            "agreement_rate_pct": agreement_rate,
            "ai_precision_pct": precision,
        }

    def log_sla_resolution(
        self,
        document_id: int,
        reviewer_id: int,
        assigned_at: datetime = None,
        resolved_at: datetime = None,
        action: str = "VERIFIED",
        sla_threshold_hours: float = 24.0,
    ) -> ReviewerSLALog:
        """Records an SLA resolution transaction."""
        now = datetime.now(timezone.utc)
        start = assigned_at or (now - timedelta(hours=2.0))
        end = resolved_at or now

        # Ensure tz-aware
        if hasattr(start, "tzinfo") and start.tzinfo is None:
            start = start.replace(tzinfo=timezone.utc)
        if hasattr(end, "tzinfo") and end.tzinfo is None:
            end = end.replace(tzinfo=timezone.utc)

        tat_hrs = max(0.01, (end - start).total_seconds() / 3600.0)
        sla_status = "MET" if tat_hrs <= sla_threshold_hours else "BREACHED"

        log = ReviewerSLALog(
            document_id=document_id,
            reviewer_id=reviewer_id,
            assigned_at=start,
            resolved_at=end,
            turnaround_hours=tat_hrs,
            sla_threshold_hours=sla_threshold_hours,
            sla_status=sla_status,
            resolution_action=action,
        )
        db.session.add(log)
        db.session.commit()
        return log


platform_analytics_service = PlatformAnalyticsService()
