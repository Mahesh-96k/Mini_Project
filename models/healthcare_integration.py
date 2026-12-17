from datetime import datetime
from core.extensions import db


class ExternalSystemConnector(db.Model):
    """Registered external healthcare endpoints: HIS, LIMS, and EHR systems."""

    __tablename__ = "external_system_connectors"

    connector_id = db.Column(db.Integer, primary_key=True, autoincrement=True)
    connector_name = db.Column(db.String(120), nullable=False)
    system_type = db.Column(db.String(20), nullable=False, index=True)  # 'HIS', 'LIMS', 'EHR'
    facility_name = db.Column(db.String(150), nullable=False)
    registry_identifier = db.Column(db.String(80), nullable=True)  # ROHINI ID / NABL Lab ID
    endpoint_url = db.Column(db.String(255), nullable=False)
    protocol = db.Column(db.String(40), nullable=False, default="HL7_FHIR_R4")
    is_trusted = db.Column(db.Boolean, default=True, nullable=False)
    is_active = db.Column(db.Boolean, default=True, nullable=False)
    created_at = db.Column(db.DateTime, default=datetime.utcnow, nullable=False)

    def to_dict(self):
        return {
            "connector_id": self.connector_id,
            "connector_name": self.connector_name,
            "system_type": self.system_type,
            "facility_name": self.facility_name,
            "registry_identifier": self.registry_identifier,
            "endpoint_url": self.endpoint_url,
            "protocol": self.protocol,
            "is_trusted": self.is_trusted,
            "is_active": self.is_active,
            "created_at": self.created_at.isoformat() if self.created_at else None,
        }


class HealthcareExchangeRecord(db.Model):
    """Audit ledger of HIS/LIMS/EHR integrations and consent-gated medical document exchanges."""

    __tablename__ = "healthcare_exchange_records"

    exchange_id = db.Column(db.Integer, primary_key=True, autoincrement=True)
    patient_id = db.Column(db.Integer, db.ForeignKey("patients.patient_id", ondelete="SET NULL"), nullable=True, index=True)
    document_id = db.Column(db.Integer, db.ForeignKey("medical_documents.document_id", ondelete="SET NULL"), nullable=True, index=True)
    connector_id = db.Column(db.Integer, db.ForeignKey("external_system_connectors.connector_id", ondelete="SET NULL"), nullable=True)
    system_type = db.Column(db.String(20), nullable=False)  # 'HIS', 'LIMS', 'EHR', 'DOC_EXCHANGE'
    direction = db.Column(db.String(20), nullable=False, default="OUTBOUND")  # 'INBOUND', 'OUTBOUND'
    protocol = db.Column(db.String(40), nullable=False, default="HL7_FHIR_R4")
    consent_token = db.Column(db.String(128), nullable=True)
    payload_sha256 = db.Column(db.String(64), nullable=True)
    status = db.Column(db.String(30), nullable=False, default="COMPLETED")  # 'COMPLETED', 'DENIED', 'FAILED'
    summary_json = db.Column(db.JSON, nullable=True)
    initiated_by = db.Column(db.Integer, db.ForeignKey("users.user_id", ondelete="SET NULL"), nullable=True)
    created_at = db.Column(db.DateTime, default=datetime.utcnow, nullable=False)

    connector = db.relationship("ExternalSystemConnector", backref="exchange_records")

    def to_dict(self):
        return {
            "exchange_id": self.exchange_id,
            "patient_id": self.patient_id,
            "document_id": self.document_id,
            "connector_id": self.connector_id,
            "connector_name": self.connector.connector_name if self.connector else None,
            "system_type": self.system_type,
            "direction": self.direction,
            "protocol": self.protocol,
            "payload_sha256": self.payload_sha256,
            "status": self.status,
            "summary_json": self.summary_json or {},
            "initiated_by": self.initiated_by,
            "created_at": self.created_at.isoformat() if self.created_at else None,
        }
