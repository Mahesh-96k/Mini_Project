"""
Routes for Longitudinal Biomarker Trend Analysis & Trajectory Alerting
"""

from flask import Blueprint, render_template, request, jsonify, flash, redirect, url_for, session, abort
from core.extensions import db
from models.user import User
from models.patient import Patient
from models.biomarker_trends import BiomarkerTrajectoryAlert
from services.trend_analysis_service import (
    get_patient_biomarker_history,
    analyze_patient_trends,
    format_chartjs_series,
    BIOMARKER_PHYSIOLOGY_RULES,
)
from routes.auth_routes import login_required, role_required

trend_bp = Blueprint("trend", __name__, url_prefix="/trends")


def check_patient_access(patient_id: int):
    """Enforces RBAC ownership check on patient records."""
    current_user = User.query.get(session.get("user_id"))
    if not current_user:
        abort(401)
    if current_user.role == "patient":
        pat = Patient.query.filter_by(user_id=current_user.user_id).first()
        if not pat or pat.patient_id != patient_id:
            abort(403)


@trend_bp.route("/patient/<int:patient_id>", methods=["GET"])
@login_required
def patient_trends(patient_id):
    """Longitudinal Biomarker Cockpit for a Patient."""
    check_patient_access(patient_id)

    patient = Patient.query.get(patient_id)
    if not patient:
        flash("Patient not found.", "danger")
        return redirect(url_for("patient.patient_list"))

    # Ensure trends are analyzed
    history = get_patient_biomarker_history(patient_id)
    available_analytes = list(history.keys())

    selected_analyte = request.args.get("analyte")
    if not selected_analyte and available_analytes:
        selected_analyte = available_analytes[0]

    # Fetch alerts
    alerts = BiomarkerTrajectoryAlert.query.filter_by(patient_id=patient_id, is_dismissed=False).order_by(BiomarkerTrajectoryAlert.detected_at.desc()).all()

    # Prepare chart dataset for initial render
    chart_data = None
    if selected_analyte:
        chart_data = format_chartjs_series(patient_id, selected_analyte)

    return render_template(
        "trends/cockpit.html",
        patient=patient,
        available_analytes=available_analytes,
        selected_analyte=selected_analyte,
        chart_data=chart_data,
        alerts=alerts,
    )


@trend_bp.route("/analyze/<int:patient_id>", methods=["POST"])
@login_required
def trigger_analysis(patient_id):
    """Triggers trajectory scan and alerts generation."""
    check_patient_access(patient_id)

    res = analyze_patient_trends(patient_id)
    count = res.get("total_alerts", 0)
    if count > 0:
        flash(f"Trend Analysis Completed: {count} clinical trajectory alert(s) detected.", "warning")
    else:
        flash("Trend Analysis Completed: All longitudinal biomarker trajectories within normal biological variation.", "success")

    return redirect(url_for("trend.patient_trends", patient_id=patient_id))


@trend_bp.route("/dismiss/<int:alert_id>", methods=["POST"])
@login_required
def dismiss_alert(alert_id):
    """Dismisses an active trajectory alert."""
    alert = BiomarkerTrajectoryAlert.query.get(alert_id)
    if not alert:
        flash("Alert not found.", "danger")
        return redirect(url_for("patient.patient_list"))

    check_patient_access(alert.patient_id)

    alert.is_dismissed = True
    db.session.commit()
    flash(f"Trajectory alert for {alert.analyte_name} dismissed.", "info")

    return redirect(url_for("trend.patient_trends", patient_id=alert.patient_id))


# ---------------------------------------------------------
# REST APIs for Charts & Clinical Integration
# ---------------------------------------------------------

@trend_bp.route("/api/series/<int:patient_id>", methods=["GET"])
@login_required
def api_chart_series(patient_id):
    """Returns Chart.js compatible time-series dataset."""
    check_patient_access(patient_id)

    analyte = request.args.get("analyte", "").strip()
    if not analyte:
        return jsonify({"error": "Query parameter 'analyte' is required"}), 400

    data = format_chartjs_series(patient_id, analyte)
    return jsonify(data)


@trend_bp.route("/api/alerts/<int:patient_id>", methods=["GET"])
@login_required
def api_patient_alerts(patient_id):
    """Returns all active trajectory alerts for patient."""
    check_patient_access(patient_id)

    alerts = BiomarkerTrajectoryAlert.query.filter_by(patient_id=patient_id, is_dismissed=False).all()
    return jsonify({
        "patient_id": patient_id,
        "count": len(alerts),
        "alerts": [a.to_dict() for a in alerts],
    })
