from flask import Blueprint, render_template, request, redirect, url_for, flash, jsonify, session, abort, send_file
import os
from core.extensions import db
from models.document import MedicalDocument, ExtractedField
from models.patient import Patient
from models.user import User
from models.consent import PatientConsentDirective, ConsentAccessLog
from routes.auth_routes import login_required
from services.consent_service import consent_service
from services.fhir_service import fhir_service

consent_bp = Blueprint("consent", __name__, url_prefix="/consent")


@consent_bp.route("/portal", methods=["GET"])
@login_required
def portal():
    current_user = User.query.get(session.get("user_id"))

    if current_user.role == "patient":
        pat = Patient.query.filter_by(user_id=current_user.user_id).first()
        if not pat:
            flash("Patient record not found for your account.", "warning")
            return redirect(url_for("auth.login"))
        patient_id = pat.patient_id
        patient = pat
    else:
        # Admin / auditor can view requested patient_id or first patient
        patient_id = request.args.get("patient_id", type=int)
        if patient_id:
            patient = Patient.query.get_or_404(patient_id)
        else:
            patient = Patient.query.first()
            patient_id = patient.patient_id if patient else None

    consents = consent_service.get_patient_consents(patient_id) if patient_id else []
    documents = MedicalDocument.query.filter_by(patient_id=patient_id).all() if patient_id else []

    return render_template(
        "consent/portal.html",
        user=current_user,
        patient=patient,
        consents=consents,
        documents=documents,
    )


@consent_bp.route("/create", methods=["POST"])
@login_required
def create_directive():
    current_user = User.query.get(session.get("user_id"))
    data = request.get_json(silent=True) or request.form

    patient_id = data.get("patient_id")
    try:
        patient_id = int(patient_id) if patient_id else None
    except (ValueError, TypeError):
        patient_id = None

    if current_user.role == "patient":
        pat = Patient.query.filter_by(user_id=current_user.user_id).first()
        if not pat or patient_id != pat.patient_id:
            return jsonify({"success": False, "error": "Unauthorized"}), 403

    requester_entity = data.get("requester_entity", "").strip()
    purpose = data.get("purpose", "INSURANCE_CLAIM").strip()
    doc_ids = data.get("document_ids", "ALL").strip()
    duration_days = int(data.get("duration_days", 7))

    if not requester_entity:
        flash("Requester entity name is required.", "danger")
        return redirect(url_for("consent.portal"))

    directive = consent_service.create_consent_directive(
        patient_id=patient_id,
        requester_entity=requester_entity,
        purpose=purpose,
        document_ids=doc_ids,
        duration_days=duration_days,
    )

    if request.is_json:
        return jsonify({"success": True, "directive": directive.to_dict()})

    flash(f"Consent directive successfully granted to {requester_entity}.", "success")
    return redirect(url_for("consent.portal"))


@consent_bp.route("/revoke/<int:consent_id>", methods=["POST"])
@login_required
def revoke_directive(consent_id):
    current_user = User.query.get(session.get("user_id"))
    pat = Patient.query.filter_by(user_id=current_user.user_id).first() if current_user.role == "patient" else None
    patient_id = pat.patient_id if pat else None

    success = consent_service.revoke_consent(consent_id=consent_id, patient_id=patient_id)
    if not success:
        return jsonify({"success": False, "error": "Unable to revoke directive or unauthorized."}), 403

    if request.is_json:
        return jsonify({"success": True, "message": "Consent revoked."})

    flash("Consent directive revoked immediately.", "info")
    return redirect(url_for("consent.portal"))


@consent_bp.route("/gateway/view/<token>/<int:doc_id>", methods=["GET"])
def gateway_view(token, doc_id):
    """External token-authenticated secure gateway viewer."""
    validation = consent_service.validate_token_access(
        access_token=token,
        document_id=doc_id,
        action="VIEW",
        ip=request.remote_addr or "127.0.0.1",
        user_agent=request.user_agent.string if request.user_agent else "",
    )

    if not validation["allowed"]:
        return (
            render_template(
                "consent/gateway_view.html",
                error=validation["reason"],
                allowed=False,
            ),
            403,
        )

    doc = MedicalDocument.query.get_or_404(doc_id)
    fields = ExtractedField.query.filter_by(document_id=doc_id).all()
    directive = validation["directive"]

    return render_template(
        "consent/gateway_view.html",
        allowed=True,
        doc=doc,
        fields=fields,
        directive=directive,
    )


@consent_bp.route("/gateway/fhir/<token>/<int:doc_id>", methods=["GET"])
def gateway_fhir(token, doc_id):
    """External token-authenticated FHIR JSON export."""
    validation = consent_service.validate_token_access(
        access_token=token,
        document_id=doc_id,
        action="FHIR_EXPORT",
        ip=request.remote_addr or "127.0.0.1",
        user_agent=request.user_agent.string if request.user_agent else "",
    )

    if not validation["allowed"]:
        return jsonify({"resourceType": "OperationOutcome", "issue": [{"severity": "error", "diagnostics": validation["reason"]}]}), 403

    res = fhir_service.generate_fhir_bundle(doc_id)
    bundle = res.get("bundle", res)
    return jsonify(bundle), 200, {"Content-Type": "application/fhir+json"}


@consent_bp.route("/gateway/download/<token>/<int:doc_id>", methods=["GET"])
def gateway_download(token, doc_id):
    """External token-authenticated secure medical document download."""
    validation = consent_service.validate_token_access(
        access_token=token,
        document_id=doc_id,
        action="DOWNLOAD",
        ip=request.remote_addr or "127.0.0.1",
        user_agent=request.user_agent.string if request.user_agent else "",
    )

    if not validation["allowed"]:
        return jsonify({"error": validation["reason"]}), 403

    doc = MedicalDocument.query.get_or_404(doc_id)
    if not doc.file_path or not os.path.exists(doc.file_path):
        return jsonify({"error": "Document file not available on storage server"}), 404

    return send_file(
        doc.file_path,
        as_attachment=True,
        download_name=doc.original_filename,
        mimetype=doc.mime_type,
    )
