from flask import Blueprint, render_template, request, session, jsonify, Response, redirect, url_for, flash, abort

from routes.auth_routes import login_required
from services.analytics_service import (
    get_platform_analytics,
    export_analytics_csv,
    export_analytics_pdf,
    export_analytics_excel,
)

analytics_bp = Blueprint("analytics", __name__, url_prefix="/analytics")


def _extract_filter_params():
    """Extracts standardized date-range and document-type filter query parameters."""
    time_range = request.args.get("time_range", "all").strip() or "all"
    start_date = request.args.get("start_date", "").strip() or None
    end_date = request.args.get("end_date", "").strip() or None
    doc_type = request.args.get("doc_type", "all").strip() or "all"
    return time_range, start_date, end_date, doc_type


@analytics_bp.route("", methods=["GET"])
@login_required
def view_analytics_dashboard():
    """
    Executive & Healthcare Forensic Analytics Cockpit:
    Visualizes upload volume, daily/weekly/monthly trends, risk distributions,
    hospital/lab statistics, OCR confidence, processing times, fraud indicators,
    FP/FN analysis, and PDF/Excel/CSV exports with interactive date filtering.
    """
    user_role = session.get("role", "patient")

    if user_role == "patient":
        flash("Platform analytics is reserved for healthcare reviewers and administrators.", "info")
        return redirect(url_for("patient.my_timeline"))

    time_range, start_date, end_date, doc_type = _extract_filter_params()
    data = get_platform_analytics(
        doc_type=doc_type,
        time_range=time_range,
        start_date=start_date,
        end_date=end_date,
    )

    return render_template(
        "analytics/dashboard.html",
        analytics=data,
        active_range=time_range,
        active_start_date=start_date or "",
        active_end_date=end_date or "",
        active_type=doc_type,
    )


@analytics_bp.route("/api/metrics", methods=["GET"])
@login_required
def api_analytics_metrics():
    """Returns analytics data as JSON for interactive Chart.js date-filter updates."""
    if session.get("role", "patient") == "patient":
        return jsonify({"success": False, "error": "Access forbidden"}), 403

    time_range, start_date, end_date, doc_type = _extract_filter_params()
    data = get_platform_analytics(
        doc_type=doc_type,
        time_range=time_range,
        start_date=start_date,
        end_date=end_date,
    )
    return jsonify({"success": True, "data": data})


@analytics_bp.route("/export/csv", methods=["GET"])
@login_required
def export_csv_report():
    """Generates and downloads a CSV export of the executive forensic metrics."""
    if session.get("role", "patient") == "patient":
        abort(403)

    time_range, start_date, end_date, doc_type = _extract_filter_params()
    data = get_platform_analytics(
        doc_type=doc_type,
        time_range=time_range,
        start_date=start_date,
        end_date=end_date,
    )
    csv_content = export_analytics_csv(data)

    filename = f"meditrust_analytics_{time_range}_{doc_type}.csv"
    return Response(
        csv_content,
        mimetype="text/csv",
        headers={"Content-Disposition": f"attachment; filename={filename}"},
    )


@analytics_bp.route("/export/pdf", methods=["GET"])
@login_required
def export_pdf_report():
    """Generates and downloads a printable PDF export of all dashboard statistics."""
    if session.get("role", "patient") == "patient":
        abort(403)

    time_range, start_date, end_date, doc_type = _extract_filter_params()
    data = get_platform_analytics(
        doc_type=doc_type,
        time_range=time_range,
        start_date=start_date,
        end_date=end_date,
    )
    pdf_bytes = export_analytics_pdf(data)

    filename = f"meditrust_analytics_{time_range}_{doc_type}.pdf"
    return Response(
        pdf_bytes,
        mimetype="application/pdf",
        headers={"Content-Disposition": f"attachment; filename={filename}"},
    )


@analytics_bp.route("/export/excel", methods=["GET"])
@login_required
def export_excel_report():
    """Generates and downloads an Excel (.xlsx) workbook of all dashboard statistics."""
    if session.get("role", "patient") == "patient":
        abort(403)

    time_range, start_date, end_date, doc_type = _extract_filter_params()
    data = get_platform_analytics(
        doc_type=doc_type,
        time_range=time_range,
        start_date=start_date,
        end_date=end_date,
    )
    xlsx_bytes = export_analytics_excel(data)

    filename = f"meditrust_analytics_{time_range}_{doc_type}.xlsx"
    return Response(
        xlsx_bytes,
        mimetype="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        headers={"Content-Disposition": f"attachment; filename={filename}"},
    )


@analytics_bp.route("/api/institutions", methods=["GET"])
@login_required
def api_institution_analytics():
    """Returns Module 11 hospital and laboratory administrative analytics with sample-size gating."""
    if session.get("role", "patient") == "patient":
        return jsonify({"success": False, "error": "Access forbidden"}), 403

    from services.analytics_service import get_institution_analytics, DEFAULT_MIN_SAMPLE_SIZE

    time_range, start_date, end_date, doc_type = _extract_filter_params()
    try:
        min_sample_size = int(request.args.get("min_sample_size", DEFAULT_MIN_SAMPLE_SIZE))
    except (TypeError, ValueError):
        min_sample_size = DEFAULT_MIN_SAMPLE_SIZE
    verified_only = str(request.args.get("verified_only", "false")).strip().lower() in ("1", "true", "yes")

    data = get_institution_analytics(
        time_range=time_range,
        start_date=start_date,
        end_date=end_date,
        doc_type=doc_type,
        min_sample_size=min_sample_size,
        verified_only=verified_only,
    )
    return jsonify({"success": True, "data": data}), 200
