from flask import Blueprint, render_template, request, redirect, url_for, flash, jsonify, session
from models.document import MedicalDocument
from models.patient import Patient
from models.user import User
from models.xai_explanation import XAIExplanationRecord
from routes.auth_routes import login_required
from services.xai_service import xai_service

xai_bp = Blueprint("xai", __name__, url_prefix="/xai")


@xai_bp.route("/inspect/<int:doc_id>", methods=["GET"])
@login_required
def inspect_document(doc_id):
    current_user = User.query.get(session.get("user_id"))
    doc = MedicalDocument.query.get_or_404(doc_id)

    # RBAC check: Patient can only inspect their own documents
    if current_user.role == "patient":
        pat = Patient.query.filter_by(user_id=current_user.user_id).first()
        if not pat or doc.patient_id != pat.patient_id:
            flash("Unauthorized access to document explainability details.", "danger")
            return redirect(url_for("auth.patient_dashboard"))

    record = XAIExplanationRecord.query.filter_by(document_id=doc_id).first()
    if not record:
        xai_service.explain_document_risk(doc_id)
        record = XAIExplanationRecord.query.filter_by(document_id=doc_id).first()

    return render_template(
        "xai/inspect.html",
        user=current_user,
        doc=doc,
        record=record,
        attributions=record.get_attributions() if record else [],
        decision_path=record.get_decision_path() if record else [],
    )


@xai_bp.route("/generate/<int:doc_id>", methods=["POST"])
@login_required
def generate_explanation(doc_id):
    current_user = User.query.get(session.get("user_id"))
    doc = MedicalDocument.query.get_or_404(doc_id)

    if current_user.role == "patient":
        pat = Patient.query.filter_by(user_id=current_user.user_id).first()
        if not pat or doc.patient_id != pat.patient_id:
            return jsonify({"success": False, "error": "Unauthorized"}), 403

    res = xai_service.explain_document_risk(doc_id)
    if request.is_json:
        return jsonify(res)

    flash("Explainable AI risk attribution updated.", "info")
    return redirect(url_for("xai.inspect_document", doc_id=doc_id))


@xai_bp.route("/api/attribution/<int:doc_id>", methods=["GET"])
@login_required
def api_attribution(doc_id):
    current_user = User.query.get(session.get("user_id"))
    doc = MedicalDocument.query.get_or_404(doc_id)

    if current_user.role == "patient":
        pat = Patient.query.filter_by(user_id=current_user.user_id).first()
        if not pat or doc.patient_id != pat.patient_id:
            return jsonify({"success": False, "error": "Unauthorized"}), 403

    res = xai_service.explain_document_risk(doc_id)
    return jsonify(res)
