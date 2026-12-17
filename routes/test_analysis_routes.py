from flask import Blueprint, render_template, jsonify, session, redirect, url_for, flash
from models.document import MedicalDocument
from models.notification import Notification
from routes.auth_routes import login_required
from routes.document_routes import check_document_access
from services.test_analysis_service import analyze_document_blood_tests

test_analysis_bp = Blueprint("test_analysis", __name__, url_prefix="/test-analysis")


@test_analysis_bp.route("/<int:doc_id>", methods=["GET"])
@login_required
def view_blood_test_analysis(doc_id: int):
    doc = MedicalDocument.query.get_or_404(doc_id)
    user_id = session.get("user_id")
    role = session.get("role", "patient")
    if not check_document_access(doc, user_id, role):
        flash("Access Denied: Unauthorized access to laboratory test analysis.")
        return redirect(url_for("document.list_documents")), 403

    analysis = analyze_document_blood_tests(doc_id, notify_critical=True)
    return render_template(
        "test_analysis/report.html",
        document=doc,
        analysis=analysis,
        user=session,
        role=role,
    )


@test_analysis_bp.route("/api/<int:doc_id>", methods=["GET"])
@login_required
def api_blood_test_analysis(doc_id: int):
    doc = MedicalDocument.query.get_or_404(doc_id)
    user_id = session.get("user_id")
    role = session.get("role", "patient")
    if not check_document_access(doc, user_id, role):
        return jsonify({"error": "Unauthorized"}), 403

    analysis = analyze_document_blood_tests(doc_id, notify_critical=True)
    return jsonify({"success": True, "analysis": analysis})


@test_analysis_bp.route("/api/critical-notifications", methods=["GET"])
@login_required
def api_critical_lab_notifications():
    user_id = session.get("user_id")
    notifs = (
        Notification.query.filter_by(user_id=user_id, category="critical_lab_result")
        .order_by(Notification.created_at.desc())
        .limit(50)
        .all()
    )
    return jsonify({
        "success": True,
        "count": len(notifs),
        "notifications": [n.to_dict() for n in notifs],
    })
