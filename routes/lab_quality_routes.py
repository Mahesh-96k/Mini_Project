from datetime import datetime
from flask import Blueprint, render_template, request, redirect, url_for, flash, session, jsonify, abort

from core.extensions import db
from models.user import User, AuditTrailLog
from models.document import MedicalDocument
from models.lab_quality import LabFacility, LabDeltaCheckLog
from routes.auth_routes import login_required
from routes.document_routes import check_document_access
from services.lab_quality_service import (
    perform_delta_checks,
    get_or_create_facility,
    update_lab_quality_metrics,
)

lab_quality_bp = Blueprint("lab_quality", __name__, url_prefix="/labs")


@lab_quality_bp.route("", methods=["GET"])
@login_required
def list_facilities():
    """
    Laboratory Quality & Calibration Hub:
    Displays all diagnostic laboratories, accreditation statuses, reliability scores,
    and recent clinical delta check alerts.
    """
    user_role = session.get("role", "patient")

    facilities = LabFacility.query.order_by(LabFacility.quality_score.desc()).all()
    recent_checks = LabDeltaCheckLog.query.order_by(LabDeltaCheckLog.created_at.desc()).limit(20).all()

    return render_template(
        "lab_quality/dashboard.html",
        facilities=facilities,
        recent_checks=recent_checks,
        user_role=user_role,
    )


@lab_quality_bp.route("/<int:facility_id>", methods=["GET"])
@login_required
def view_facility(facility_id):
    """
    Laboratory Facility Detail Cockpit:
    Shows comprehensive reliability assessment, audit statistics, and delta check violations.
    """
    facility = LabFacility.query.get_or_404(facility_id)
    metrics = update_lab_quality_metrics(facility_id)

    return render_template(
        "lab_quality/detail.html",
        facility=facility,
        metrics=metrics,
    )


@lab_quality_bp.route("/delta-check/<int:doc_id>", methods=["POST"])
@login_required
def run_delta_check(doc_id):
    """
    Manually triggers clinical delta check analysis for a document.
    """
    user_id = session.get("user_id")
    user_role = session.get("role", "patient")

    doc = MedicalDocument.query.get_or_404(doc_id)
    if not check_document_access(doc, user_id, user_role):
        abort(403)

    result = perform_delta_checks(doc_id)

    # Log to audit trail
    trail = AuditTrailLog(
        user_id=user_id,
        action_type="LAB_DELTA_CHECK",
        details=f"Ran clinical delta check for Document #{doc_id} (Violations: {result['violation_count']})",
        timestamp=datetime.utcnow(),
    )
    db.session.add(trail)
    db.session.commit()

    if result["violation_count"] > 0:
        flash(f"Delta check complete: {result['violation_count']} physiological delta violation(s) detected.", "warning")
    else:
        flash("Delta check complete: All matched biomarkers within normal longitudinal variation.", "success")

    return redirect(url_for("risk.view_risk_scorecard", doc_id=doc_id))


@lab_quality_bp.route("/api/delta-check/<int:doc_id>", methods=["GET"])
@login_required
def api_delta_check(doc_id):
    """
    JSON API exposing longitudinal delta check findings.
    """
    user_id = session.get("user_id")
    user_role = session.get("role", "patient")

    doc = MedicalDocument.query.get_or_404(doc_id)
    if not check_document_access(doc, user_id, user_role):
        return jsonify({"success": False, "error": "Access forbidden"}), 403

    try:
        result = perform_delta_checks(doc_id)
        return jsonify({"success": True, "data": result})
    except Exception as e:
        return jsonify({"success": False, "error": str(e)}), 400


@lab_quality_bp.route("/api/facilities", methods=["GET"])
@login_required
def api_facilities_list():
    """
    JSON API returning all monitored laboratory facilities.
    """
    facilities = LabFacility.query.all()
    return jsonify({"success": True, "facilities": [f.to_dict() for f in facilities]})
