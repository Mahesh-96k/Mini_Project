from flask import Blueprint, render_template, jsonify, session, abort, flash, redirect, url_for
from models.user import User
from routes.auth_routes import login_required
from services.platform_analytics_service import platform_analytics_service

platform_analytics_bp = Blueprint("platform_analytics", __name__, url_prefix="/platform-analytics")


@platform_analytics_bp.route("/dashboard", methods=["GET"])
@login_required
def dashboard():
    current_user = User.query.get(session.get("user_id"))

    # RBAC: Only admin, auditor, or verifier can access platform intelligence
    if current_user.role not in ("admin", "auditor", "verifier"):
        abort(403)

    summary = platform_analytics_service.get_executive_fraud_summary()
    facilities = platform_analytics_service.get_facility_risk_heatmap()
    sla_stats = platform_analytics_service.get_sla_turnaround_metrics()
    reviewers = platform_analytics_service.get_reviewer_performance_metrics()
    alignment = platform_analytics_service.get_ai_human_alignment_metrics()

    return render_template(
        "platform_analytics/dashboard.html",
        user=current_user,
        summary=summary,
        facilities=facilities,
        sla_stats=sla_stats,
        reviewers=reviewers,
        alignment=alignment,
    )


@platform_analytics_bp.route("/api/summary", methods=["GET"])
@login_required
def api_summary():
    current_user = User.query.get(session.get("user_id"))
    if current_user.role not in ("admin", "auditor", "verifier"):
        return jsonify({"success": False, "error": "Unauthorized"}), 403

    summary = platform_analytics_service.get_executive_fraud_summary()
    return jsonify({"success": True, "summary": summary})


@platform_analytics_bp.route("/api/facility-heatmap", methods=["GET"])
@login_required
def api_facility_heatmap():
    current_user = User.query.get(session.get("user_id"))
    if current_user.role not in ("admin", "auditor", "verifier"):
        return jsonify({"success": False, "error": "Unauthorized"}), 403

    facilities = platform_analytics_service.get_facility_risk_heatmap()
    return jsonify({"success": True, "facilities": facilities})


@platform_analytics_bp.route("/api/sla", methods=["GET"])
@login_required
def api_sla():
    current_user = User.query.get(session.get("user_id"))
    if current_user.role not in ("admin", "auditor", "verifier"):
        return jsonify({"success": False, "error": "Unauthorized"}), 403

    sla_stats = platform_analytics_service.get_sla_turnaround_metrics()
    return jsonify({"success": True, "sla_stats": sla_stats})


@platform_analytics_bp.route("/api/alignment", methods=["GET"])
@login_required
def api_alignment():
    current_user = User.query.get(session.get("user_id"))
    if current_user.role not in ("admin", "auditor", "verifier"):
        return jsonify({"success": False, "error": "Unauthorized"}), 403

    alignment = platform_analytics_service.get_ai_human_alignment_metrics()
    return jsonify({"success": True, "alignment": alignment})
