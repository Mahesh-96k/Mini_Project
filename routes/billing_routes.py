import json
from datetime import datetime
from flask import Blueprint, render_template, request, redirect, url_for, flash, session, jsonify, abort

from core.extensions import db
from models.user import User, AuditTrailLog
from models.patient import Patient
from models.document import MedicalDocument, BillingAuditRecord
from routes.auth_routes import login_required
from routes.document_routes import check_document_access
from services.billing_service import audit_medical_bill
from services.document_service import get_or_create_patient_for_user

billing_bp = Blueprint("billing", __name__, url_prefix="/billing")


@billing_bp.route("", methods=["GET"])
@login_required
def select_billing_audit():
    """
    Medical Billing Audit Hub:
    Allows user to select a medical bill and cross-reference with optional
    prescriptions and lab reports to detect duplicate charges, unprescribed meds,
    phantom tests, and mathematical sum errors.
    """
    user_id = session.get("user_id")
    user_role = session.get("role", "patient")

    patient_id = request.args.get("patient_id", type=int)

    if user_role == "patient":
        user = User.query.get(user_id)
        current_pat = get_or_create_patient_for_user(user)
        patient_id = current_pat.patient_id

    patients_list = []
    if user_role in ("admin", "reviewer", "hospital_staff", "lab_staff"):
        patients_list = Patient.query.order_by(Patient.full_name).all()

    bills = []
    prescriptions = []
    lab_reports = []
    selected_patient = None

    if patient_id:
        selected_patient = Patient.query.get(patient_id)
        if selected_patient:
            bills = (
                MedicalDocument.query.filter_by(patient_id=selected_patient.patient_id)
                .filter(MedicalDocument.document_type.in_(["bill", "invoice", "other", "discharge_summary"]))
                .order_by(MedicalDocument.upload_timestamp.desc())
                .all()
            )
            prescriptions = (
                MedicalDocument.query.filter_by(patient_id=selected_patient.patient_id)
                .filter(MedicalDocument.document_type.in_(["prescription", "discharge_summary"]))
                .order_by(MedicalDocument.upload_timestamp.desc())
                .all()
            )
            lab_reports = (
                MedicalDocument.query.filter_by(patient_id=selected_patient.patient_id)
                .filter(MedicalDocument.document_type.in_(["lab_report", "discharge_summary"]))
                .order_by(MedicalDocument.upload_timestamp.desc())
                .all()
            )

    recent_audits = []
    if selected_patient:
        recent_audits = (
            BillingAuditRecord.query.filter_by(patient_id=selected_patient.patient_id)
            .order_by(BillingAuditRecord.audited_at.desc())
            .limit(10)
            .all()
        )
    elif user_role in ("admin", "reviewer"):
        recent_audits = (
            BillingAuditRecord.query.order_by(BillingAuditRecord.audited_at.desc())
            .limit(15)
            .all()
        )

    return render_template(
        "billing/select.html",
        patient=selected_patient,
        patients=patients_list,
        bills=bills,
        prescriptions=prescriptions,
        lab_reports=lab_reports,
        recent_audits=recent_audits,
    )


@billing_bp.route("/run", methods=["POST"])
@login_required
def run_billing_audit():
    user_id = session.get("user_id")
    user_role = session.get("role", "patient")

    bill_id = request.form.get("bill_id", type=int)
    rx_id = request.form.get("rx_id", type=int) or None
    lab_id = request.form.get("lab_id", type=int) or None

    if not bill_id:
        flash("Please select a medical bill document to audit.", "warning")
        return redirect(url_for("billing.select_billing_audit"))

    bill_doc = MedicalDocument.query.get_or_404(bill_id)
    if not check_document_access(bill_doc, user_id, user_role):
        abort(403)

    return redirect(url_for("billing.view_billing_audit", bill_id=bill_id, rx_id=rx_id, lab_id=lab_id))


@billing_bp.route("/audit/<int:bill_id>", methods=["GET"])
@login_required
def view_billing_audit(bill_id):
    user_id = session.get("user_id")
    user_role = session.get("role", "patient")

    bill_doc = MedicalDocument.query.get_or_404(bill_id)
    if not check_document_access(bill_doc, user_id, user_role):
        abort(403)

    rx_id = request.args.get("rx_id", type=int) or None
    lab_id = request.args.get("lab_id", type=int) or None

    if rx_id:
        rx_doc = MedicalDocument.query.get(rx_id)
        if rx_doc and not check_document_access(rx_doc, user_id, user_role):
            rx_id = None

    if lab_id:
        lab_doc = MedicalDocument.query.get(lab_id)
        if lab_doc and not check_document_access(lab_doc, user_id, user_role):
            lab_id = None

    # Perform forensic audit
    audit_data = audit_medical_bill(bill_doc_id=bill_id, prescription_doc_id=rx_id, lab_doc_id=lab_id)

    # Log to audit trail
    trail = AuditTrailLog(
        user_id=user_id,
        action_type="BILLING_AUDIT",
        details=f"Audited medical bill #{bill_id} (Score: {audit_data['discrepancy_score']}%, Status: {audit_data['audit_status']})",
        timestamp=datetime.utcnow(),
    )
    db.session.add(trail)
    db.session.commit()

    return render_template(
        "billing/report.html",
        audit=audit_data,
        bill_doc=bill_doc,
        rx_doc=MedicalDocument.query.get(rx_id) if rx_id else None,
        lab_doc=MedicalDocument.query.get(lab_id) if lab_id else None,
    )


@billing_bp.route("/api/audit/<int:bill_id>", methods=["GET"])
@login_required
def api_billing_audit(bill_id):
    user_id = session.get("user_id")
    user_role = session.get("role", "patient")

    bill_doc = MedicalDocument.query.get_or_404(bill_id)
    if not check_document_access(bill_doc, user_id, user_role):
        return jsonify({"success": False, "error": "Access forbidden"}), 403

    rx_id = request.args.get("rx_id", type=int) or None
    lab_id = request.args.get("lab_id", type=int) or None

    try:
        audit_data = audit_medical_bill(bill_doc_id=bill_id, prescription_doc_id=rx_id, lab_doc_id=lab_id)
        return jsonify({"success": True, "audit": audit_data})
    except Exception as e:
        return jsonify({"success": False, "error": str(e)}), 400
