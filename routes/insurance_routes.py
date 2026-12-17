import json
import uuid
from datetime import datetime
from flask import Blueprint, render_template, request, redirect, url_for, flash, session, jsonify, abort, current_app

from core.extensions import db
from models.user import User, AuditTrailLog
from models.patient import Patient
from models.document import MedicalDocument
from models.insurance import InsuranceClaim
from routes.auth_routes import login_required
from services.insurance_service import (
    adjudicate_insurance_claim,
    get_claim_verification_history,
    get_insurance_analytics,
)

insurance_bp = Blueprint("insurance", __name__, url_prefix="/claims")


@insurance_bp.route("", methods=["GET"])
@login_required
def list_claims():
    """
    Insurance Claims Queue & Adjudication Dashboard:
    Displays pending, under review, and completed insurance claims.
    """
    user_id = session.get("user_id")
    user_role = session.get("role", "patient")

    if user_role in ("admin", "reviewer", "hospital_staff"):
        claims = InsuranceClaim.query.order_by(InsuranceClaim.submitted_at.desc()).all()
        analytics = get_insurance_analytics()
        patients_list = Patient.query.order_by(Patient.full_name.asc()).all()
        patient_documents = MedicalDocument.query.order_by(MedicalDocument.document_id.desc()).limit(50).all()
    else:
        # Patient can only view their own claims
        patient = Patient.query.filter_by(user_id=user_id).first()
        if patient:
            claims = InsuranceClaim.query.filter_by(patient_id=patient.patient_id).order_by(InsuranceClaim.submitted_at.desc()).all()
            analytics = get_insurance_analytics(patient_id=patient.patient_id)
            patients_list = [patient]
            patient_documents = MedicalDocument.query.filter_by(patient_id=patient.patient_id).order_by(MedicalDocument.document_id.desc()).all()
        else:
            claims = []
            analytics = get_insurance_analytics(patient_id=-1)
            patients_list = []
            patient_documents = []

    return render_template(
        "insurance/dashboard.html",
        claims=claims,
        analytics=analytics,
        patients_list=patients_list,
        patient_documents=patient_documents,
        user_role=user_role,
    )


@insurance_bp.route("/submit", methods=["POST"])
@login_required
def submit_claim():
    """Submits a new insurance claim with optional uploaded or existing supporting documents."""
    user_id = session.get("user_id")
    user_role = session.get("role", "patient")
    user = User.query.get(user_id)

    patient_id = request.form.get("patient_id", type=int)
    if user_role == "patient":
        pat = Patient.query.filter_by(user_id=user_id).first()
        if not pat:
            flash("Patient profile required to submit a claim.", "danger")
            return redirect(url_for("insurance.list_claims"))
        patient_id = pat.patient_id

    policy_number = (request.form.get("policy_number") or "").strip()
    insurer_name = (request.form.get("insurer_name") or "MediTrust National Health").strip()
    claimed_amount = request.form.get("claimed_amount", type=float) or 0.0
    claim_number = (request.form.get("claim_number") or f"CLM-{datetime.utcnow().strftime('%Y%m%d')}-{uuid.uuid4().hex[:5].upper()}").strip()

    bill_doc_id = request.form.get("bill_document_id", type=int) or None
    discharge_doc_id = request.form.get("discharge_document_id", type=int) or None
    rx_doc_id = request.form.get("prescription_document_id", type=int) or None
    lab_doc_id = request.form.get("lab_document_id", type=int) or None

    # Handle inline uploaded supporting documents
    upload_folder = current_app.config.get("UPLOAD_FOLDER", "private_uploads")
    target_pat = Patient.query.get(patient_id) if patient_id else None
    from services.document_service import save_and_ingest_document, process_medical_document

    def _ingest_if_present(field_key: str, doc_type: str):
        fs = request.files.get(field_key)
        if fs and fs.filename:
            d = save_and_ingest_document(
                uploader=user,
                file_storage=fs,
                upload_folder=upload_folder,
                document_type=doc_type,
                custom_patient_name=target_pat.full_name if target_pat else None,
            )
            try:
                process_medical_document(d.document_id)
            except Exception:
                pass
            return d.document_id
        return None

    bill_doc_id = _ingest_if_present("bill_file", "bill") or bill_doc_id
    discharge_doc_id = _ingest_if_present("discharge_file", "discharge_summary") or discharge_doc_id
    rx_doc_id = _ingest_if_present("prescription_file", "prescription") or rx_doc_id
    lab_doc_id = _ingest_if_present("lab_file", "lab_report") or lab_doc_id

    claim = InsuranceClaim(
        claim_number=claim_number,
        patient_id=patient_id,
        policy_number=policy_number or "POL-UNSPECIFIED",
        insurer_name=insurer_name,
        claimed_amount=claimed_amount,
        bill_document_id=bill_doc_id,
        discharge_document_id=discharge_doc_id,
        prescription_document_id=rx_doc_id,
        lab_document_id=lab_doc_id,
        adjudication_status="submitted",
        submitted_at=datetime.utcnow(),
    )
    db.session.add(claim)
    db.session.commit()

    db.session.add(AuditTrailLog(
        user_id=user_id,
        action_type="INSURANCE_CLAIM_SUBMITTED",
        details=f"Submitted Claim {claim.claim_number} (Policy {claim.policy_number}, ₹{claimed_amount:,.2f}).",
        timestamp=datetime.utcnow(),
    ))
    db.session.commit()

    # Run automated verification immediately
    adjudicate_insurance_claim(claim.claim_id, adjudicator_user_id=user_id)
    flash(f"Claim {claim.claim_number} submitted and screened.", "success")
    return redirect(url_for("insurance.view_claim", claim_id=claim.claim_id))


@insurance_bp.route("/<int:claim_id>", methods=["GET"])
@login_required
def view_claim(claim_id):
    """
    Claim Forensic Adjudication Cockpit:
    Displays claim documents, invoice reconciliation, detected fraud anomalies,
    and approved payout status.
    """
    user_id = session.get("user_id")
    user_role = session.get("role", "patient")

    claim = InsuranceClaim.query.get_or_404(claim_id)

    # Check access permissions
    if user_role == "patient":
        patient = Patient.query.filter_by(user_id=user_id).first()
        if not patient or claim.patient_id != patient.patient_id:
            abort(403)

    findings = []
    if claim.findings_json:
        try:
            findings = json.loads(claim.findings_json)
        except Exception:
            findings = []

    verification_history = get_claim_verification_history(claim_id)

    return render_template(
        "insurance/adjudication.html",
        claim=claim,
        findings=findings,
        verification_history=verification_history,
        user_role=user_role,
    )


@insurance_bp.route("/adjudicate/<int:claim_id>", methods=["POST"])
@login_required
def trigger_adjudication(claim_id):
    """
    Triggers automated forensic adjudication for an insurance claim.
    """
    user_id = session.get("user_id")
    user_role = session.get("role", "patient")

    if user_role == "patient":
        abort(403)

    claim = InsuranceClaim.query.get_or_404(claim_id)
    result = adjudicate_insurance_claim(claim_id, adjudicator_user_id=user_id)

    # Log to audit trail
    trail = AuditTrailLog(
        user_id=user_id,
        action_type="INSURANCE_CLAIM_ADJUDICATION",
        details=f"Adjudicated claim #{claim.claim_number} (Decision: {result['adjudication_status'].upper()}, Risk Score: {result['fraud_risk_score']}%)",
        timestamp=datetime.utcnow(),
    )
    db.session.add(trail)
    db.session.commit()

    flash(f"Claim #{claim.claim_number} adjudicated: {result['adjudication_status'].upper()} (Risk: {result['fraud_risk_score']}%)", "success")
    return redirect(url_for("insurance.view_claim", claim_id=claim_id))


@insurance_bp.route("/api/<int:claim_id>", methods=["GET"])
@login_required
def api_claim_adjudication(claim_id):
    """
    JSON API returning automated adjudication results.
    """
    user_id = session.get("user_id")
    user_role = session.get("role", "patient")

    claim = InsuranceClaim.query.get_or_404(claim_id)
    if user_role == "patient":
        patient = Patient.query.filter_by(user_id=user_id).first()
        if not patient or claim.patient_id != patient.patient_id:
            return jsonify({"success": False, "error": "Access forbidden"}), 403

    try:
        result = adjudicate_insurance_claim(claim_id)
        return jsonify({"success": True, "data": result})
    except Exception as e:
        return jsonify({"success": False, "error": str(e)}), 400


@insurance_bp.route("/api/list", methods=["GET"])
@login_required
def api_claims_list():
    """
    JSON API returning list of insurance claims.
    """
    user_id = session.get("user_id")
    user_role = session.get("role", "patient")

    if user_role in ("admin", "reviewer", "hospital_staff"):
        claims = InsuranceClaim.query.all()
    else:
        patient = Patient.query.filter_by(user_id=user_id).first()
        claims = InsuranceClaim.query.filter_by(patient_id=patient.patient_id).all() if patient else []

    return jsonify({"success": True, "claims": [c.to_dict() for c in claims]})


@insurance_bp.route("/api/analytics", methods=["GET"])
@login_required
def api_insurance_analytics():
    user_id = session.get("user_id")
    user_role = session.get("role", "patient")
    scoped_pid = None
    if user_role not in ("admin", "reviewer", "hospital_staff"):
        pat = Patient.query.filter_by(user_id=user_id).first()
        scoped_pid = pat.patient_id if pat else -1
    return jsonify({"success": True, "analytics": get_insurance_analytics(patient_id=scoped_pid)})


@insurance_bp.route("/api/<int:claim_id>/history", methods=["GET"])
@login_required
def api_claim_history(claim_id):
    user_id = session.get("user_id")
    user_role = session.get("role", "patient")
    claim = InsuranceClaim.query.get_or_404(claim_id)
    if user_role == "patient":
        pat = Patient.query.filter_by(user_id=user_id).first()
        if not pat or claim.patient_id != pat.patient_id:
            return jsonify({"success": False, "error": "Access forbidden"}), 403
    return jsonify({"success": True, "claim_id": claim_id, "history": get_claim_verification_history(claim_id)})
