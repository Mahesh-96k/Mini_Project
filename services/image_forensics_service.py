"""
Advanced Image Forensics Service
Implements:
1. Copy-Move Forgery Detection (ORB Feature Descriptors & Spatial Clustering)
2. Noise Variance Inconsistency (Laplacian & Median Residual Sensor Analysis)
3. Resampling & Periodic Interpolation Artifact Detection
4. Multi-Channel Forensic Heatmap Visualization & Localization
"""

import os
import json
import math
from datetime import datetime
import cv2
import numpy as np
import pymupdf

from flask import current_app
from core.extensions import db
from models.document import MedicalDocument, TamperRecord
from models.image_forensics import ForensicImageAnalysis


def load_document_page_image(file_path: str, page_number: int = 0) -> np.ndarray:
    """Loads a document page as a BGR OpenCV image."""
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


def detect_copy_move_forgery(image: np.ndarray, min_spatial_distance: float = 90.0) -> dict:
    """
    Detects cloned / copy-pasted regions (e.g. duplicated lab stamps, forged signatures,
    or cloned test numbers) within the document page using ORB keypoint matching.
    """
    if image is None:
        return {"detected": False, "match_count": 0, "pairs": [], "bounding_boxes": []}

    gray = cv2.cvtColor(image, cv2.COLOR_BGR2GRAY) if len(image.shape) == 3 else image

    # ORB Feature Detection
    orb = cv2.ORB_create(nfeatures=1500, fastThreshold=15)
    keypoints, descriptors = orb.detectAndCompute(gray, None)

    if descriptors is None or len(descriptors) < 10:
        return {"detected": False, "match_count": 0, "pairs": [], "bounding_boxes": []}

    # Match descriptors against themselves using Hamming distance
    bf = cv2.BFMatcher(cv2.NORM_HAMMING)
    # k=4 to allow self-match at index 0 and look at subsequent close matches
    knn_matches = bf.knnMatch(descriptors, descriptors, k=min(4, len(descriptors)))

    cloned_pairs = []
    seen_pairs = set()

    for match_group in knn_matches:
        if len(match_group) < 2:
            continue

        # Skip self-match (queryIdx == trainIdx)
        valid_candidates = [m for m in match_group if m.queryIdx != m.trainIdx]
        if not valid_candidates:
            continue

        best_m = valid_candidates[0]
        # Lowe's ratio test if second candidate available
        if len(valid_candidates) >= 2:
            if best_m.distance > 0.75 * valid_candidates[1].distance:
                continue

        idx1 = best_m.queryIdx
        idx2 = best_m.trainIdx

        pair_key = tuple(sorted([idx1, idx2]))
        if pair_key in seen_pairs:
            continue
        seen_pairs.add(pair_key)

        pt1 = keypoints[idx1].pt
        pt2 = keypoints[idx2].pt

        # Enforce spatial separation to ignore adjacent micro-textures
        spatial_dist = math.hypot(pt1[0] - pt2[0], pt1[1] - pt2[1])
        if spatial_dist >= min_spatial_distance:
            cloned_pairs.append({
                "pt1": [round(pt1[0]), round(pt1[1])],
                "pt2": [round(pt2[0]), round(pt2[1])],
                "distance": round(best_m.distance, 2),
                "spatial_distance": round(spatial_dist, 1),
            })

    # Shift-vector consensus clustering:
    # A true copy-move forgery involves multiple keypoints sharing the same translation vector (dx, dy).
    vector_clusters = {}
    cluster_radius = 25.0  # pixels in vector space

    for pair in cloned_pairs:
        dx = pair["pt2"][0] - pair["pt1"][0]
        dy = pair["pt2"][1] - pair["pt1"][1]

        # Canonicalize vector direction so (dx, dy) and (-dx, -dy) group together
        if dx < 0 or (dx == 0 and dy < 0):
            dx, dy = -dx, -dy

        matched_cluster = None
        for key in vector_clusters:
            cx, cy = key
            if math.hypot(dx - cx, dy - cy) <= cluster_radius:
                matched_cluster = key
                break

        if matched_cluster:
            vector_clusters[matched_cluster].append(pair)
        else:
            vector_clusters[(dx, dy)] = [pair]

    # Find the largest cluster sharing the same translation vector
    largest_cluster = []
    if vector_clusters:
        largest_cluster = max(vector_clusters.values(), key=len)

    # True copy-move forgery confirmed if 8+ keypoints share the exact same spatial translation vector
    is_detected = len(largest_cluster) >= 8
    bounding_boxes = []

    if is_detected:
        pts1 = np.array([p["pt1"] for p in largest_cluster])
        pts2 = np.array([p["pt2"] for p in largest_cluster])

        for pts in [pts1, pts2]:
            x_min, y_min = np.min(pts, axis=0) - 15
            x_max, y_max = np.max(pts, axis=0) + 15
            x_min = max(0, int(x_min))
            y_min = max(0, int(y_min))
            w = int(x_max - x_min)
            h = int(y_max - y_min)
            bounding_boxes.append({"x": x_min, "y": y_min, "w": w, "h": h, "type": "copy_move_cluster"})

    return {
        "detected": is_detected,
        "match_count": len(largest_cluster) if is_detected else len(cloned_pairs),
        "pairs": largest_cluster if is_detected else cloned_pairs[:50],
        "bounding_boxes": bounding_boxes,
    }


def detect_noise_variance_inconsistency(image: np.ndarray, block_size: int = 32) -> dict:
    """
    Analyzes high-pass sensor noise residuals across sliding window blocks.
    Identifies spliced digital text which lacks scanner PRNU / grain.
    """
    if image is None:
        return {"score": 0.0, "detected": False, "anomalous_blocks": 0, "details": {}}

    gray = cv2.cvtColor(image, cv2.COLOR_BGR2GRAY) if len(image.shape) == 3 else image
    h, w = gray.shape

    # High-pass Median Filter Residual (MFR)
    med = cv2.medianBlur(gray, 3)
    residual = cv2.absdiff(gray, med).astype(np.float32)

    block_variances = []
    blocks_info = []

    for y in range(0, h - block_size, block_size):
        for x in range(0, w - block_size, block_size):
            tile = residual[y:y + block_size, x:x + block_size]
            var = float(np.var(tile))
            # Ignore completely blank white margins (near 0 pixel intensity variation)
            orig_tile = gray[y:y + block_size, x:x + block_size]
            if np.mean(orig_tile) < 252:  # has some printing/content
                block_variances.append(var)
                blocks_info.append({"x": x, "y": y, "var": var})

    if len(block_variances) < 10:
        return {"score": 0.0, "detected": False, "anomalous_blocks": 0, "details": {}}

    median_var = float(np.median(block_variances))
    mad = float(np.median(np.abs(np.array(block_variances) - median_var))) or 1.0

    # Anomalous blocks: noise variance diverging significantly from scanner baseline
    anomalous_blocks = []
    for b in blocks_info:
        z = abs(b["var"] - median_var) / (1.4826 * mad)
        if z >= 3.0:
            anomalous_blocks.append({
                "x": b["x"],
                "y": b["y"],
                "w": block_size,
                "h": block_size,
                "z_score": round(z, 2),
            })

    anomaly_ratio = len(anomalous_blocks) / max(len(blocks_info), 1)
    noise_score = min(100.0, anomaly_ratio * 400.0)
    is_detected = noise_score >= 25.0

    return {
        "score": round(noise_score, 2),
        "detected": is_detected,
        "anomalous_blocks": len(anomalous_blocks),
        "median_variance": round(median_var, 3),
        "anomalies": anomalous_blocks[:30],
    }


def detect_resampling_artifacts(image: np.ndarray) -> dict:
    """
    Detects periodic interpolation artifacts caused by scaling, rotating,
    or warping digitally spliced image fragments.
    """
    if image is None:
        return {"detected": False, "score": 0.0}

    gray = cv2.cvtColor(image, cv2.COLOR_BGR2GRAY) if len(image.shape) == 3 else image
    # Second derivative along x-axis
    kernel = np.array([[1, -2, 1]], dtype=np.float32)
    d2 = cv2.filter2D(gray.astype(np.float32), -1, kernel)

    # Frequency analysis of derivative variance
    col_vars = np.var(d2, axis=0)
    if len(col_vars) < 64:
        return {"detected": False, "score": 0.0}

    fft_vals = np.abs(np.fft.rfft(col_vars - np.mean(col_vars)))
    # Exclude DC component and low-frequency macro page layout (first 15 bins)
    if len(fft_vals) > 20:
        high_freq = fft_vals[15:]
        peak_ratio = float(np.max(high_freq) / (np.mean(high_freq) + 1e-6))
        detected = peak_ratio > 6.0
        score = min(100.0, max(0.0, (peak_ratio - 3.0) * 15.0)) if detected else 0.0
        return {"detected": detected, "score": round(score, 2), "peak_ratio": round(peak_ratio, 2)}

    return {"detected": False, "score": 0.0, "peak_ratio": 0.0}


def generate_forensic_heatmap_overlay(image: np.ndarray, copy_move: dict, noise: dict, output_abs_path: str):
    """
    Renders an annotated forensic localization heatmap highlighting spliced and cloned regions.
    """
    if image is None:
        return

    overlay = image.copy()

    # 1. Draw Noise Inconsistency Highlight Boxes
    for b in noise.get("anomalies", []):
        x, y, w, h = b["x"], b["y"], b["w"], b["h"]
        cv2.rectangle(overlay, (x, y), (x + w, y + h), (0, 0, 255), -1)  # Red fill

    # Alpha blend overlay for noise regions
    cv2.addWeighted(overlay, 0.35, image, 0.65, 0, image)

    # 2. Draw Copy-Move Matching Vectors
    for pair in copy_move.get("pairs", [])[:30]:
        pt1 = tuple(pair["pt1"])
        pt2 = tuple(pair["pt2"])
        # Draw vector connecting cloned points
        cv2.line(image, pt1, pt2, (255, 255, 0), 2)  # Cyan line
        cv2.circle(image, pt1, 4, (0, 255, 255), -1)  # Yellow circle
        cv2.circle(image, pt2, 4, (0, 255, 255), -1)

    # 3. Draw Cluster Bounding Boxes
    for box in copy_move.get("bounding_boxes", []):
        cv2.rectangle(image, (box["x"], box["y"]), (box["x"] + box["w"], box["y"] + box["h"]), (0, 165, 255), 2)

    os.makedirs(os.path.dirname(output_abs_path), exist_ok=True)
    cv2.imwrite(output_abs_path, image)


def perform_advanced_image_forensics(document_id: int) -> dict:
    """
    Executes advanced multi-vector digital image forensics for a medical report:
    - Copy-move forgery detection
    - Local noise variance inconsistency
    - Resampling & interpolation artifacts
    - Composite image tampering score & heatmap localization
    """
    doc = MedicalDocument.query.get(document_id)
    if not doc:
        return {"error": "Document not found"}

    img = load_document_page_image(doc.file_path, page_number=0)
    if img is None:
        # Create fallback entry for non-renderable documents
        analysis = ForensicImageAnalysis(
            document_id=document_id,
            copy_move_matches_count=0,
            copy_move_detected=False,
            noise_inconsistency_score=0.0,
            resampling_detected=False,
            composite_image_tamper_score=0.0,
            tamper_risk_level="low",
            analyzed_at=datetime.utcnow(),
        )
        db.session.add(analysis)
        db.session.commit()
        return {"success": True, "analysis": analysis.to_dict()}

    # Run Detection Pipelines
    cm_result = detect_copy_move_forgery(img)
    noise_result = detect_noise_variance_inconsistency(img)
    resampling_result = detect_resampling_artifacts(img)

    # Composite Image Tamper Score (0.0 - 100.0)
    score = 0.0
    if cm_result["detected"]:
        score += min(50.0, 20.0 + (cm_result["match_count"] * 2.0))
    score += noise_result["score"] * 0.40
    if resampling_result["detected"]:
        score += resampling_result["score"] * 0.30

    score = min(100.0, round(score, 2))

    if score >= 65.0:
        level = "critical"
    elif score >= 40.0:
        level = "high"
    elif score >= 20.0:
        level = "medium"
    else:
        level = "low"

    # Save Heatmap Visualization
    heatmap_rel_path = f"forensic_heatmaps/heatmap_doc_{document_id}.png"
    base_dir = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    static_dir = os.path.join(base_dir, "static")
    heatmap_abs_path = os.path.join(static_dir, heatmap_rel_path)

    generate_forensic_heatmap_overlay(img, cm_result, noise_result, heatmap_abs_path)

    # Persist or update record
    analysis = ForensicImageAnalysis.query.filter_by(document_id=document_id).first()
    if not analysis:
        analysis = ForensicImageAnalysis(document_id=document_id)
        db.session.add(analysis)

    analysis.copy_move_matches_count = cm_result["match_count"]
    analysis.copy_move_detected = cm_result["detected"]
    analysis.noise_inconsistency_score = noise_result["score"]
    analysis.resampling_detected = resampling_result["detected"]
    analysis.composite_image_tamper_score = score
    analysis.tamper_risk_level = level
    analysis.forensic_heatmap_relative_path = heatmap_rel_path
    analysis.detected_regions_json = json.dumps(cm_result.get("bounding_boxes", []) + noise_result.get("anomalies", []))
    analysis.analysis_details_json = json.dumps({
        "copy_move": cm_result,
        "noise": noise_result,
        "resampling": resampling_result,
    })
    analysis.analyzed_at = datetime.utcnow()

    # Link with TamperRecord if high/critical
    if level in ["high", "critical"]:
        evidence = []
        if cm_result["detected"]:
            evidence.append(f"Cloned copy-move region detected ({cm_result['match_count']} matching keypoint pairs).")
        if noise_result["detected"]:
            evidence.append(f"Local scanner noise inconsistency detected (Variance Score {noise_result['score']}).")
        if resampling_result["detected"]:
            evidence.append("Resampling/interpolation periodic artifact peak detected.")

        tamper_rec = TamperRecord(
            document_id=document_id,
            detection_type="ADVANCED_IMAGE_FORENSICS",
            severity=level,
            confidence_score=round(score / 100.0, 2),
            evidence_description="; ".join(evidence),
            page_number=1,
            analysis_status="flagged",
            detected_at=datetime.utcnow(),
        )
        db.session.add(tamper_rec)

    db.session.commit()

    return {
        "success": True,
        "document_id": document_id,
        "composite_tamper_score": score,
        "tamper_risk_level": level,
        "copy_move_detected": cm_result["detected"],
        "copy_move_matches": cm_result["match_count"],
        "noise_inconsistency_score": noise_result["score"],
        "resampling_detected": resampling_result["detected"],
        "heatmap_relative_path": heatmap_rel_path,
        "analysis_id": analysis.analysis_id,
    }
