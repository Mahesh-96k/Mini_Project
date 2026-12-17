from flask import Blueprint, render_template, request, jsonify, session, redirect, url_for, flash
from core.extensions import db
from models.patient import Patient
from models.document import MedicalDocument
from models.user import User
from models.healthcare_integration import ExternalSystemConnector, HealthcareExchangeRecord
from routes.auth_routes import login_required, role_required
from routes.document_routes import check_document_access
from services.healthcare_integration_service import (
    seed_default_connectors,
    sync_his_encounter,
    sync_lims_order,
    export_patient_ehr_record,
    import_patient_ehr_summary,
    exchange_medical_document,
)

integration_bp = Blueprint("integration_bp", __name__, url_prefix="/integrations")


@integration_bp.route("/dashboard", methods=["GET"])
@login_required
def dashboard():
    """Advanced Healthcare Integration Cockpit (HIS, LIMS, EHR, FHIR, ABHA, Exchange)."""
    user_role = session.get("role", "patient")
    if user_role == "patient":
        flash("System integration controls are restricted to healthcare staff and administrators.", "info")
        return redirect(url_for("consent.portal"))

    seed_default_connectors()
    connectors = ExternalSystemConnector.query.order_by(ExternalSystemConnector.system_type.asc()).all()
    exchanges = HealthcareExchangeRecord.query.order_by(HealthcareExchangeRecord.created_at.desc()).limit(25).all()
    patients = Patient.query.order_by(Patient.full_name.asc()).limit(50).all()
    documents = MedicalDocument.query.order_by(MedicalDocument.upload_timestamp.desc()).limit(50).all()

    return render_template(
        "integrations/dashboard.html",
        connectors=connectors,
        exchanges=exchanges,
        patients=patients,
        documents=documents,
        user=session,
    )


@integration_bp.route("/api/connectors", methods=["GET"])
@login_required
def api_list_connectors():
    seed_default_connectors()
    connectors = ExternalSystemConnector.query.order_by(ExternalSystemConnector.system_type.asc()).all()
    exchanges = HealthcareExchangeRecord.query.order_by(HealthcareExchangeRecord.created_at.desc()).limit(20).all()
    return jsonify({
        "success": True,
        "connectors": [c.to_dict() for c in connectors],
        "recent_exchanges": [e.to_dict() for e in exchanges],
    }), 200


@integration_bp.route("/api/his/sync", methods=["POST"])
@login_required
@role_required("admin", "hospital_staff", "reviewer", "doctor")
def api_his_sync():
    data = request.get_json(silent=True) or request.form
    patient_id = data.get("patient_id")
    try:
        patient_id = int(patient_id)
    except (TypeError, ValueError):
        return jsonify({"success": False, "error": "Valid patient_id is required."}), 400

    res = sync_his_encounter(
        patient_id=patient_id,
        actor_user_id=session.get("user_id"),
        direction=data.get("direction", "INBOUND"),
        payload=data if isinstance(data, dict) else dict(data),
        document_id=int(data["document_id"]) if data.get("document_id") else None,
        connector_id=int(data["connector_id"]) if data.get("connector_id") else None,
    )
    return jsonify(res), 200 if res.get("success") else 400


@integration_bp.route("/api/lims/sync", methods=["POST"])
@login_required
@role_required("admin", "lab_staff", "reviewer", "doctor")
def api_lims_sync():
    data = request.get_json(silent=True) or request.form
    patient_id = data.get("patient_id")
    try:
        patient_id = int(patient_id)
    except (TypeError, ValueError):
        return jsonify({"success": False, "error": "Valid patient_id is required."}), 400

    res = sync_lims_order(
        patient_id=patient_id,
        actor_user_id=session.get("user_id"),
        direction=data.get("direction", "INBOUND"),
        payload=data if isinstance(data, dict) else dict(data),
        document_id=int(data["document_id"]) if data.get("document_id") else None,
        connector_id=int(data["connector_id"]) if data.get("connector_id") else None,
    )
    return jsonify(res), 200 if res.get("success") else 400


@integration_bp.route("/api/ehr/<int:patient_id>", methods=["GET"])
@login_required
def api_ehr_export(patient_id: int):
    user_id = session.get("user_id")
    user_role = session.get("role", "patient")
    consent_token = request.args.get("consent_token", "").strip() or None

    patient = Patient.query.get_or_404(patient_id)
    if user_role == "patient":
        pat = Patient.query.filter_by(user_id=user_id).first()
        if not pat or pat.patient_id != patient.patient_id:
            if not consent_token:
                return jsonify({"success": False, "error": "Unauthorized EHR access"}), 403

    res = export_patient_ehr_record(patient_id, actor_user_id=user_id, consent_token=consent_token)
    return jsonify(res), res.get("status_code", 200 if res.get("success") else 400)


@integration_bp.route("/api/ehr/<int:patient_id>/import", methods=["POST"])
@login_required
@role_required("admin", "hospital_staff", "lab_staff", "reviewer", "doctor")
def api_ehr_import(patient_id: int):
    data = request.get_json(silent=True) or {}
    res = import_patient_ehr_summary(patient_id, actor_user_id=session.get("user_id"), payload=data)
    return jsonify(res), 200 if res.get("success") else 404


@integration_bp.route("/api/exchange", methods=["POST"])
@login_required
def api_medical_document_exchange():
    data = request.get_json(silent=True) or request.form
    doc_id = data.get("document_id")
    target_facility = (data.get("target_facility") or "").strip()
    consent_token = (data.get("consent_token") or "").strip() or None
    protocol = (data.get("protocol") or "HL7_FHIR_R4").strip()

    try:
        doc_id = int(doc_id)
    except (TypeError, ValueError):
        return jsonify({"success": False, "error": "Valid document_id is required."}), 400
    if not target_facility:
        return jsonify({"success": False, "error": "target_facility is required."}), 400

    doc = MedicalDocument.query.get_or_404(doc_id)
    user_id = session.get("user_id")
    user_role = session.get("role", "patient")
    if not consent_token and not check_document_access(doc, user_id, user_role):
        return jsonify({"success": False, "error": "Unauthorized document exchange"}), 403

    res = exchange_medical_document(
        document_id=doc_id,
        target_facility=target_facility,
        actor_user_id=user_id,
        consent_token=consent_token,
        protocol=protocol,
    )
    return jsonify(res), res.get("status_code", 200 if res.get("success") else 400)
