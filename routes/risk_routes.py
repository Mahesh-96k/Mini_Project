import json
from datetime import datetime
from flask import Blueprint, render_template, request, redirect, url_for, flash, session, jsonify, abort, send_file

from core.extensions import db
from models.user import User, AuditTrailLog
from models.patient import Patient
from models.document import MedicalDocument, DocumentRiskEvaluation
from routes.auth_routes import login_required
from routes.document_routes import check_document_access
from services.risk_scoring_engine import (
    evaluate_document_risk,
    get_document_risk_history,
    compare_document_risk,
    get_human_verification_summary,
)
from services.pdf_report_generator import generate_forensic_pdf_report

risk_bp = Blueprint("risk", __name__, url_prefix="/risk")


@risk_bp.route("/<int:doc_id>", methods=["GET"])
@login_required
def view_risk_scorecard(doc_id):
    """
    Unified Explainable Risk Scorecard:
    Displays the multi-dimensional fraud analysis breakdown, radar sub-scores,
    forensic evidence indicators, separated clinical data-quality findings,
    and actionable recommendations.
    """
    user_id = session.get("user_id")
    user_role = session.get("role", "patient")

    doc = MedicalDocument.query.get_or_404(doc_id)
    if not check_document_access(doc, user_id, user_role):
        abort(403)

    # Evaluate or re-evaluate document risk
    risk_data = evaluate_document_risk(doc_id)

    compare_with_id = request.args.get("compare_with", type=int)
    if compare_with_id and compare_with_id != doc_id:
        other_doc = MedicalDocument.query.get(compare_with_id)
        if other_doc and check_document_access(other_doc, user_id, user_role):
            risk_data["risk_comparison"] = compare_document_risk(doc_id, other_doc_id=compare_with_id)

    # Log to audit trail
    trail = AuditTrailLog(
        user_id=user_id,
        action_type="UNIFIED_RISK_EVALUATION",
        details=f"Evaluated forensic risk for Document #{doc_id} (Score: {risk_data['unified_risk_score']}%, Level: {risk_data['unified_risk_level'].upper()})",
        timestamp=datetime.utcnow(),
    )
    db.session.add(trail)
    db.session.commit()

    return render_template(
        "risk/scorecard.html",
        risk=risk_data,
        doc=doc,
    )


@risk_bp.route("/recalculate/<int:doc_id>", methods=["POST"])
@login_required
def recalculate_risk_score(doc_id):
    user_id = session.get("user_id")
    user_role = session.get("role", "patient")

    doc = MedicalDocument.query.get_or_404(doc_id)
    if not check_document_access(doc, user_id, user_role):
        abort(403)

    evaluate_document_risk(doc_id)
    flash(f"Risk evaluation recomputed for Document #{doc_id}.", "success")
    return redirect(url_for("risk.view_risk_scorecard", doc_id=doc_id))


@risk_bp.route("/api/<int:doc_id>", methods=["GET"])
@login_required
def api_risk_evaluation(doc_id):
    user_id = session.get("user_id")
    user_role = session.get("role", "patient")

    doc = MedicalDocument.query.get_or_404(doc_id)
    if not check_document_access(doc, user_id, user_role):
        return jsonify({"success": False, "error": "Access forbidden"}), 403

    try:
        risk_data = evaluate_document_risk(doc_id)
        return jsonify({"success": True, "data": risk_data})
    except Exception as e:
        return jsonify({"success": False, "error": str(e)}), 400


@risk_bp.route("/<int:doc_id>/pdf", methods=["GET"])
@risk_bp.route("/<int:doc_id>/report/pdf", methods=["GET"])
@login_required
def download_risk_pdf(doc_id):
    """
    Downloads the official tamper-evident forensic verification audit PDF dossier.
    """
    user_id = session.get("user_id")
    user_role = session.get("role", "patient")

    doc = MedicalDocument.query.get_or_404(doc_id)
    if not check_document_access(doc, user_id, user_role):
        abort(403)

    base_url = request.host_url.rstrip("/")
    pdf_buffer = generate_forensic_pdf_report(doc_id, base_url=base_url)

    # Log to audit trail
    trail = AuditTrailLog(
        user_id=user_id,
        action_type="EXPORT_FORENSIC_PDF",
        details=f"Generated and downloaded forensic PDF report for Document #{doc_id}",
        timestamp=datetime.utcnow(),
    )
    db.session.add(trail)
    db.session.commit()

    filename = f"MediTrust_Forensic_Report_{doc_id}_{doc.verification_status}.pdf"
    return send_file(
        pdf_buffer,
        mimetype="application/pdf",
        as_attachment=True,
        download_name=filename,
    )


@risk_bp.route("/api/<int:doc_id>/history", methods=["GET"])
@login_required
def api_risk_history(doc_id):
    """Returns risk evaluation history snapshots and human verification status/comments."""
    user_id = session.get("user_id")
    user_role = session.get("role", "patient")

    doc = MedicalDocument.query.get_or_404(doc_id)
    if not check_document_access(doc, user_id, user_role):
        return jsonify({"success": False, "error": "Access forbidden"}), 403

    return jsonify({
        "success": True,
        "document_id": doc_id,
        "risk_history": get_document_risk_history(doc_id),
        "human_verification": get_human_verification_summary(doc),
    }), 200


@risk_bp.route("/api/compare", methods=["GET"])
@login_required
def api_risk_compare():
    """Compares unified risk score and dimension subscores across two documents."""
    user_id = session.get("user_id")
    user_role = session.get("role", "patient")

    doc_id = request.args.get("doc_id", type=int)
    other_doc_id = request.args.get("other_doc_id", type=int)
    if not doc_id:
        return jsonify({"success": False, "error": "doc_id query parameter is required"}), 400

    doc = MedicalDocument.query.get_or_404(doc_id)
    if not check_document_access(doc, user_id, user_role):
        return jsonify({"success": False, "error": "Access forbidden"}), 403

    if other_doc_id:
        other_doc = MedicalDocument.query.get_or_404(other_doc_id)
        if not check_document_access(other_doc, user_id, user_role):
            return jsonify({"success": False, "error": "Access forbidden to comparison document"}), 403

    comparison = compare_document_risk(doc_id, other_doc_id=other_doc_id)
    return jsonify({"success": True, "comparison": comparison}), 200

