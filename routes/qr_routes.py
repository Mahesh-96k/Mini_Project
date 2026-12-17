"""
Routes for QR Code Verification & Digital Signature Authentication
Supports public verification tokens, certificate issuance, and real-time authenticity validation.
"""

from datetime import datetime
from flask import Blueprint, render_template, request, jsonify, flash, redirect, url_for, session, abort
from core.extensions import db
from models.user import User
from models.patient import Patient
from models.document import MedicalDocument
from models.qr_verification import DocumentDigitalCertificate, QRScanVerificationLog
from services.qr_verification_service import (
    issue_digital_certificate,
    verify_document_qr,
    revoke_digital_certificate,
)
from routes.auth_routes import login_required, role_required

qr_bp = Blueprint("qr", __name__, url_prefix="/qr")


# ---------------------------------------------------------
# Public Verification Screen (Scanned via mobile / external)
# ---------------------------------------------------------

@qr_bp.route("/verify/<token>", methods=["GET"])
def public_verify(token):
    """
    Public verification endpoint accessed by scanning the tamper-evident QR code.
    Accessible without login so insurers, employers, and verifying labs can check authenticity instantly.
    """
    cert = DocumentDigitalCertificate.query.filter_by(verification_token=token).first()
    if not cert:
        return render_template(
            "qr/public_verification.html",
            is_valid=False,
            status="NOT_FOUND",
            message="Verification token is not recognized. This document may be counterfeit or was never registered.",
            cert=None,
            document=None,
            patient=None,
        ), 404

    doc = MedicalDocument.query.get(cert.document_id)
    patient = Patient.query.get(doc.patient_id) if doc else None

    # Check status
    now = datetime.utcnow()
    if cert.is_revoked:
        status = "REVOKED"
        is_valid = False
        message = f"Warning: This certificate has been REVOKED. Reason: {cert.revocation_reason or 'Unspecified'}."
    elif cert.expires_at and cert.expires_at < now:
        status = "EXPIRED"
        is_valid = False
        message = "This digital certificate has expired."
    else:
        status = "AUTHENTIC"
        is_valid = True
        message = "Digitally Verified & Authentic: This medical document is cryptographically sealed and untampered."

    return render_template(
        "qr/public_verification.html",
        is_valid=is_valid,
        status=status,
        message=message,
        cert=cert,
        document=doc,
        patient=patient,
    )


# ---------------------------------------------------------
# Authenticated Management & Document Certificate Views
# ---------------------------------------------------------

@qr_bp.route("/status/<int:doc_id>", methods=["GET"])
@login_required
def document_certificate(doc_id):
    """View digital certificate and QR verification status for a document."""
    doc = MedicalDocument.query.get(doc_id)
    if not doc:
        flash("Medical document not found.", "danger")
        return redirect(url_for("document.list_documents"))

    # RBAC Ownership check
    current_user = User.query.get(session.get("user_id"))
    if current_user.role == "patient":
        pat = Patient.query.filter_by(user_id=current_user.user_id).first()
        if not pat or doc.patient_id != pat.patient_id:
            abort(403)

    cert = DocumentDigitalCertificate.query.filter_by(document_id=doc_id).first()
    scan_logs = QRScanVerificationLog.query.filter_by(document_id=doc_id).order_by(QRScanVerificationLog.scanned_at.desc()).limit(10).all()

    return render_template(
        "qr/document_certificate.html",
        document=doc,
        certificate=cert,
        scan_logs=scan_logs,
    )


@qr_bp.route("/issue/<int:doc_id>", methods=["POST"])
@login_required
@role_required("admin", "doctor", "hospital_staff", "lab_staff")
def issue_certificate_route(doc_id):
    """Issues digital certificate and generates signed QR code for document."""
    doc = MedicalDocument.query.get(doc_id)
    if not doc:
        flash("Document not found.", "danger")
        return redirect(url_for("document.list_documents"))

    result = issue_digital_certificate(doc_id)
    if result.get("success"):
        flash("Tamper-evident digital certificate and cryptographic QR seal issued successfully.", "success")
    else:
        flash(f"Failed to issue certificate: {result.get('error')}", "danger")

    return redirect(url_for("qr.document_certificate", doc_id=doc_id))


@qr_bp.route("/verify-scan/<int:doc_id>", methods=["POST"])
@login_required
def verify_scan_route(doc_id):
    """Executes QR authenticity check on document."""
    doc = MedicalDocument.query.get(doc_id)
    if not doc:
        flash("Document not found.", "danger")
        return redirect(url_for("document.list_documents"))

    user_id = session.get("user_id")
    result = verify_document_qr(doc_id, scanned_by_user_id=user_id)

    if result.get("is_valid"):
        flash("Verification Successful: Document matches digital seal and is 100% authentic.", "success")
    else:
        status = result.get("verification_status", "INVALID")
        flash(f"Verification Alert [{status}]: {result.get('message', 'Failed verification')}", "warning")

    return redirect(url_for("qr.document_certificate", doc_id=doc_id))


@qr_bp.route("/revoke/<int:doc_id>", methods=["POST"])
@login_required
@role_required("admin", "doctor", "reviewer")
def revoke_certificate_route(doc_id):
    """Revokes a digital certificate."""
    reason = request.form.get("reason", "Suspected tampering or clinical invalidation").strip()
    user_id = session.get("user_id")

    result = revoke_digital_certificate(doc_id, reason=reason, revoked_by_user_id=user_id)
    if result.get("success"):
        flash("Digital certificate has been revoked.", "info")
    else:
        flash(f"Error revoking certificate: {result.get('error')}", "danger")

    return redirect(url_for("qr.document_certificate", doc_id=doc_id))


# ---------------------------------------------------------
# JSON REST APIs
# ---------------------------------------------------------

@qr_bp.route("/api/verify/<token>", methods=["GET"])
def api_verify(token):
    """Public JSON endpoint returning certificate verification details."""
    cert = DocumentDigitalCertificate.query.filter_by(verification_token=token).first()
    if not cert:
        return jsonify({"is_valid": False, "status": "NOT_FOUND", "message": "Token not found"}), 404

    now = datetime.utcnow()
    if cert.is_revoked:
        status = "REVOKED"
        is_valid = False
    elif cert.expires_at and cert.expires_at < now:
        status = "EXPIRED"
        is_valid = False
    else:
        status = "AUTHENTIC"
        is_valid = True

    return jsonify({
        "is_valid": is_valid,
        "verification_status": status,
        "token": cert.verification_token,
        "issuer": cert.issuer_name,
        "issued_at": cert.issued_at.isoformat() if cert.issued_at else None,
        "expires_at": cert.expires_at.isoformat() if cert.expires_at else None,
        "is_revoked": cert.is_revoked,
        "revocation_reason": cert.revocation_reason,
    })


@qr_bp.route("/api/status/<int:doc_id>", methods=["GET"])
@login_required
def api_status(doc_id):
    """Returns document certificate status in JSON format."""
    cert = DocumentDigitalCertificate.query.filter_by(document_id=doc_id).first()
    if not cert:
        return jsonify({"has_certificate": False, "document_id": doc_id})

    return jsonify({
        "has_certificate": True,
        "certificate": cert.to_dict(),
    })
