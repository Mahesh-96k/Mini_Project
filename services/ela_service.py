import os
import cv2
import math
import numpy as np
from datetime import datetime
import pymupdf

from core.extensions import db
from models.document import MedicalDocument, TamperRecord
from models.ela_forensics import ELAForensicRecord
from models.user import AuditTrailLog


def load_document_image(file_path: str, page_number: int = 0) -> np.ndarray:
    """
    Renders or loads document image from PDF or raster graphic file.
    """
    if not file_path or not os.path.exists(file_path):
        return None

    ext = os.path.splitext(file_path)[1].lower()
    if ext in [".png", ".jpg", ".jpeg", ".bmp", ".tiff"]:
        return cv2.imread(file_path)

    if ext == ".pdf":
        try:
            pdf_doc = pymupdf.open(file_path)
            if page_number < 0 or page_number >= len(pdf_doc):
                page_number = 0
            page = pdf_doc[page_number]
            pix = page.get_pixmap(dpi=150)
            img_data = np.frombuffer(pix.samples, dtype=np.uint8).reshape(pix.height, pix.width, pix.n)
            pdf_doc.close()
            if pix.n == 4:
                return cv2.cvtColor(img_data, cv2.COLOR_RGBA2BGR)
            elif pix.n == 3:
                return cv2.cvtColor(img_data, cv2.COLOR_RGB2BGR)
            elif pix.n == 1:
                return cv2.cvtColor(img_data, cv2.COLOR_GRAY2BGR)
        except Exception:
            return None

    return None


def compute_ela(image: np.ndarray, quality: int = 90, scale: int = 20) -> tuple:
    """
    Computes Error Level Analysis (ELA) by recompressing at a fixed JPEG quality
    and measuring the pixel-level compression artifact difference.
    Returns: (ela_diff_image, mean_error, max_error)
    """
    if image is None:
        return None, 0.0, 0.0

    # 1. Recompress image as JPEG in memory
    encode_param = [int(cv2.IMWRITE_JPEG_QUALITY), quality]
    _, enc_buffer = cv2.imencode(".jpg", image, encode_param)
    resaved = cv2.imdecode(enc_buffer, cv2.IMREAD_COLOR)

    # 2. Compute absolute difference between original and resaved
    diff = cv2.absdiff(image, resaved).astype(np.float32)

    # Calculate raw error metrics
    mean_err = float(np.mean(diff))
    max_err = float(np.max(diff))

    # 3. Amplify differences for human and machine perception
    amplified = np.clip(diff * scale, 0, 255).astype(np.uint8)

    return amplified, round(mean_err, 3), round(max_err, 3)


def detect_splice_boundaries(image: np.ndarray, block_size: int = 32) -> dict:
    """
    Identifies localized compression error rate anomalies across blocks where external
    image patches or text snippets have been spliced onto the document background.
    """
    if image is None:
        return {"detected": False, "anomalous_blocks": 0, "boxes": []}

    # Compute raw JPEG compression delta
    encode_param = [int(cv2.IMWRITE_JPEG_QUALITY), 90]
    _, enc_buffer = cv2.imencode(".jpg", image, encode_param)
    resaved = cv2.imdecode(enc_buffer, cv2.IMREAD_COLOR)
    diff = cv2.absdiff(image, resaved)
    gray_diff = cv2.cvtColor(diff, cv2.COLOR_BGR2GRAY)

    h, w = gray_diff.shape
    boxes = []

    for y in range(0, h - block_size, block_size):
        for x in range(0, w - block_size, block_size):
            tile = gray_diff[y:y + block_size, x:x + block_size]
            mean_b = float(np.mean(tile))
            # Normal authentic documents have block ELA delta < 3.0
            if mean_b >= 4.5:
                boxes.append({"x": x, "y": y, "w": block_size, "h": block_size, "error": round(mean_b, 2)})

    is_detected = len(boxes) >= 4
    return {
        "detected": is_detected,
        "anomalous_blocks": len(boxes),
        "boxes": boxes[:30],
    }


def generate_color_ela_heatmap(ela_diff_image: np.ndarray) -> np.ndarray:
    """
    Renders high-contrast JET color heatmap highlighting high-error spliced zones.
    """
    if ela_diff_image is None:
        return None

    gray_ela = cv2.cvtColor(ela_diff_image, cv2.COLOR_BGR2GRAY) if len(ela_diff_image.shape) == 3 else ela_diff_image
    # Normalize to 0-255 range for maximum visual dynamic range
    norm_ela = cv2.normalize(gray_ela, None, 0, 255, cv2.NORM_MINMAX)
    heatmap = cv2.applyColorMap(norm_ela, cv2.COLORMAP_JET)
    return heatmap


def run_deep_ela_tamper_analysis(document_id: int) -> dict:
    """
    Performs full Error Level Analysis (ELA) and splice boundary localization on document.
    Persists ELAForensicRecord and registers TamperRecord if suspicious.
    """
    doc = MedicalDocument.query.get(document_id)
    if not doc:
        return {"error": "Document not found"}

    img = load_document_image(doc.file_path, page_number=0)
    if img is None:
        rec = ELAForensicRecord(
            document_id=document_id,
            mean_error_level=0.0,
            max_error_level=0.0,
            anomaly_score=0.0,
            is_tampered=False,
            tampered_regions_count=0,
            analyzed_at=datetime.utcnow(),
        )
        db.session.add(rec)
        db.session.commit()
        return {"success": True, "analysis": rec.to_dict()}

    # 1. Compute ELA
    ela_amplified, mean_err, max_err = compute_ela(img, quality=90, scale=20)

    # 2. Detect Splice Boundaries
    splice_res = detect_splice_boundaries(img)

    # 3. Anomaly Scoring
    # Evaluate localized block divergence and peak compression loss
    base_score = min(30.0, max_err * 0.8)
    anomaly_score = min(100.0, round(base_score + (splice_res["anomalous_blocks"] * 4.5), 2))
    is_tampered = anomaly_score >= 45.0 or (splice_res["detected"] and max_err >= 50.0)

    # 4. Generate Heatmap & Save Image
    heatmap = generate_color_ela_heatmap(ela_amplified)
    base_dir = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    rel_heatmap_path = f"ela_heatmaps/ela_doc_{document_id}.png"
    abs_heatmap_path = os.path.join(base_dir, "static", rel_heatmap_path)
    os.makedirs(os.path.dirname(abs_heatmap_path), exist_ok=True)
    cv2.imwrite(abs_heatmap_path, heatmap)

    # 5. Persist or Update DB Record
    rec = ELAForensicRecord.query.filter_by(document_id=document_id).first()
    if not rec:
        rec = ELAForensicRecord(
            document_id=document_id,
            mean_error_level=mean_err,
            max_error_level=max_err,
            anomaly_score=anomaly_score,
            is_tampered=is_tampered,
            tampered_regions_count=splice_res["anomalous_blocks"],
            heatmap_path=rel_heatmap_path,
            analyzed_at=datetime.utcnow(),
        )
        db.session.add(rec)
    else:
        rec.mean_error_level = mean_err
        rec.max_error_level = max_err
        rec.anomaly_score = anomaly_score
        rec.is_tampered = is_tampered
        rec.tampered_regions_count = splice_res["anomalous_blocks"]
        rec.heatmap_path = rel_heatmap_path
        rec.analyzed_at = datetime.utcnow()

    # If tampered, create TamperRecord entry for reviewer escalation
    if is_tampered:
        tamper_rec = TamperRecord.query.filter_by(document_id=document_id, detection_type="image_ela").first()
        if not tamper_rec:
            tamper_rec = TamperRecord(
                document_id=document_id,
                detection_type="image_ela",
                severity="high" if anomaly_score >= 65.0 else "medium",
                confidence_score=min(1.0, anomaly_score / 100.0),
                evidence_description=f"Error Level Analysis (ELA) detected compression rate anomaly ({anomaly_score:.1f}/100) with {splice_res['anomalous_blocks']} spliced gradient boundary blocks.",
                page_number=1,
                analysis_status="flagged",
                detected_at=datetime.utcnow(),
            )
            db.session.add(tamper_rec)

    # Audit Trail Logging
    audit = AuditTrailLog(
        user_id=doc.uploader_id,
        action_type="ELA_TAMPER_ANALYSIS",
        ip_address="127.0.0.1",
        details=f"Document #{document_id} ELA scan: Score {anomaly_score:.1f}, Tampered: {is_tampered}.",
    )
    db.session.add(audit)
    db.session.commit()

    return {
        "success": True,
        "document_id": document_id,
        "analysis": rec.to_dict(),
        "splice_details": splice_res,
    }
