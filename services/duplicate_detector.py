import os
import io
import logging
from typing import Optional, List, Dict, Any

from PIL import Image
import pymupdf
import imagehash
from sklearn.feature_extraction.text import TfidfVectorizer
from sklearn.metrics.pairwise import cosine_similarity

from core.extensions import db
from models.document import MedicalDocument, DuplicateRecord, ExtractedField

logger = logging.getLogger("meditrust.duplicate")


def compute_document_phash(file_path: str) -> Optional[str]:
    """
    Computes a 64-bit perceptual image hash (16 hex chars) for a document.
    - For PDF: renders page 1 to a 150 DPI image using PyMuPDF.
    - For PNG/JPG/JPEG: opens the image directly using PIL.
    Returns 16-character hex string or None if unreadable.
    """
    if not file_path or not os.path.exists(file_path):
        logger.warning(f"File not found for pHash computation: {file_path}")
        return None

    try:
        ext = os.path.splitext(file_path)[1].lower()
        if ext == ".pdf":
            doc = pymupdf.open(file_path)
            if len(doc) == 0:
                doc.close()
                return None
            page = doc.load_page(0)
            pix = page.get_pixmap(dpi=150)
            img = Image.open(io.BytesIO(pix.tobytes("png")))
            ph = imagehash.phash(img)
            doc.close()
            return str(ph)
        else:
            with Image.open(file_path) as img:
                ph = imagehash.phash(img)
                return str(ph)
    except Exception as exc:
        logger.exception(f"Failed to compute perceptual hash for {file_path}: {exc}")
        return None


def run_exact_hash_check(target_doc: MedicalDocument) -> List[Dict[str, Any]]:
    """
    Identifies exact duplicate documents matching the target document's SHA-256 hash.
    Flags cross-patient collisions as high fraud indicators.
    """
    if not target_doc.sha256_hash:
        return []

    matches = MedicalDocument.query.filter(
        MedicalDocument.sha256_hash == target_doc.sha256_hash,
        MedicalDocument.document_id != target_doc.document_id,
    ).all()

    results = []
    for cand in matches:
        is_cross = (target_doc.patient_id != cand.patient_id)
        evidence = (
            f"Identical cryptographic SHA-256 hash collision ({target_doc.sha256_hash[:16]}...) "
            f"with Document #{cand.document_id} ('{cand.original_filename}'). Exact byte-for-byte duplicate."
        )
        if is_cross:
            evidence += f" [CRITICAL: Cross-patient submission detected! Patient #{target_doc.patient_id} vs Patient #{cand.patient_id}]"

        results.append({
            "document_id": target_doc.document_id,
            "matched_document_id": cand.document_id,
            "match_type": "exact_sha256",
            "similarity_percentage": 100.0,
            "is_cross_patient_duplicate": is_cross,
            "evidence_text": evidence,
        })
    return results


def run_phash_check(target_doc: MedicalDocument, max_hamming_distance: int = 10) -> List[Dict[str, Any]]:
    """
    Identifies visually near-identical documents by comparing pHash Hamming distance.
    Hamming distance <= 10 bits out of 64 corresponds to >= 84.4% visual similarity.
    """
    if not target_doc.phash:
        return []

    try:
        target_h = imagehash.hex_to_hash(target_doc.phash)
    except Exception:
        return []

    candidates = MedicalDocument.query.filter(
        MedicalDocument.phash.isnot(None),
        MedicalDocument.document_id != target_doc.document_id,
    ).all()

    results = []
    for cand in candidates:
        try:
            cand_h = imagehash.hex_to_hash(cand.phash)
            distance = target_h - cand_h
            if distance <= max_hamming_distance:
                sim_pct = max(0.0, round((1.0 - (distance / 64.0)) * 100.0, 1))
                is_cross = (target_doc.patient_id != cand.patient_id)
                evidence = (
                    f"Perceptual Image Hash (pHash) Hamming distance {distance}/64 bits "
                    f"({sim_pct}% visual similarity) with Document #{cand.document_id} ('{cand.original_filename}'). "
                    f"Visual layout, margins, and report structure are near-identical."
                )
                if is_cross:
                    evidence += f" [CRITICAL: Cross-patient submission detected! Patient #{target_doc.patient_id} vs Patient #{cand.patient_id}]"

                results.append({
                    "document_id": target_doc.document_id,
                    "matched_document_id": cand.document_id,
                    "match_type": "perceptual_image_hash",
                    "similarity_percentage": sim_pct,
                    "is_cross_patient_duplicate": is_cross,
                    "evidence_text": evidence,
                })
        except Exception as e:
            logger.warning(f"Failed to compare pHash with Doc #{cand.document_id}: {e}")
            continue

    return results


def run_text_similarity_check(target_doc: MedicalDocument, similarity_threshold: float = 0.80) -> List[Dict[str, Any]]:
    """
    Compares extracted OCR text using TF-IDF Vectorization and Cosine Similarity.
    Flags textual identity >= similarity_threshold (default 80.0%).
    """
    target_text = (target_doc.extracted_text_raw or "").strip()
    if len(target_text) < 15:
        return []

    candidates = MedicalDocument.query.filter(
        MedicalDocument.extracted_text_raw.isnot(None),
        MedicalDocument.document_id != target_doc.document_id,
    ).all()

    valid_candidates = [
        c for c in candidates
        if c.extracted_text_raw and len(c.extracted_text_raw.strip()) >= 15
    ]
    if not valid_candidates:
        return []

    try:
        corpus = [target_text] + [c.extracted_text_raw.strip() for c in valid_candidates]
        vectorizer = TfidfVectorizer(stop_words="english", min_df=1, lowercase=True)
        tfidf_matrix = vectorizer.fit_transform(corpus)

        # target_doc is at index 0, candidates are at index 1..len(valid_candidates)
        similarities = cosine_similarity(tfidf_matrix[0:1], tfidf_matrix[1:])[0]

        results = []
        for idx, cand in enumerate(valid_candidates):
            sim_score = float(similarities[idx])
            if sim_score >= similarity_threshold:
                sim_pct = round(sim_score * 100.0, 1)
                is_cross = (target_doc.patient_id != cand.patient_id)
                evidence = (
                    f"TF-IDF textual cosine similarity of {sim_pct}% with Document #{cand.document_id} "
                    f"('{cand.original_filename}'). Substantial clinical findings, test listings, or diagnostic narratives match."
                )
                if is_cross:
                    evidence += f" [CRITICAL: Cross-patient submission detected! Patient #{target_doc.patient_id} vs Patient #{cand.patient_id}]"

                results.append({
                    "document_id": target_doc.document_id,
                    "matched_document_id": cand.document_id,
                    "match_type": "text_cosine_similarity",
                    "similarity_percentage": sim_pct,
                    "is_cross_patient_duplicate": is_cross,
                    "evidence_text": evidence,
                })
        return results

    except Exception as exc:
        logger.exception(f"Error executing TF-IDF text similarity for Doc #{target_doc.document_id}: {exc}")
        return []


def _get_doc_field_value(doc_id: int, field_name: str) -> Optional[str]:
    """Returns active display value of a specific ExtractedField on a document."""
    field = ExtractedField.query.filter_by(document_id=doc_id, field_name=field_name).first()
    if not field:
        return None
    val = field.display_value
    return val.strip() if (val and val != "N/A") else None


def run_report_number_duplicate_check(target_doc: MedicalDocument) -> List[Dict[str, Any]]:
    """
    Detects duplicate medical reports sharing an identical report / accession number
    across different uploaded files.
    """
    rno = _get_doc_field_value(target_doc.document_id, "report_no") or (target_doc.report_number or "").strip()
    if not rno or len(rno) < 3:
        return []

    rno_norm = rno.strip().lower()
    field_matches = (
        ExtractedField.query.filter(
            ExtractedField.field_name == "report_no",
            ExtractedField.document_id != target_doc.document_id,
        ).all()
    )
    doc_matches = (
        MedicalDocument.query.filter(
            MedicalDocument.document_id != target_doc.document_id,
            MedicalDocument.report_number.isnot(None),
        ).all()
    )

    matched_doc_ids = set()
    for fm in field_matches:
        val = (fm.display_value or "").strip().lower()
        if val and val != "n/a" and val == rno_norm:
            matched_doc_ids.add(fm.document_id)
    for dm in doc_matches:
        if (dm.report_number or "").strip().lower() == rno_norm:
            matched_doc_ids.add(dm.document_id)

    results = []
    for cand_id in sorted(matched_doc_ids):
        cand = MedicalDocument.query.get(cand_id)
        if not cand:
            continue
        is_cross = (target_doc.patient_id != cand.patient_id)
        evidence = (
            f"Duplicate Report Number collision ('{rno}') matching Document #{cand.document_id} "
            f"('{cand.original_filename}')."
        )
        if is_cross:
            evidence += f" [CRITICAL: Cross-patient report number reuse! Patient #{target_doc.patient_id} vs Patient #{cand.patient_id}]"
        results.append({
            "document_id": target_doc.document_id,
            "matched_document_id": cand.document_id,
            "match_type": "duplicate_report_number",
            "similarity_percentage": 100.0,
            "is_cross_patient_duplicate": is_cross,
            "evidence_text": evidence,
        })
    return results


def run_patient_duplicate_check(target_doc: MedicalDocument) -> List[Dict[str, Any]]:
    """
    Patient-based duplicate detection:
    - Same-patient re-uploads of identical document_type & report_date.
    - Cross-account identity collisions where extracted patient_name + report_date (or UHID) match.
    """
    target_date = _get_doc_field_value(target_doc.document_id, "report_date")
    target_pname = (_get_doc_field_value(target_doc.document_id, "patient_name") or "").lower().strip()
    target_pid = (_get_doc_field_value(target_doc.document_id, "patient_id") or "").lower().strip()

    if not target_date and not target_pid:
        return []

    candidates = MedicalDocument.query.filter(
        MedicalDocument.document_id != target_doc.document_id,
    ).all()

    results = []
    for cand in candidates:
        cand_date = _get_doc_field_value(cand.document_id, "report_date")
        cand_pname = (_get_doc_field_value(cand.document_id, "patient_name") or "").lower().strip()
        cand_pid = (_get_doc_field_value(cand.document_id, "patient_id") or "").lower().strip()

        same_patient_record = (target_doc.patient_id == cand.patient_id)
        same_doc_type = (target_doc.document_type == cand.document_type)
        same_date = bool(target_date and cand_date and target_date == cand_date)
        same_extracted_patient = bool(
            (target_pid and cand_pid and target_pid == cand_pid)
            or (target_pname and cand_pname and target_pname == cand_pname)
        )

        if same_patient_record and same_doc_type and same_date:
            results.append({
                "document_id": target_doc.document_id,
                "matched_document_id": cand.document_id,
                "match_type": "patient_duplicate",
                "similarity_percentage": 90.0,
                "is_cross_patient_duplicate": False,
                "evidence_text": (
                    f"Patient-based duplicate detected: Patient #{target_doc.patient_id} already submitted a "
                    f"'{target_doc.document_type}' dated '{target_date}' (Document #{cand.document_id}: '{cand.original_filename}')."
                ),
            })
        elif (not same_patient_record) and same_extracted_patient and same_date:
            results.append({
                "document_id": target_doc.document_id,
                "matched_document_id": cand.document_id,
                "match_type": "patient_duplicate",
                "similarity_percentage": 92.0,
                "is_cross_patient_duplicate": True,
                "evidence_text": (
                    f"Cross-account patient identity duplicate: Extracted patient identity "
                    f"('{target_pname or target_pid}') & date '{target_date}' match Document #{cand.document_id} "
                    f"under Patient #{cand.patient_id}."
                ),
            })
    return results


def run_near_duplicate_check(
    target_doc: MedicalDocument,
    already_matched_ids: set = None,
    phash_near_dist: int = 14,
    text_near_min: float = 0.65,
    text_near_max: float = 0.80,
) -> List[Dict[str, Any]]:
    """
    Identifies near-duplicate medical reports that fall slightly below strict exact/cosine thresholds
    (e.g., cropped/re-scanned copies with pHash Hamming distance 11-14 or 65%-79% text similarity).
    """
    excluded = set(already_matched_ids or set())
    excluded.add(target_doc.document_id)
    results = []

    # 1. Near-duplicate pHash (distance 11..14)
    if target_doc.phash:
        try:
            target_h = imagehash.hex_to_hash(target_doc.phash)
            for cand in MedicalDocument.query.filter(MedicalDocument.phash.isnot(None)).all():
                if cand.document_id in excluded:
                    continue
                try:
                    dist = target_h - imagehash.hex_to_hash(cand.phash)
                    if 10 < dist <= phash_near_dist:
                        sim_pct = max(0.0, round((1.0 - (dist / 64.0)) * 100.0, 1))
                        is_cross = (target_doc.patient_id != cand.patient_id)
                        results.append({
                            "document_id": target_doc.document_id,
                            "matched_document_id": cand.document_id,
                            "match_type": "near_duplicate_similarity",
                            "similarity_percentage": sim_pct,
                            "is_cross_patient_duplicate": is_cross,
                            "evidence_text": (
                                f"Near-duplicate visual layout detected (pHash distance {dist}/64 bits, {sim_pct}% similarity) "
                                f"with Document #{cand.document_id} ('{cand.original_filename}')."
                            ),
                        })
                        excluded.add(cand.document_id)
                except Exception:
                    continue
        except Exception:
            pass

    # 2. Near-duplicate TF-IDF text (65% .. <80%)
    target_text = (target_doc.extracted_text_raw or "").strip()
    if len(target_text) >= 15:
        cands = [
            c for c in MedicalDocument.query.filter(MedicalDocument.extracted_text_raw.isnot(None)).all()
            if c.document_id not in excluded and c.extracted_text_raw and len(c.extracted_text_raw.strip()) >= 15
        ]
        if cands:
            try:
                corpus = [target_text] + [c.extracted_text_raw.strip() for c in cands]
                vec = TfidfVectorizer(stop_words="english", min_df=1, lowercase=True)
                mat = vec.fit_transform(corpus)
                sims = cosine_similarity(mat[0:1], mat[1:])[0]
                for idx, cand in enumerate(cands):
                    s = float(sims[idx])
                    if text_near_min <= s < text_near_max:
                        sim_pct = round(s * 100.0, 1)
                        is_cross = (target_doc.patient_id != cand.patient_id)
                        results.append({
                            "document_id": target_doc.document_id,
                            "matched_document_id": cand.document_id,
                            "match_type": "near_duplicate_similarity",
                            "similarity_percentage": sim_pct,
                            "is_cross_patient_duplicate": is_cross,
                            "evidence_text": (
                                f"Near-duplicate text similarity ({sim_pct}%) with Document #{cand.document_id} "
                                f"('{cand.original_filename}'). Likely edited or re-generated variant."
                            ),
                        })
            except Exception:
                pass

    return results


def detect_duplicate_insurance_documents(patient_id: Optional[int] = None) -> List[Dict[str, Any]]:
    """
    Detects duplicate insurance documents (bills or discharge summaries) reused directly
    across multiple claims or linked via SHA-256 / pHash / text / report_no DuplicateRecords.
    """
    alerts = []
    try:
        from models.insurance import InsuranceClaim
        claims = InsuranceClaim.query.order_by(InsuranceClaim.claim_id.asc()).all()
    except Exception:
        return []

    # Build map of doc_id -> claims referencing it
    doc_claims_map = {}
    for c in claims:
        for role_label, doc_id in (("Bill / Invoice", c.bill_document_id), ("Discharge Summary", c.discharge_document_id)):
            if doc_id:
                doc_claims_map.setdefault(doc_id, []).append((c, role_label))

    # 1. Same exact MedicalDocument attached to multiple claims
    seen_pairs = set()
    for doc_id, entries in doc_claims_map.items():
        if len(entries) > 1:
            base_claim, base_role = entries[0]
            for other_claim, other_role in entries[1:]:
                if patient_id and base_claim.patient_id != patient_id and other_claim.patient_id != patient_id:
                    continue
                pair_key = (min(base_claim.claim_id, other_claim.claim_id), max(base_claim.claim_id, other_claim.claim_id), doc_id)
                if pair_key in seen_pairs:
                    continue
                seen_pairs.add(pair_key)
                doc_obj = MedicalDocument.query.get(doc_id)
                alerts.append({
                    "alert_type": "exact_insurance_document_reuse",
                    "document_id": doc_id,
                    "matched_document_id": doc_id,
                    "document_name": doc_obj.original_filename if doc_obj else f"Doc #{doc_id}",
                    "claim_a": base_claim.claim_number,
                    "claim_b": other_claim.claim_number,
                    "claim_a_id": base_claim.claim_id,
                    "claim_b_id": other_claim.claim_id,
                    "role": base_role,
                    "similarity_percentage": 100.0,
                    "is_cross_patient": (base_claim.patient_id != other_claim.patient_id),
                    "evidence": f"{base_role} Document #{doc_id} reused across Claims {base_claim.claim_number} and {other_claim.claim_number}.",
                })

    # 2. Separate documents attached to separate claims that are DuplicateRecord matches
    dup_rows = DuplicateRecord.query.all()
    for d in dup_rows:
        if d.document_id in doc_claims_map and d.matched_document_id in doc_claims_map:
            for c1, r1 in doc_claims_map[d.document_id]:
                for c2, r2 in doc_claims_map[d.matched_document_id]:
                    if c1.claim_id == c2.claim_id:
                        continue
                    if patient_id and c1.patient_id != patient_id and c2.patient_id != patient_id:
                        continue
                    pair_key = (min(c1.claim_id, c2.claim_id), max(c1.claim_id, c2.claim_id), min(d.document_id, d.matched_document_id))
                    if pair_key in seen_pairs:
                        continue
                    seen_pairs.add(pair_key)
                    alerts.append({
                        "alert_type": f"matched_insurance_document_{d.match_type}",
                        "document_id": d.document_id,
                        "matched_document_id": d.matched_document_id,
                        "document_name": d.document.original_filename if d.document else f"Doc #{d.document_id}",
                        "claim_a": c1.claim_number,
                        "claim_b": c2.claim_number,
                        "claim_a_id": c1.claim_id,
                        "claim_b_id": c2.claim_id,
                        "role": r1,
                        "similarity_percentage": d.similarity_percentage,
                        "is_cross_patient": (c1.patient_id != c2.patient_id),
                        "evidence": (
                            f"Supporting {r1} Doc #{d.document_id} (Claim {c1.claim_number}) matches Doc #{d.matched_document_id} "
                            f"(Claim {c2.claim_number}) via {d.match_type} ({d.similarity_percentage}%)."
                        ),
                    })
    return alerts


def detect_duplicate_insurance_claims(patient_id: Optional[int] = None) -> List[Dict[str, Any]]:
    """
    Detects duplicate insurance claims based on:
    - Identical policy_number + claimed_amount within 60 days
    - Identical patient_id + insurer_name + claimed_amount within 60 days
    - Shared supporting bill/discharge document
    """
    try:
        from models.insurance import InsuranceClaim
        claims = InsuranceClaim.query.order_by(InsuranceClaim.claim_id.asc()).all()
    except Exception:
        return []

    alerts = []
    seen_pairs = set()
    for i in range(len(claims)):
        for j in range(i + 1, len(claims)):
            c1, c2 = claims[i], claims[j]
            if patient_id and c1.patient_id != patient_id and c2.patient_id != patient_id:
                continue

            reasons = []
            days_apart = abs((c2.submitted_at - c1.submitted_at).days) if (c1.submitted_at and c2.submitted_at) else 0
            same_amt = abs((c1.claimed_amount or 0.0) - (c2.claimed_amount or 0.0)) < 0.01

            if c1.policy_number == c2.policy_number and same_amt and days_apart <= 60:
                reasons.append(f"Identical policy '{c1.policy_number}' and claimed amount ₹{c1.claimed_amount:,.2f} within {days_apart} day(s)")
            if c1.patient_id == c2.patient_id and c1.insurer_name == c2.insurer_name and same_amt and days_apart <= 60:
                reasons.append(f"Same patient & insurer '{c1.insurer_name}' with identical amount ₹{c1.claimed_amount:,.2f}")
            if c1.bill_document_id and c1.bill_document_id == c2.bill_document_id:
                reasons.append(f"Shared billing document #{c1.bill_document_id}")
            if c1.discharge_document_id and c1.discharge_document_id == c2.discharge_document_id:
                reasons.append(f"Shared discharge document #{c1.discharge_document_id}")

            if reasons:
                pair_key = (c1.claim_id, c2.claim_id)
                if pair_key not in seen_pairs:
                    seen_pairs.add(pair_key)
                    alerts.append({
                        "claim_a_id": c1.claim_id,
                        "claim_b_id": c2.claim_id,
                        "claim_a": c1.claim_number,
                        "claim_b": c2.claim_number,
                        "policy_number": c1.policy_number,
                        "claimed_amount": c1.claimed_amount,
                        "is_cross_patient": (c1.patient_id != c2.patient_id),
                        "reasons": reasons,
                        "evidence": " | ".join(reasons),
                    })
    return alerts


def run_multi_modal_duplicate_scan(target_doc_id: int, phash_max_dist: int = 10, text_threshold: float = 0.80) -> List[DuplicateRecord]:
    """
    Executes the full multi-modal duplicate detection pipeline:
    1. Exact SHA-256 Hash Matching
    2. Perceptual Image Hashing (pHash)
    3. TF-IDF Text Cosine Similarity
    4. Duplicate Report Number Matching
    5. Patient-Based Duplicate Detection
    6. Near-Duplicate Similarity Identification
    Saves or updates DuplicateRecord rows in the database, preventing duplicate rows.
    Returns the list of DuplicateRecord models.
    """
    target_doc = MedicalDocument.query.get(target_doc_id)
    if not target_doc:
        raise ValueError(f"Document #{target_doc_id} not found.")

    # Ensure pHash is populated if missing
    if not target_doc.phash and target_doc.file_path and os.path.exists(target_doc.file_path):
        target_doc.phash = compute_document_phash(target_doc.file_path)
        db.session.commit()

    all_matches = []
    # 1. Exact SHA-256
    all_matches.extend(run_exact_hash_check(target_doc))
    # 2. pHash
    all_matches.extend(run_phash_check(target_doc, max_hamming_distance=phash_max_dist))
    # 3. Text Cosine Similarity
    all_matches.extend(run_text_similarity_check(target_doc, similarity_threshold=text_threshold))
    # 4. Report Number Collision
    all_matches.extend(run_report_number_duplicate_check(target_doc))
    # 5. Patient-Based Duplicate Detection
    all_matches.extend(run_patient_duplicate_check(target_doc))
    # 6. Near-Duplicate Identification (for docs not already matched above)
    strong_matched_ids = {m["matched_document_id"] for m in all_matches}
    all_matches.extend(run_near_duplicate_check(target_doc, already_matched_ids=strong_matched_ids))

    saved_records = []
    for match in all_matches:
        rec = DuplicateRecord.query.filter_by(
            document_id=match["document_id"],
            matched_document_id=match["matched_document_id"],
            match_type=match["match_type"],
        ).first()

        if rec:
            rec.similarity_percentage = match["similarity_percentage"]
            rec.is_cross_patient_duplicate = match["is_cross_patient_duplicate"]
            rec.evidence_text = match["evidence_text"]
        else:
            rec = DuplicateRecord(
                document_id=match["document_id"],
                matched_document_id=match["matched_document_id"],
                match_type=match["match_type"],
                similarity_percentage=match["similarity_percentage"],
                is_cross_patient_duplicate=match["is_cross_patient_duplicate"],
                evidence_text=match["evidence_text"],
                status="flagged",
            )
            db.session.add(rec)
        saved_records.append(rec)

    db.session.commit()
    return saved_records


def recalculate_all_duplicates(phash_max_dist: int = 10, text_threshold: float = 0.80) -> Dict[str, Any]:
    """
    Utility function to run multi-modal duplicate scan across all documents.
    """
    docs = MedicalDocument.query.order_by(MedicalDocument.document_id.asc()).all()
    total_docs = len(docs)
    total_matches = 0
    cross_patient_matches = 0

    for doc in docs:
        matches = run_multi_modal_duplicate_scan(doc.document_id, phash_max_dist, text_threshold)
        total_matches += len(matches)
        cross_patient_matches += sum(1 for m in matches if m.is_cross_patient_duplicate)

    return {
        "total_documents_scanned": total_docs,
        "total_duplicate_flags": total_matches,
        "cross_patient_flags": cross_patient_matches,
    }
