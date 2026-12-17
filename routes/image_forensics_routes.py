"""
Routes for Advanced Document Image Forensics
(Copy-Move Forgery, Noise Residual Variance, Resampling, Heatmap Localization)
"""

from flask import Blueprint, render_template, request, jsonify, flash, redirect, url_for, session, abort
from core.extensions import db
from models.user import User
from models.patient import Patient
from models.document import MedicalDocument
from models.image_forensics import ForensicImageAnalysis
from services.image_forensics_service import perform_advanced_image_forensics
from routes.auth_routes import login_required

forensics_bp = Blueprint("forensics", __name__, url_prefix="/forensics")


def check_document_access(doc: MedicalDocument):
    """Enforces RBAC ownership check on medical documents."""
    current_user = User.query.get(session.get("user_id"))
    if not current_user:
        abort(401)
    if current_user.role == "patient":
        pat = Patient.query.filter_by(user_id=current_user.user_id).first()
        if not pat or doc.patient_id != pat.patient_id:
            abort(403)


@forensics_bp.route("/image/<int:doc_id>", methods=["GET"])
@login_required
def image_forensics_view(doc_id):
    """Advanced Image Forensics Cockpit for a Medical Document."""
    doc = MedicalDocument.query.get(doc_id)
    if not doc:
        flash("Document not found.", "danger")
        return redirect(url_for("document.list_documents"))

    check_document_access(doc)

    # Check if analysis already exists, or perform initial scan
    analysis = ForensicImageAnalysis.query.filter_by(document_id=doc_id).first()
    if not analysis:
        res = perform_advanced_image_forensics(doc_id)
        analysis = ForensicImageAnalysis.query.filter_by(document_id=doc_id).first()

    return render_template(
        "forensics/image_cockpit.html",
        document=doc,
        analysis=analysis,
    )


@forensics_bp.route("/image/scan/<int:doc_id>", methods=["POST"])
@login_required
def scan_image_forensics(doc_id):
    """Triggers an advanced multi-channel image forensic analysis."""
    doc = MedicalDocument.query.get(doc_id)
    if not doc:
        flash("Document not found.", "danger")
        return redirect(url_for("document.list_documents"))

    check_document_access(doc)

    result = perform_advanced_image_forensics(doc_id)
    if result.get("success"):
        score = result.get("composite_tamper_score", 0.0)
        level = result.get("tamper_risk_level", "low")
        flash(
            f"Advanced Image Forensics Scan Complete: Tamper Score {score}/100 [{level.upper()}]. "
            f"Copy-Move: {'DETECTED' if result.get('copy_move_detected') else 'None'} &bull; "
            f"Noise Inconsistency: {result.get('noise_inconsistency_score')}",
            "warning" if level in ["high", "critical"] else "success"
        )
    else:
        flash(f"Error performing forensic image scan: {result.get('error')}", "danger")

    return redirect(url_for("forensics.image_forensics_view", doc_id=doc_id))


# ---------------------------------------------------------
# REST API
# ---------------------------------------------------------

@forensics_bp.route("/api/image/<int:doc_id>", methods=["GET"])
@login_required
def api_image_forensics(doc_id):
    """JSON API returning image forensics metrics."""
    doc = MedicalDocument.query.get(doc_id)
    if not doc:
        return jsonify({"error": "Document not found"}), 404

    check_document_access(doc)

    analysis = ForensicImageAnalysis.query.filter_by(document_id=doc_id).first()
    if not analysis:
        return jsonify({"analyzed": False, "document_id": doc_id})

    return jsonify({
        "analyzed": True,
        "document_id": doc_id,
        "analysis": analysis.to_dict(),
    })
