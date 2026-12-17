from datetime import datetime, timezone, timedelta
from core.extensions import db
from models.patient import Patient
from models.document import MedicalDocument
from models.consent import PatientConsentDirective, ConsentAccessLog
from models.user import AuditTrailLog


class ConsentService:
    def create_consent_directive(
        self,
        patient_id: int,
        requester_entity: str,
        purpose: str,
        document_ids: str = "ALL",
        duration_days: int = 7,
    ) -> PatientConsentDirective:
        """Creates a secure patient consent directive and generates a tokenized access key."""
        patient = Patient.query.get(patient_id)
        if not patient:
            raise ValueError(f"Patient ID {patient_id} not found.")

        now = datetime.now(timezone.utc)
        valid_until = now + timedelta(days=duration_days)
        token = PatientConsentDirective.generate_token()

        directive = PatientConsentDirective(
            patient_id=patient_id,
            requester_entity=requester_entity.strip(),
            purpose=purpose.strip(),
            document_ids=document_ids.strip(),
            access_token=token,
            status="ACTIVE",
            valid_from=now,
            valid_until=valid_until,
        )
        db.session.add(directive)

        # Audit trail logging
        log_entry = AuditTrailLog(
            user_id=patient.user_id,
            action_type="CONSENT_DIRECTIVE_CREATED",
            details=f"Consent granted to '{requester_entity}' for purpose '{purpose}' valid for {duration_days} days.",
        )
        db.session.add(log_entry)
        db.session.commit()
        return directive

    def revoke_consent(self, consent_id: int, patient_id: int = None) -> bool:
        """Revokes an active consent directive with immediate effect."""
        directive = PatientConsentDirective.query.get(consent_id)
        if not directive:
            return False

        if patient_id and directive.patient_id != patient_id:
            return False

        directive.status = "REVOKED"

        log_entry = AuditTrailLog(
            user_id=getattr(directive.patient, "user_id", None),
            action_type="CONSENT_DIRECTIVE_REVOKED",
            details=f"Consent directive #{consent_id} for '{directive.requester_entity}' was REVOKED.",
        )
        db.session.add(log_entry)
        db.session.commit()
        return True

    def validate_token_access(
        self,
        access_token: str,
        document_id: int,
        action: str = "VIEW",
        ip: str = "127.0.0.1",
        user_agent: str = "",
    ) -> dict:
        """Validates tokenized access, checks document scope and expiry, and logs the access audit."""
        directive = PatientConsentDirective.query.filter_by(access_token=access_token).first()
        if not directive:
            return {"allowed": False, "reason": "Invalid or unrecognized access token."}

        if not directive.is_valid():
            # Log denied access
            denied_log = ConsentAccessLog(
                consent_id=directive.consent_id,
                document_id=document_id,
                accessor_ip=ip,
                accessor_agent=user_agent[:250],
                action="DENIED",
            )
            db.session.add(denied_log)
            db.session.commit()
            return {"allowed": False, "reason": f"Consent directive is {directive.status.lower()}."}

        if not directive.permits_document(document_id):
            denied_log = ConsentAccessLog(
                consent_id=directive.consent_id,
                document_id=document_id,
                accessor_ip=ip,
                accessor_agent=user_agent[:250],
                action="DENIED",
            )
            db.session.add(denied_log)
            db.session.commit()
            return {"allowed": False, "reason": f"Consent does not permit access to document #{document_id}."}

        # Access granted -> record audit log
        access_log = ConsentAccessLog(
            consent_id=directive.consent_id,
            document_id=document_id,
            accessor_ip=ip,
            accessor_agent=user_agent[:250],
            action=action,
        )
        db.session.add(access_log)
        db.session.commit()

        return {
            "allowed": True,
            "directive": directive,
            "patient_id": directive.patient_id,
            "requester_entity": directive.requester_entity,
            "purpose": directive.purpose,
        }

    def get_patient_consents(self, patient_id: int) -> list:
        """Returns all consent directives associated with a patient."""
        return (
            PatientConsentDirective.query.filter_by(patient_id=patient_id)
            .order_by(PatientConsentDirective.created_at.desc())
            .all()
        )

    def get_consent_by_token(self, access_token: str) -> PatientConsentDirective:
        """Looks up a directive by its access token."""
        return PatientConsentDirective.query.filter_by(access_token=access_token).first()


consent_service = ConsentService()
