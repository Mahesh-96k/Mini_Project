import os
import json
import logging
from flask import (
    Blueprint,
    render_template,
    request,
    redirect,
    url_for,
    flash,
    session,
    jsonify,
    send_file,
    current_app,
)

from core.extensions import db
from models.user import User, AuditTrailLog
from models.patient import Patient
from models.document import MedicalDocument, TamperRecord, DuplicateRecord, ExtractedField
from routes.auth_routes import login_required, role_required
from routes.document_routes import check_document_access
from services.tampering_detector import (
    run_tampering_rules_engine,
    generate_annotated_preview,
    analyze_image_ela,
    analyze_digital_signatures,
    compare_forensic_documents,
    get_document_version_history,
)

logger = logging.getLogger("meditrust.tampering")

tamper_bp = Blueprint("tampering", __name__, url_prefix="/tampering")


@tamper_bp.route("", methods=["GET"])
@tamper_bp.route("/", methods=["GET"])
@login_required
def list_tampering_records():
    user = User.query.get(session["user_id"])
    role = session.get("role", "patient")

    if role in ("admin", "reviewer", "doctor", "lab_technician"):
        docs = MedicalDocument.query.order_by(MedicalDocument.document_id.desc()).all()
    else:
        patient = Patient.query.filter_by(user_id=user.user_id).first()
        if patient:
            docs = MedicalDocument.query.filter(
                (MedicalDocument.patient_id == patient.patient_id) | (MedicalDocument.uploader_id == user.user_id)
            ).order_by(MedicalDocument.document_id.desc()).all()
        else:
            docs = MedicalDocument.query.filter_by(uploader_id=user.user_id).order_by(MedicalDocument.document_id.desc()).all()

    doc_stats = {}
    for doc in docs:
        records = TamperRecord.query.filter_by(document_id=doc.document_id).all()
        meta_count = sum(1 for r in records if r.detection_type in ("pdf_metadata", "image_metadata") and r.severity != "info")
        font_count = sum(1 for r in records if r.detection_type in ("font_inconsistency", "text_modification") and r.severity != "info")
        ela_count = sum(1 for r in records if r.detection_type in ("image_ela", "ADVANCED_IMAGE_FORENSICS") and r.severity in ("medium", "high", "critical"))
        time_count = sum(1 for r in records if r.detection_type == "date_timeline" and r.severity != "info")
        dup_count = sum(1 for r in records if r.detection_type == "duplicate_collision" and r.severity != "info")
        sig_count = sum(1 for r in records if r.detection_type == "signature_validation" and r.severity != "info")
        doc_stats[doc.document_id] = {
            "meta_count": meta_count,
            "font_count": font_count,
            "ela_count": ela_count,
            "time_count": time_count,
            "dup_count": dup_count,
            "sig_count": sig_count,
            "total_indicators": meta_count + font_count + ela_count + time_count + dup_count + sig_count,
        }

    return render_template(
        "tampering/list.html",
        documents=docs,
        doc_stats=doc_stats,
        user=user,
        role=role,
    )


@tamper_bp.route("/<int:doc_id>", methods=["GET"])
@login_required
def view_tampering_report(doc_id: int):
    user = User.query.get(session["user_id"])
    role = session.get("role", "patient")

    doc = MedicalDocument.query.get_or_404(doc_id)

    if not check_document_access(doc, user.user_id, role):
        flash("Access Denied: You do not have permission to inspect this document's tampering forensics.")
        return redirect(url_for("document.list_documents")), 403

    # If document has never undergone tampering scan, run it now
    if not doc.tamper_scan_timestamp:
        try:
            run_tampering_rules_engine(doc.document_id)
            doc = MedicalDocument.query.get(doc_id)
        except Exception as scan_err:
            logger.exception(f"Error executing auto tampering scan for Doc #{doc_id}: {scan_err}")
            flash(f"Forensic scan notice: {str(scan_err)}")

    records = TamperRecord.query.filter_by(document_id=doc.document_id).order_by(TamperRecord.tamper_id.asc()).all()

    # Partition records by detection category (counting true discrepancies)
    metadata_records = [r for r in records if r.detection_type in ("pdf_metadata", "image_metadata") and r.severity != "info"]
    font_records = [r for r in records if r.detection_type in ("font_inconsistency", "text_modification") and r.severity != "info"]
    ela_records = [r for r in records if r.detection_type in ("image_ela", "ADVANCED_IMAGE_FORENSICS") and r.severity in ("medium", "high", "critical")]
    timeline_records = [r for r in records if r.detection_type == "date_timeline" and r.severity != "info"]
    duplicate_records = [r for r in records if r.detection_type == "duplicate_collision" and r.severity != "info"]
    signature_records = [r for r in records if r.detection_type == "signature_validation" and r.severity != "info"]

    # Check for ELA image on disk; generate on-demand if missing
    base_upload_dir = os.path.dirname(doc.file_path) if doc.file_path else "private_uploads"
    ela_dir = os.path.join(base_upload_dir, "ela_analysis")
    os.makedirs(ela_dir, exist_ok=True)
    matching_files = [f for f in os.listdir(ela_dir) if f.startswith(f"ela_doc_{doc.document_id}_")]
    if not matching_files and doc.file_path and os.path.exists(doc.file_path):
        try:
            analyze_image_ela(doc.file_path, ela_dir, doc.document_id)
            matching_files = [f for f in os.listdir(ela_dir) if f.startswith(f"ela_doc_{doc.document_id}_")]
        except Exception as e:
            logger.warning(f"Could not generate on-demand ELA for doc {doc.document_id}: {e}")
    has_ela_img = bool(matching_files)

    # Check for annotated preview image on disk; generate on-demand if missing
    annotated_dir = os.path.join(base_upload_dir, "annotated_previews")
    os.makedirs(annotated_dir, exist_ok=True)
    annotated_preview_path = os.path.join(annotated_dir, f"annotated_doc_{doc.document_id}.png")
    if not os.path.exists(annotated_preview_path) and doc.file_path and os.path.exists(doc.file_path):
        try:
            generate_annotated_preview(doc, records, annotated_dir)
        except Exception as e:
            logger.warning(f"Could not generate on-demand preview for doc {doc.document_id}: {e}")
    has_annotated_preview = os.path.exists(annotated_preview_path)

    # Digital Signature & Cryptographic Hash Verification
    signature_summary, _ = analyze_digital_signatures(doc)

    # Document Version History
    version_history = get_document_version_history(doc.document_id)

    # Optional Advanced Image Forensics & ELA Splice metrics (safely queried)
    image_forensics = None
    ela_forensics = None
    try:
        from models.image_forensics import ForensicImageAnalysis
        image_forensics = ForensicImageAnalysis.query.filter_by(document_id=doc.document_id).first()
    except Exception:
        pass
    try:
        from models.ela_forensics import ELAForensicRecord
        ela_forensics = ELAForensicRecord.query.filter_by(document_id=doc.document_id).first()
    except Exception:
        pass

    # Candidate documents for Original vs Modified Forensic Comparison
    compare_candidates = MedicalDocument.query.filter(
        MedicalDocument.patient_id == doc.patient_id,
        MedicalDocument.document_id != doc.document_id,
    ).order_by(MedicalDocument.document_id.desc()).limit(15).all()

    return render_template(
        "tampering/detail.html",
        document=doc,
        records=records,
        metadata_records=metadata_records,
        font_records=font_records,
        ela_records=ela_records,
        timeline_records=timeline_records,
        duplicate_records=duplicate_records,
        signature_records=signature_records,
        signature_summary=signature_summary,
        version_history=version_history,
        image_forensics=image_forensics,
        ela_forensics=ela_forensics,
        compare_candidates=compare_candidates,
        has_ela_img=has_ela_img,
        has_annotated_preview=has_annotated_preview,
        user=user,
        role=role,
    )


@tamper_bp.route("/<int:doc_id>/rescan", methods=["POST"])
@login_required
def rescan_document(doc_id: int):
    user = User.query.get(session["user_id"])
    role = session.get("role", "patient")

    doc = MedicalDocument.query.get_or_404(doc_id)
    if not check_document_access(doc, user.user_id, role):
        flash("Access Denied.")
        return redirect(url_for("document.list_documents")), 403

    try:
        res = run_tampering_rules_engine(doc_id)
        flash(f"Tampering scan re-calculated. Risk Level: {res['tamper_risk_level'].upper()} (Score: {res['tamper_risk_score']}/100, Indicators: {res['total_indicators']}).")
    except Exception as exc:
        logger.exception(f"Rescan error for Doc #{doc_id}: {exc}")
        flash(f"Tampering scan failed: {str(exc)}")

    return redirect(url_for("tampering.view_tampering_report", doc_id=doc_id))


@tamper_bp.route("/record/<int:tamper_id>/status", methods=["POST"])
@login_required
@role_required("admin", "reviewer")
def update_indicator_status(tamper_id: int):
    user = User.query.get(session["user_id"])
    rec = TamperRecord.query.get_or_404(tamper_id)

    new_status = request.form.get("status", "flagged").strip().lower()
    notes = request.form.get("notes", "").strip()

    if new_status not in ("flagged", "reviewed", "dismissed"):
        flash("Invalid status choice.")
        return redirect(url_for("tampering.view_tampering_report", doc_id=rec.document_id))

    old_status = rec.analysis_status
    rec.analysis_status = new_status
    db.session.commit()

    # Audit Trail
    audit = AuditTrailLog(
        user_id=user.user_id,
        action_type="TAMPER_STATUS_UPDATE",
        details=f"Tamper indicator #{rec.tamper_id} ({rec.detection_type}) status changed from '{old_status}' to '{new_status}'. Reviewer note: '{notes or 'None'}'",
    )
    db.session.add(audit)
    db.session.commit()

    flash(f"Indicator #{rec.tamper_id} status updated to '{new_status}'.")
    return redirect(url_for("tampering.view_tampering_report", doc_id=rec.document_id))


@tamper_bp.route("/ela/<int:doc_id>", methods=["GET"])
@login_required
def serve_ela_image(doc_id: int):
    user = User.query.get(session["user_id"])
    role = session.get("role", "patient")

    doc = MedicalDocument.query.get_or_404(doc_id)
    if not check_document_access(doc, user.user_id, role):
        return "Unauthorized", 403

    base_upload_dir = os.path.dirname(doc.file_path) if doc.file_path else "private_uploads"
    ela_dir = os.path.join(base_upload_dir, "ela_analysis")
    os.makedirs(ela_dir, exist_ok=True)

    # Find matching file, generate on-demand if missing
    matching_files = [f for f in os.listdir(ela_dir) if f.startswith(f"ela_doc_{doc.document_id}_")]
    if not matching_files and doc.file_path and os.path.exists(doc.file_path):
        try:
            from services.tampering_detector import analyze_image_ela
            analyze_image_ela(doc.file_path, ela_dir, doc.document_id)
            matching_files = [f for f in os.listdir(ela_dir) if f.startswith(f"ela_doc_{doc.document_id}_")]
        except Exception as e:
            logger.warning(f"Could not generate on-demand ELA for doc {doc.document_id}: {e}")

    if not matching_files:
        return "No ELA image found", 404

    latest_file = sorted(matching_files)[-1]
    return send_file(os.path.join(ela_dir, latest_file), mimetype="image/png")


@tamper_bp.route("/preview/<int:doc_id>", methods=["GET"])
@login_required
def serve_annotated_preview(doc_id: int):
    user = User.query.get(session["user_id"])
    role = session.get("role", "patient")

    doc = MedicalDocument.query.get_or_404(doc_id)
    if not check_document_access(doc, user.user_id, role):
        return "Unauthorized", 403

    base_upload_dir = os.path.dirname(doc.file_path) if doc.file_path else "private_uploads"
    annotated_dir = os.path.join(base_upload_dir, "annotated_previews")
    os.makedirs(annotated_dir, exist_ok=True)
    annotated_path = os.path.join(annotated_dir, f"annotated_doc_{doc.document_id}.png")

    if not os.path.exists(annotated_path) and doc.file_path and os.path.exists(doc.file_path):
        try:
            records = TamperRecord.query.filter_by(document_id=doc.document_id).all()
            generate_annotated_preview(doc, records, annotated_dir)
        except Exception as e:
            logger.warning(f"Could not generate on-demand preview for doc {doc.document_id}: {e}")

    if not os.path.exists(annotated_path):
        return "Annotated preview not generated", 404

    return send_file(annotated_path, mimetype="image/png")


@tamper_bp.route("/compare", methods=["GET"])
@login_required
def compare_redirect():
    orig_id = request.args.get("orig_doc_id", type=int)
    mod_id = request.args.get("mod_doc_id", type=int)
    if orig_id and mod_id:
        return redirect(url_for("tampering.forensic_compare_view", orig_doc_id=orig_id, mod_doc_id=mod_id))
    flash("Please select two documents to compare.")
    return redirect(url_for("tampering.list_tampering_records"))


@tamper_bp.route("/compare/<int:orig_doc_id>/<int:mod_doc_id>", methods=["GET"])
@login_required
def forensic_compare_view(orig_doc_id: int, mod_doc_id: int):
    user = User.query.get(session["user_id"])
    role = session.get("role", "patient")

    orig_doc = MedicalDocument.query.get_or_404(orig_doc_id)
    mod_doc = MedicalDocument.query.get_or_404(mod_doc_id)

    if not check_document_access(orig_doc, user.user_id, role) or not check_document_access(mod_doc, user.user_id, role):
        flash("Access Denied.")
        return redirect(url_for("tampering.list_tampering_records")), 403

    comparison = compare_forensic_documents(orig_doc_id, mod_doc_id)
    return render_template(
        "tampering/compare.html",
        comparison=comparison,
        orig_doc=orig_doc,
        mod_doc=mod_doc,
        user=user,
        role=role,
    )


@tamper_bp.route("/api/<int:doc_id>", methods=["GET"])
@login_required
def get_tampering_api(doc_id: int):
    user = User.query.get(session["user_id"])
    role = session.get("role", "patient")

    doc = MedicalDocument.query.get_or_404(doc_id)
    if not check_document_access(doc, user.user_id, role):
        return jsonify({"error": "Unauthorized"}), 403

    records = TamperRecord.query.filter_by(document_id=doc.document_id).all()
    sig_summary, _ = analyze_digital_signatures(doc)
    versions = get_document_version_history(doc.document_id)
    return jsonify({
        "document_id": doc.document_id,
        "tamper_risk_level": doc.tamper_risk_level or "low",
        "tamper_risk_score": doc.tamper_risk_score or 0.0,
        "indicator_count": len(records),
        "indicators": [r.to_dict() for r in records],
        "signature_summary": sig_summary,
        "version_count": len(versions),
    })


@tamper_bp.route("/api/<int:doc_id>/versions", methods=["GET"])
@login_required
def get_document_versions_api(doc_id: int):
    user = User.query.get(session["user_id"])
    role = session.get("role", "patient")

    doc = MedicalDocument.query.get_or_404(doc_id)
    if not check_document_access(doc, user.user_id, role):
        return jsonify({"error": "Unauthorized"}), 403

    return jsonify({
        "success": True,
        "document_id": doc.document_id,
        "versions": get_document_version_history(doc.document_id),
    })


@tamper_bp.route("/api/compare/<int:orig_doc_id>/<int:mod_doc_id>", methods=["GET"])
@login_required
def forensic_compare_api(orig_doc_id: int, mod_doc_id: int):
    user = User.query.get(session["user_id"])
    role = session.get("role", "patient")

    orig_doc = MedicalDocument.query.get_or_404(orig_doc_id)
    mod_doc = MedicalDocument.query.get_or_404(mod_doc_id)

    if not check_document_access(orig_doc, user.user_id, role) or not check_document_access(mod_doc, user.user_id, role):
        return jsonify({"error": "Unauthorized"}), 403

    return jsonify({
        "success": True,
        "comparison": compare_forensic_documents(orig_doc_id, mod_doc_id),
    })
