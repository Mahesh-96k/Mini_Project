import json
from flask import Blueprint, render_template, request, redirect, url_for, flash, jsonify, session, Response
from core.extensions import db
from models.document import MedicalDocument, ExtractedField
from models.patient import Patient
from models.user import User
from routes.auth_routes import login_required, role_required
from services.fhir_service import fhir_service

fhir_bp = Blueprint("fhir_bp", __name__, url_prefix="/fhir")


@fhir_bp.route("/inspect/<int:doc_id>")
@login_required
def inspect_document(doc_id):
    current_user = User.query.get(session.get("user_id"))
    doc = MedicalDocument.query.get_or_404(doc_id)

    # RBAC check: Patient can only view their own documents
    if current_user.role == "patient" and current_user.patient:
        if doc.patient_id != current_user.patient.patient_id:
            flash("Unauthorized access to document FHIR export.", "danger")
            return redirect(url_for("document.list_documents"))

    res = fhir_service.generate_fhir_bundle(doc_id, user_id=current_user.user_id)
    if not res.get("success"):
        flash(f"FHIR bundle compilation failed: {res.get('error')}", "danger")
        return redirect(url_for("document.view_extraction", doc_id=doc_id))

    bundle = res["bundle"]
    formatted_json = json.dumps(bundle, indent=2)

    # Count resource types in bundle
    resource_counts = {}
    for entry in bundle.get("entry", []):
        r_type = entry.get("resource", {}).get("resourceType", "Unknown")
        resource_counts[r_type] = resource_counts.get(r_type, 0) + 1

    validation = fhir_service.validate_fhir_resource(bundle)

    return render_template(
        "fhir/inspect.html",
        user=current_user,
        doc=doc,
        bundle=bundle,
        formatted_json=formatted_json,
        resource_counts=resource_counts,
        validation=validation,
    )


@fhir_bp.route("/r4/Bundle/<int:doc_id>")
@login_required
def get_fhir_bundle(doc_id):
    current_user = User.query.get(session.get("user_id"))
    doc = MedicalDocument.query.get_or_404(doc_id)

    if current_user.role == "patient" and current_user.patient:
        if doc.patient_id != current_user.patient.patient_id:
            return jsonify({"resourceType": "OperationOutcome", "issue": [{"severity": "error", "code": "forbidden"}]}), 403

    res = fhir_service.generate_fhir_bundle(doc_id, user_id=current_user.user_id)
    if not res.get("success"):
        return jsonify({"resourceType": "OperationOutcome", "issue": [{"severity": "error", "diagnostics": res.get("error")}]}), 400

    bundle_json = json.dumps(res["bundle"], indent=2)
    return Response(bundle_json, mimetype="application/fhir+json")


@fhir_bp.route("/r4/Patient/<int:patient_id>")
@login_required
def get_fhir_patient(patient_id):
    current_user = User.query.get(session.get("user_id"))
    patient = Patient.query.get_or_404(patient_id)

    if current_user.role == "patient" and current_user.patient:
        if patient.patient_id != current_user.patient.patient_id:
            return jsonify({"resourceType": "OperationOutcome", "issue": [{"severity": "error", "code": "forbidden"}]}), 403

    patient_res = fhir_service.generate_fhir_patient(patient)
    return Response(json.dumps(patient_res, indent=2), mimetype="application/fhir+json")


@fhir_bp.route("/r4/DiagnosticReport/<int:doc_id>")
@login_required
def get_fhir_diagnostic_report(doc_id):
    current_user = User.query.get(session.get("user_id"))
    doc = MedicalDocument.query.get_or_404(doc_id)

    if current_user.role == "patient" and current_user.patient:
        if doc.patient_id != current_user.patient.patient_id:
            return jsonify({"resourceType": "OperationOutcome", "issue": [{"severity": "error", "code": "forbidden"}]}), 403

    fields = ExtractedField.query.filter_by(document_id=doc_id).all()
    obs_refs = [{"reference": f"Observation/obs-{f.field_id}", "display": f.field_label or f.field_name} for f in fields]
    diag_res = fhir_service.generate_fhir_diagnostic_report(doc, obs_refs)
    return Response(json.dumps(diag_res, indent=2), mimetype="application/fhir+json")


@fhir_bp.route("/r4/validate", methods=["POST"])
@login_required
def api_validate():
    resource = request.get_json(silent=True)
    if not resource:
        return jsonify({"valid": False, "errors": ["Invalid or missing JSON payload"]}), 400

    result = fhir_service.validate_fhir_resource(resource)
    return jsonify(result)
