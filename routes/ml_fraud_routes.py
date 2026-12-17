from flask import Blueprint, render_template, request, redirect, url_for, flash, jsonify, session
from core.extensions import db
from models.document import MedicalDocument
from models.ml_fraud_model import MLFraudPrediction
from models.user import User
from routes.auth_routes import login_required, role_required
from services.ml_fraud_service import ml_fraud_classifier

ml_fraud_bp = Blueprint("ml_fraud_bp", __name__, url_prefix="/ml-fraud")


@ml_fraud_bp.route("/")
@login_required
def index():
    return redirect(url_for("ml_fraud_bp.dashboard"))


@ml_fraud_bp.route("/dashboard")
@login_required
def dashboard():
    current_user = User.query.get(session.get("user_id"))

    # Aggregations
    predictions = MLFraudPrediction.query.order_by(MLFraudPrediction.evaluated_at.desc()).all()
    total_eval = len(predictions)
    critical_count = sum(1 for p in predictions if p.risk_band in ("HIGH", "CRITICAL"))
    clean_count = sum(1 for p in predictions if p.risk_band == "LOW")
    mean_prob = (sum(p.fraud_probability for p in predictions) / total_eval) if total_eval > 0 else 0.0

    metadata = ml_fraud_classifier.get_model_metadata()
    benchmark = ml_fraud_classifier.evaluate_models_performance(include_human_adjudicated=True)
    versions = ml_fraud_classifier.get_model_versions()
    explain_rules = ml_fraud_classifier.get_explainable_decision_rules()

    # Query recent documents for the queue
    query = MedicalDocument.query
    if current_user.role == "patient" and current_user.patient:
        query = query.filter_by(patient_id=current_user.patient.patient_id)
    documents = query.order_by(MedicalDocument.upload_timestamp.desc()).limit(50).all()

    return render_template(
        "ml_fraud/dashboard.html",
        user=current_user,
        total_eval=total_eval,
        critical_count=critical_count,
        clean_count=clean_count,
        mean_prob=round(mean_prob, 3),
        metadata=metadata,
        benchmark=benchmark,
        versions=versions,
        explain_rules=explain_rules,
        documents=documents,
    )


@ml_fraud_bp.route("/inspect/<int:doc_id>")
@login_required
def inspect_document(doc_id):
    current_user = User.query.get(session.get("user_id"))
    doc = MedicalDocument.query.get_or_404(doc_id)

    # RBAC check: Patient can only view their own documents
    if current_user.role == "patient" and current_user.patient:
        if doc.patient_id != current_user.patient.patient_id:
            flash("Unauthorized access to document fraud evaluation.", "danger")
            return redirect(url_for("ml_fraud_bp.dashboard"))

    pred = MLFraudPrediction.query.filter_by(document_id=doc_id).first()
    if not pred:
        # Run ML evaluation on demand
        ml_fraud_classifier.evaluate_and_persist_document(doc_id)
        pred = MLFraudPrediction.query.filter_by(document_id=doc_id).first()

    metadata = ml_fraud_classifier.get_model_metadata()
    multi_model_eval = (
        ml_fraud_classifier.predict_fraud_risk(pred.feature_vector)
        if pred and pred.feature_vector
        else None
    )

    return render_template(
        "ml_fraud/inspect.html",
        user=current_user,
        doc=doc,
        prediction=pred,
        metadata=metadata,
        multi_model_eval=multi_model_eval,
    )


@ml_fraud_bp.route("/evaluate/<int:doc_id>", methods=["POST"])
@login_required
@role_required("doctor", "admin", "verifier")
def trigger_evaluate(doc_id):
    doc = MedicalDocument.query.get_or_404(doc_id)
    res = ml_fraud_classifier.evaluate_and_persist_document(doc_id)

    if res.get("success"):
        flash(f"ML Fraud Evaluation completed: {res['prediction']['verdict']} ({res['prediction']['fraud_probability']:.1%}).", "success")
    else:
        flash(f"Evaluation failed: {res.get('error')}", "danger")

    return redirect(url_for("ml_fraud_bp.inspect_document", doc_id=doc_id))


@ml_fraud_bp.route("/api/predict", methods=["GET", "POST"])
@login_required
def api_predict():
    """
    JSON API for ML fraud scoring.
    """
    if request.method == "POST":
        data = request.get_json(silent=True) or {}
        doc_id = data.get("document_id")
        features = data.get("features")
    else:
        doc_id = request.args.get("doc_id", type=int)
        features = None

    if doc_id:
        doc = MedicalDocument.query.get(doc_id)
        if not doc:
            return jsonify({"success": False, "error": "Document not found"}), 404
        res = ml_fraud_classifier.evaluate_and_persist_document(doc_id)
        return jsonify(res)

    if features:
        res = ml_fraud_classifier.predict_fraud_risk(features)
        return jsonify({"success": True, "prediction": res})

    return jsonify({"success": False, "error": "Either 'document_id' or 'features' must be provided."}), 400


@ml_fraud_bp.route("/api/metadata")
@login_required
def api_metadata():
    metadata = ml_fraud_classifier.get_model_metadata()
    return jsonify({"success": True, "metadata": metadata})


@ml_fraud_bp.route("/api/performance", methods=["GET"])
@login_required
def api_model_performance():
    """Returns multi-model precision, recall, F1, confusion matrices, and false-positive analysis."""
    if session.get("role", "patient") == "patient":
        return jsonify({"success": False, "error": "Access forbidden"}), 403
    performance = ml_fraud_classifier.evaluate_models_performance(include_human_adjudicated=True)
    return jsonify({"success": True, "performance": performance}), 200


@ml_fraud_bp.route("/api/versions", methods=["GET"])
@login_required
def api_model_versions():
    """Returns tracked ML model version registry entries."""
    versions = ml_fraud_classifier.get_model_versions()
    return jsonify({"success": True, "versions": versions}), 200


@ml_fraud_bp.route("/api/anomaly-detect", methods=["GET", "POST"])
@login_required
def api_anomaly_detect():
    """Runs Isolation Forest unsupervised anomaly detection on a document or feature vector."""
    if request.method == "POST":
        data = request.get_json(silent=True) or {}
        doc_id = data.get("document_id")
        features = data.get("features")
    else:
        doc_id = request.args.get("doc_id", type=int)
        features = None

    if doc_id:
        doc = MedicalDocument.query.get(doc_id)
        if not doc:
            return jsonify({"success": False, "error": "Document not found"}), 404
        res = ml_fraud_classifier.detect_document_anomaly(document_id=doc_id)
        return jsonify(res), 200

    if features:
        res = ml_fraud_classifier.detect_document_anomaly(features=features)
        return jsonify(res), 200

    return jsonify({"success": False, "error": "Either 'document_id' or 'features' must be provided."}), 400
