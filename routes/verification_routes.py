import io
import os
from datetime import datetime
from flask import Blueprint, render_template, request, redirect, url_for, flash, session, jsonify, abort, current_app, Response, send_file

from core.extensions import db
from models.user import User, AuditTrailLog
from models.document import MedicalDocument, ExtractedField, DuplicateRecord, TamperRecord, VerificationCase
from models.notification import Notification
from routes.auth_routes import login_required, reviewer_required, admin_required
from routes.document_routes import check_document_access
from services.verification_service import (
    submit_verification_decision,
    get_case_queue,
    get_verification_history,
    get_audit_logs,
    get_user_notifications,
    mark_notification_read,
    mark_all_notifications_read,
    get_unread_notification_count,
    run_comprehensive_report_verification,
    export_verification_history_csv,
    export_verification_history_excel,
    export_verification_history_pdf,
)

verify_bp = Blueprint("verification", __name__)


# ---------------------------------------------------------------------
# Case Management & Human Review Workflow
# ---------------------------------------------------------------------

@verify_bp.route("/cases", methods=["GET"])
@verify_bp.route("/cases/queue", methods=["GET"])
@verify_bp.route("/verification/cases", methods=["GET"])
@login_required
@reviewer_required
def case_queue():
    """
    Displays the case management queue for human verification.
    Supports filtering by status (all, pending, verified, rejected),
    risk level (all, low, medium, high, critical), keyword search, and pagination.
    """
    status_filter = request.args.get("status", "pending").strip().lower()
    risk_filter = request.args.get("risk", "all").strip().lower()
    search = request.args.get("q", "").strip()
    page = request.args.get("page", 1, type=int)

    pagination = get_case_queue(
        status=status_filter,
        risk_level=risk_filter,
        search=search,
        page=page,
        per_page=15,
    )

    # Queue summary metrics
    total_count = MedicalDocument.query.count()
    pending_count = MedicalDocument.query.filter_by(verification_status="pending").count()
    verified_count = MedicalDocument.query.filter_by(verification_status="verified").count()
    rejected_count = MedicalDocument.query.filter_by(verification_status="rejected").count()
    high_risk_pending = MedicalDocument.query.filter(
        MedicalDocument.verification_status == "pending",
        MedicalDocument.tamper_risk_level.in_(["high", "critical"])
    ).count()

    metrics = {
        "total": total_count,
        "pending": pending_count,
        "verified": verified_count,
        "rejected": rejected_count,
        "high_risk_pending": high_risk_pending,
    }

    return render_template(
        "verification/cases.html",
        pagination=pagination,
        cases=pagination.items,
        status_filter=status_filter,
        risk_filter=risk_filter,
        search_query=search,
        metrics=metrics,
        user=session,
    )


@verify_bp.route("/cases/<int:doc_id>", methods=["GET"])
@login_required
@reviewer_required
def case_detail(doc_id: int):
    """
    Comprehensive Case Review Cockpit:
    Displays document metadata, OCR extracted fields, tamper findings,
    duplicate detection results, audit history, and decision actions.
    """
    doc = MedicalDocument.query.get(doc_id)
    if not doc:
        flash(f"Document #{doc_id} not found.")
        return redirect(url_for("verification.case_queue"))

    fields = doc.extracted_fields.order_by(ExtractedField.field_category).all()
    tamper_records = doc.tamper_records.order_by(TamperRecord.severity.desc()).all()
    duplicate_records = DuplicateRecord.query.filter_by(document_id=doc_id).order_by(DuplicateRecord.similarity_percentage.desc()).all()
    past_reviews = doc.cases.order_by(VerificationCase.created_at.desc()).all()
    verification_report = run_comprehensive_report_verification(doc_id)

    return render_template(
        "verification/review.html",
        doc=doc,
        fields=fields,
        tamper_records=tamper_records,
        duplicate_records=duplicate_records,
        past_reviews=past_reviews,
        verification_report=verification_report,
        qr_url=url_for("qr.document_certificate", doc_id=doc_id) if "qr" in current_app.blueprints else None,
        registry_url=url_for("registry.inspect_document", doc_id=doc_id) if "registry" in current_app.blueprints else None,
        user=session,
    )


@verify_bp.route("/verification/report/<int:doc_id>", methods=["GET"])
@login_required
def verification_report_view(doc_id: int):
    """Displays the 15-point automated Medical Report Verification report for an authorized user."""
    doc = MedicalDocument.query.get_or_404(doc_id)
    if not check_document_access(doc, session["user_id"], session.get("role", "patient")):
        abort(403)

    verification_report = run_comprehensive_report_verification(doc_id)
    return render_template(
        "verification/report_checks.html",
        doc=doc,
        verification_report=verification_report,
        qr_url=url_for("qr.document_certificate", doc_id=doc_id) if "qr" in current_app.blueprints else None,
        registry_url=url_for("registry.inspect_document", doc_id=doc_id) if "registry" in current_app.blueprints else None,
        user=session,
    )


@verify_bp.route("/verification/api/report/<int:doc_id>", methods=["GET"])
@login_required
def api_verification_report(doc_id: int):
    """Returns the 15-point automated Medical Report Verification report as JSON."""
    doc = MedicalDocument.query.get_or_404(doc_id)
    if not check_document_access(doc, session["user_id"], session.get("role", "patient")):
        return jsonify({"success": False, "error": "Access denied"}), 403

    verification_report = run_comprehensive_report_verification(doc_id)
    return jsonify({"success": True, "report": verification_report})


@verify_bp.route("/cases/<int:doc_id>/decide", methods=["POST"])
@login_required
@reviewer_required
def submit_decision(doc_id: int):
    """
    Processes a verification decision ('verified' or 'rejected') with notes and optional rejection reason.
    """
    reviewer_id = session.get("user_id")
    decision = request.form.get("decision", "").strip().lower()
    notes = request.form.get("reviewer_notes", "").strip()
    rejection_reason = request.form.get("rejection_reason", "").strip()

    client_ip = request.remote_addr

    try:
        result = submit_verification_decision(
            document_id=doc_id,
            reviewer_id=reviewer_id,
            decision=decision,
            notes=notes,
            rejection_reason=rejection_reason,
            client_ip=client_ip,
        )
        flash(f"Decision '{decision.upper()}' recorded successfully for Document #{doc_id}.")
        return redirect(url_for("verification.case_detail", doc_id=doc_id))
    except ValueError as ve:
        flash(f"Verification Error: {str(ve)}")
        return redirect(url_for("verification.case_detail", doc_id=doc_id))
    except Exception as e:
        db.session.rollback()
        flash(f"System error processing decision: {str(e)}")
        return redirect(url_for("verification.case_detail", doc_id=doc_id))


@verify_bp.route("/cases/history", methods=["GET"])
@verify_bp.route("/verification/history", methods=["GET"])
@login_required
@reviewer_required
def verification_history():
    """
    Verification history archive: displays all past human reviews and decisions.
    """
    page = request.args.get("page", 1, type=int)
    pagination = get_verification_history(page=page, per_page=20)

    return render_template(
        "verification/history.html",
        pagination=pagination,
        cases=pagination.items,
        user=session,
    )


@verify_bp.route("/cases/history/export/csv", methods=["GET"])
@verify_bp.route("/verification/history/export/csv", methods=["GET"])
@login_required
@reviewer_required
def export_history_csv():
    decision_filter = request.args.get("decision")
    doc_id = request.args.get("doc_id", type=int)
    csv_data = export_verification_history_csv(decision_filter=decision_filter, document_id=doc_id)
    return Response(
        csv_data,
        mimetype="text/csv",
        headers={"Content-Disposition": "attachment; filename=meditrust_verification_history.csv"},
    )


@verify_bp.route("/cases/history/export/excel", methods=["GET"])
@verify_bp.route("/verification/history/export/excel", methods=["GET"])
@login_required
@reviewer_required
def export_history_excel():
    decision_filter = request.args.get("decision")
    doc_id = request.args.get("doc_id", type=int)
    xlsx_bytes = export_verification_history_excel(decision_filter=decision_filter, document_id=doc_id)
    return Response(
        xlsx_bytes,
        mimetype="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        headers={"Content-Disposition": "attachment; filename=meditrust_verification_history.xlsx"},
    )


@verify_bp.route("/cases/history/export/pdf", methods=["GET"])
@verify_bp.route("/verification/history/export/pdf", methods=["GET"])
@login_required
@reviewer_required
def export_history_pdf():
    decision_filter = request.args.get("decision")
    doc_id = request.args.get("doc_id", type=int)
    pdf_bytes = export_verification_history_pdf(decision_filter=decision_filter, document_id=doc_id)
    return Response(
        pdf_bytes,
        mimetype="application/pdf",
        headers={"Content-Disposition": "attachment; filename=meditrust_verification_history.pdf"},
    )


@verify_bp.route("/cases/<int:doc_id>/verification-pdf", methods=["GET"])
@login_required
def download_auto_verification_pdf(doc_id: int):
    """Serves the automatically generated verification PDF dossier or builds one on demand."""
    doc = MedicalDocument.query.get_or_404(doc_id)
    if not check_document_access(doc, session["user_id"], session.get("role", "patient")):
        abort(403)

    base_upload = current_app.config.get("UPLOAD_FOLDER") or os.path.join(current_app.root_path, "private_uploads")
    stored_pdf = os.path.join(base_upload, "verification_reports", f"MediTrust_Verification_Doc_{doc_id}.pdf")
    if os.path.exists(stored_pdf):
        with open(stored_pdf, "rb") as fp:
            pdf_bytes = fp.read()
        return send_file(
            io.BytesIO(pdf_bytes),
            mimetype="application/pdf",
            as_attachment=True,
            download_name=f"MediTrust_Verification_Doc_{doc_id}.pdf",
        )

    from services.pdf_report_generator import generate_forensic_pdf_report
    buf = generate_forensic_pdf_report(doc_id, base_url=request.host_url.rstrip("/"))
    return send_file(
        buf,
        mimetype="application/pdf",
        as_attachment=True,
        download_name=f"MediTrust_Verification_Doc_{doc_id}.pdf",
    )


# ---------------------------------------------------------------------
# Complete Audit Log Explorer
# ---------------------------------------------------------------------

@verify_bp.route("/audit/logs", methods=["GET"])
@verify_bp.route("/audit-logs", methods=["GET"])
@login_required
@admin_required
def audit_logs_view():
    """
    Enterprise Audit Trail Viewer:
    Supports multi-criteria filtering by action type, user, date range, keyword search.
    """
    action_type = request.args.get("action", "").strip()
    user_id = request.args.get("user_id", type=int)
    keyword = request.args.get("q", "").strip()
    date_from_raw = request.args.get("date_from", "").strip()
    date_to_raw = request.args.get("date_to", "").strip()
    page = request.args.get("page", 1, type=int)

    date_from = None
    date_to = None
    if date_from_raw:
        try:
            date_from = datetime.strptime(date_from_raw, "%Y-%m-%d")
        except ValueError:
            pass

    if date_to_raw:
        try:
            date_to = datetime.strptime(date_to_raw, "%Y-%m-%d").replace(hour=23, minute=59, second=59)
        except ValueError:
            pass

    pagination = get_audit_logs(
        action_type=action_type,
        user_id=user_id,
        date_from=date_from,
        date_to=date_to,
        keyword=keyword,
        page=page,
        per_page=25,
    )

    # Distinct action types for filter dropdown
    distinct_actions = [
        row[0] for row in db.session.query(AuditTrailLog.action_type).distinct().order_by(AuditTrailLog.action_type).all()
    ]
    users_list = User.query.order_by(User.username).all()

    return render_template(
        "audit/logs.html",
        pagination=pagination,
        logs=pagination.items,
        action_type=action_type,
        user_id=user_id,
        keyword=keyword,
        date_from_raw=date_from_raw,
        date_to_raw=date_to_raw,
        distinct_actions=distinct_actions,
        users_list=users_list,
        user=session,
    )


# ---------------------------------------------------------------------
# Notification Center
# ---------------------------------------------------------------------

@verify_bp.route("/notifications", methods=["GET"])
@login_required
def notification_center():
    """
    Notification center: shows user alerts (processing complete, duplicates found,
    tampering flagged, pending verification).
    """
    user_id = session.get("user_id")
    unread_only = request.args.get("unread", "0") == "1"
    page = request.args.get("page", 1, type=int)

    pagination = get_user_notifications(user_id=user_id, unread_only=unread_only, page=page, per_page=15)
    unread_count = get_unread_notification_count(user_id)

    return render_template(
        "notifications/list.html",
        pagination=pagination,
        notifications=pagination.items,
        unread_only=unread_only,
        unread_count=unread_count,
        user=session,
    )


@verify_bp.route("/notifications/<int:notif_id>/read", methods=["POST"])
@login_required
def mark_single_notification_read(notif_id: int):
    user_id = session.get("user_id")
    success = mark_notification_read(notif_id, user_id=user_id)
    if request.is_json:
        return jsonify({"success": success})
    flash("Notification marked as read.")
    return redirect(url_for("verification.notification_center"))


@verify_bp.route("/notifications/read-all", methods=["POST"])
@login_required
def mark_all_read():
    user_id = session.get("user_id")
    mark_all_notifications_read(user_id)
    if request.is_json:
        return jsonify({"success": True})
    flash("All notifications marked as read.")
    return redirect(url_for("verification.notification_center"))


@verify_bp.route("/api/notifications/unread-count", methods=["GET"])
@login_required
def api_unread_count():
    user_id = session.get("user_id")
    count = get_unread_notification_count(user_id)
    return jsonify({"unread_count": count})
