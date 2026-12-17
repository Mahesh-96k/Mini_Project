from flask import Blueprint, render_template, request, redirect, url_for, flash, jsonify, session
from core.extensions import db
from models.document import MedicalDocument
from models.ela_forensics import ELAForensicRecord
from models.user import User
from routes.auth_routes import login_required, role_required
from services.ela_service import run_deep_ela_tamper_analysis

ela_bp = Blueprint("ela_bp", __name__, url_prefix="/ela")


@ela_bp.route("/inspect/<int:doc_id>")
@login_required
def inspect_document(doc_id):
    current_user = User.query.get(session.get("user_id"))
    doc = MedicalDocument.query.get_or_404(doc_id)

    # RBAC check: Patient can only view their own documents
    if current_user.role == "patient" and current_user.patient:
        if doc.patient_id != current_user.patient.patient_id:
            flash("Unauthorized access to document ELA forensics.", "danger")
            return redirect(url_for("document.list_documents"))

    rec = ELAForensicRecord.query.filter_by(document_id=doc_id).first()
    if not rec:
        run_deep_ela_tamper_analysis(doc_id)
        rec = ELAForensicRecord.query.filter_by(document_id=doc_id).first()

    return render_template(
        "ela/inspect.html",
        user=current_user,
        doc=doc,
        record=rec,
    )


@ela_bp.route("/scan/<int:doc_id>", methods=["POST"])
@login_required
@role_required("doctor", "admin", "verifier")
def trigger_scan(doc_id):
    doc = MedicalDocument.query.get_or_404(doc_id)
    res = run_deep_ela_tamper_analysis(doc_id)

    if res.get("success"):
        flash(f"ELA scan complete: Anomaly score {res['analysis']['anomaly_score']}/100.", "success")
    else:
        flash(f"ELA scan failed: {res.get('error')}", "danger")

    return redirect(url_for("ela_bp.inspect_document", doc_id=doc_id))


@ela_bp.route("/api/scan/<int:doc_id>")
@login_required
def api_scan(doc_id):
    doc = MedicalDocument.query.get(doc_id)
    if not doc:
        return jsonify({"success": False, "error": "Document not found"}), 404

    res = run_deep_ela_tamper_analysis(doc_id)
    return jsonify(res)
