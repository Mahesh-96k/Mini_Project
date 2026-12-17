import os
import io
import re
import json
import hmac
import hashlib
import difflib
import logging
from datetime import datetime, timedelta
from typing import Optional, List, Dict, Any, Tuple

from PIL import Image, ImageChops, ImageEnhance, ImageDraw, ExifTags
import pymupdf

from core.extensions import db
from models.document import (
    MedicalDocument,
    ExtractedField,
    DuplicateRecord,
    TamperRecord,
    FieldCorrectionHistory,
    VerificationCase,
    DocumentVersion,
)

logger = logging.getLogger("meditrust.tampering")

# Suspicious tools indicative of manual post-generation PDF patching
SUSPICIOUS_PRODUCERS = [
    "itext", "pdfedit", "canva", "photoshop", "gimp", "libreoffice",
    "indesign", "pdf-lib", "pypdf", "pdfmake", "smallpdf", "sejda",
    "foxit phantompdf", "acrobat web tool", "ilovepdf", "nitro", "inkscape"
]


def parse_pdf_date_str(date_str: Optional[str]) -> Optional[datetime]:
    """
    Parses PDF date strings in standard Adobe format: D:YYYYMMDDHHmmSS...
    Example: 'D:20261114123000+05\'30\'' -> datetime(2026, 11, 14, 12, 30, 0)
    """
    if not date_str or not isinstance(date_str, str):
        return None

    # Strip 'D:' prefix if present
    clean_str = date_str[2:] if date_str.startswith("D:") else date_str
    # Extract at least 8 digits (YYYYMMDD) or 14 digits (YYYYMMDDHHMMSS)
    match = re.match(r"^(\d{4})(\d{2})(\d{2})(?:(\d{2})(\d{2})(\d{2}))?", clean_str)
    if not match:
        return None

    try:
        year = int(match.group(1))
        month = int(match.group(2))
        day = int(match.group(3))
        hour = int(match.group(4)) if match.group(4) else 0
        minute = int(match.group(5)) if match.group(5) else 0
        second = int(match.group(6)) if match.group(6) else 0
        return datetime(year, month, day, hour, minute, second)
    except Exception:
        return None


def parse_clinical_date(date_str: Optional[str]) -> Optional[datetime]:
    """
    Parses human-readable date strings extracted from medical reports.
    Supports formats: DD/MM/YYYY, YYYY-MM-DD, DD-MM-YYYY, DD Mon YYYY, etc.
    """
    if not date_str or not isinstance(date_str, str):
        return None

    cleaned = date_str.strip()
    formats = [
        "%Y-%m-%d %H:%M:%S", "%Y-%m-%d %H:%M", "%Y-%m-%d",
        "%d/%m/%Y %H:%M", "%d/%m/%Y", "%d-%m-%Y %H:%M", "%d-%m-%Y",
        "%d-%b-%Y %H:%M", "%d-%b-%Y", "%d %b %Y", "%d %B %Y",
        "%d/%m/%y", "%b %d, %Y", "%B %d, %Y", "%Y/%m/%d", "%d.%m.%Y",
    ]
    for fmt in formats:
        try:
            return datetime.strptime(cleaned, fmt)
        except ValueError:
            continue
    return None


def analyze_pdf_metadata(file_path: str) -> List[Dict[str, Any]]:
    """
    Analyzes PDF metadata for chronological inconsistencies and post-generation editing tools.
    """
    if not file_path or not os.path.exists(file_path) or not file_path.lower().endswith(".pdf"):
        return []

    findings = []
    try:
        doc = pymupdf.open(file_path)
        meta = doc.metadata or {}
        doc.close()

        creation_raw = meta.get("creationDate")
        mod_raw = meta.get("modDate")
        creator = (meta.get("creator") or "").strip()
        producer = (meta.get("producer") or "").strip()

        creation_dt = parse_pdf_date_str(creation_raw)
        mod_dt = parse_pdf_date_str(mod_raw)

        # 1. Chronological Inconsistency: ModDate strictly earlier than CreationDate
        if creation_dt and mod_dt and mod_dt < creation_dt:
            findings.append({
                "detection_type": "pdf_metadata",
                "severity": "high",
                "confidence_score": 0.95,
                "evidence_description": (
                    f"Chronological Inconsistency: Modification date ({mod_dt.strftime('%Y-%m-%d %H:%M:%S')}) "
                    f"is strictly earlier than Creation date ({creation_dt.strftime('%Y-%m-%d %H:%M:%S')}). "
                    f"In authentic document pipelines, file modification cannot precede initial document creation; "
                    f"this strongly indicates synthetic metadata forgery or clock spoofing."
                ),
                "page_number": 1,
                "region_coordinates": None,
                "rule_id": "RULE_TECH_01",
                "weight": 35.0,
            })

        # 2. Third-Party PDF Assembly / Editing Software
        combined_meta_text = f"{creator} {producer}".lower()
        matched_tools = [tool for tool in SUSPICIOUS_PRODUCERS if tool in combined_meta_text]
        if matched_tools:
            findings.append({
                "detection_type": "pdf_metadata",
                "severity": "medium",
                "confidence_score": 0.80,
                "evidence_description": (
                    f"Third-Party PDF Editing/Assembly Software Detected: Document metadata indicates generation or "
                    f"post-processing using '{', '.join(matched_tools)}' (Producer: '{producer or 'None'}', Creator: '{creator or 'None'}'). "
                    f"Authentic hospital LIS systems typically output directly from certified diagnostic equipment. "
                    f"Note: Document modification using common PDF software is an investigative indicator of post-generation modification, "
                    f"not conclusive proof of fraud."
                ),
                "page_number": 1,
                "region_coordinates": None,
                "rule_id": "RULE_TECH_02",
                "weight": 15.0,
            })

        # 3. Substantial Delayed Modification (> 14 days)
        if creation_dt and mod_dt and mod_dt > creation_dt:
            delta_days = (mod_dt - creation_dt).days
            if delta_days >= 14:
                findings.append({
                    "detection_type": "pdf_metadata",
                    "severity": "low",
                    "confidence_score": 0.65,
                    "evidence_description": (
                        f"Substantial Post-Modification Interval: Document was modified {delta_days} days after "
                        f"initial generation (Created: {creation_dt.strftime('%Y-%m-%d')}, Modified: {mod_dt.strftime('%Y-%m-%d')}). "
                        f"Standard diagnostic lab reports are rarely re-edited weeks after generation."
                    ),
                    "page_number": 1,
                    "region_coordinates": None,
                    "rule_id": "RULE_TECH_02B",
                    "weight": 10.0,
                })

        # 4. Stripped / Blank Provenance Metadata
        if not creation_raw and not mod_raw and not producer:
            findings.append({
                "detection_type": "pdf_metadata",
                "severity": "low",
                "confidence_score": 0.50,
                "evidence_description": (
                    "Stripped Provenance Metadata: All standard creation, modification, and software generator "
                    "metadata have been sanitized from the PDF structure."
                ),
                "page_number": 1,
                "region_coordinates": None,
                "rule_id": "RULE_TECH_02C",
                "weight": 5.0,
            })

    except Exception as exc:
        logger.exception(f"Error inspecting PDF metadata for {file_path}: {exc}")

    return findings


def analyze_font_inconsistencies(file_path: str) -> List[Dict[str, Any]]:
    """
    Inspects embedded fonts in PDF text.
    Strictly restricted to numeric result-value spans in detected table result columns.
    Never checks labels, units, headers, or bold/italic variants of the same font family.
    Flags only if a result value differs from the column median by family or >= 2 pt size.
    """
    if not file_path or not os.path.exists(file_path) or not file_path.lower().endswith(".pdf"):
        return []

    def normalize_font_family(f: str) -> str:
        base = re.sub(r"^[A-Z]{6}\+", "", f)
        base = re.sub(r"[,_\-\s](?:Bold|Italic|Oblique|Regular|Medium|Light|SemiBold|Bd|It).*$", "", base, flags=re.IGNORECASE)
        base = re.sub(r"mt$", "", base, flags=re.IGNORECASE)
        return base.strip().lower()

    findings = []
    try:
        from collections import Counter
        doc = pymupdf.open(file_path)

        # Check if document has any table pages
        has_table_pages = False
        for p_idx in range(len(doc)):
            p_words = [w[4].lower() for w in doc[p_idx].get_text("words") if 200 < w[1] < 720]
            if any("test" in w for w in p_words) and any("result" in w for w in p_words):
                has_table_pages = True
                break

        for page_idx in range(len(doc)):
            page = doc.load_page(page_idx)
            text_dict = page.get_text("dict")
            blocks = text_dict.get("blocks", [])
            words = page.get_text("words")

            # Detect table header row and columns
            header_y = None
            col_x = {}
            for w in sorted(words, key=lambda x: (x[1], x[0])):
                if 200 < w[1] < 720:
                    t = w[4].lower()
                    if "test" in t:
                        col_x["test"] = w[0]
                    elif "result" in t:
                        col_x["result"] = w[0]
                        header_y = w[1]
                    elif "unit" in t:
                        col_x["unit"] = w[0]
                    elif "interval" in t or "biological" in t or "ref" in t:
                        if "ref" not in col_x:
                            col_x["ref"] = w[0]

            if header_y and "result" in col_x:
                x_res = col_x["result"]
                x_unit = col_x.get("unit", x_res + 80.0)

                # Filter spans exclusively to numeric diagnostic result cells
                col_spans = []
                for b in blocks:
                    if "lines" not in b:
                        continue
                    for l in b["lines"]:
                        for s in l.get("spans", []):
                            txt = s.get("text", "").strip()
                            bx0, by0, bx1, by1 = s.get("bbox", (0, 0, 0, 0))
                            # Within result column bounds and below header
                            if (header_y + 4.0 < by0 < 720) and (x_res - 10.0 <= bx0 < x_unit - 5.0):
                                if re.match(r"^(?:[<>]=?\s*)?\d+(?:[,\.]\d+)?(?:\s*[HL])?$", txt):
                                    col_spans.append({
                                        "text": txt,
                                        "font": s.get("font", "Unknown"),
                                        "norm_font": normalize_font_family(s.get("font", "")),
                                        "size": round(s.get("size", 10.0), 1),
                                        "bbox": s.get("bbox", (0, 0, 0, 0)),
                                    })

                if len(col_spans) < 2:
                    continue

                families = [s["norm_font"] for s in col_spans]
                sizes = [s["size"] for s in col_spans]
                dom_fam = Counter(families).most_common(1)[0][0]
                dom_size = Counter(sizes).most_common(1)[0][0]

                anomalies = [
                    s for s in col_spans
                    if (s["norm_font"] != dom_fam) or (abs(s["size"] - dom_size) >= 2.0)
                ]

            elif not has_table_pages:
                # Fallback for synthetic / unstructured reports:
                # Find dominant font family across all body text on the page
                page_spans = []
                for b in blocks:
                    if "lines" not in b:
                        continue
                    for l in b["lines"]:
                        for s in l.get("spans", []):
                            txt = s.get("text", "").strip()
                            if txt:
                                page_spans.append({
                                    "text": txt,
                                    "font": s.get("font", "Unknown"),
                                    "norm_font": normalize_font_family(s.get("font", "")),
                                    "size": round(s.get("size", 10.0), 1),
                                    "bbox": s.get("bbox", (0, 0, 0, 0)),
                                })
                if len(page_spans) < 3:
                    continue
                dom_fam = Counter([s["norm_font"] for s in page_spans]).most_common(1)[0][0]
                dom_size = Counter([s["size"] for s in page_spans]).most_common(1)[0][0]

                # Outlier spans that contain clinical values/measurements
                col_spans = []
                for s in page_spans:
                    txt = s["text"].strip()
                    bx0, by0, bx1, by1 = s["bbox"]
                    if by0 < 100 or by1 > 720:
                        continue
                    if re.search(r"^page\s+\d+", txt, re.IGNORECASE):
                        continue
                    if re.search(r"\b\d+(?:[,\.]\d+)?\s*(?:mg/dL|g/dL|/cumm|%|fl|pg|U/L|mmol/L)?\b", txt):
                        col_spans.append(s)

                if not col_spans:
                    continue

                anomalies = [
                    s for s in col_spans
                    if s["bbox"][1] > 100 and (s["norm_font"] != dom_fam)
                ]
            else:
                continue

            if anomalies:
                # Corroborating signals check
                has_family_div = any(a["norm_font"] != dom_fam for a in anomalies)
                has_size_div = any(abs(a["size"] - dom_size) >= 2.0 for a in anomalies)
                is_corroborated = (has_family_div and has_size_div) or (len(anomalies) >= 2)

                severity = "medium" if is_corroborated else "low"
                weight = 15.0 if is_corroborated else 5.0

                first_anom = anomalies[0]
                x0, y0, x1, y1 = first_anom["bbox"]
                div_desc = f"font '{first_anom['font']}' vs '{dom_fam}'" if first_anom["norm_font"] != dom_fam else f"size {first_anom['size']}pt vs {dom_size}pt"

                findings.append({
                    "detection_type": "font_inconsistency",
                    "severity": severity,
                    "confidence_score": 0.85 if is_corroborated else 0.65,
                    "evidence_description": (
                        f"Font Inconsistency on Page {page_idx + 1}: Numeric result cell '{first_anom['text']}' rendered with {div_desc} "
                        f"diverging from column dominant typography '{dom_fam}' ({dom_size}pt). "
                        f"Total anomalous cells in column: {len(anomalies)}. "
                        f"Note: Font variation is an investigative indicator of potential value substitution."
                    ),
                    "page_number": page_idx + 1,
                    "region_coordinates": json.dumps({
                        "x0": round(x0, 1),
                        "y0": round(y0, 1),
                        "x1": round(x1, 1),
                        "y1": round(y1, 1),
                        "page": page_idx + 1,
                        "label": f"Font Inconsistency: {first_anom['text']}",
                    }),
                    "rule_id": f"RULE_TECH_03_P{page_idx + 1}",
                    "weight": min(15.0, weight),
                })

        doc.close()
    except Exception as exc:
        logger.exception(f"Error inspecting PDF font inconsistencies for {file_path}: {exc}")

    return findings


def analyze_image_ela(file_path: str, output_dir: str, doc_id: int) -> Tuple[Optional[str], List[Dict[str, Any]]]:
    """
    Performs Error Level Analysis (ELA) for image and rendered PDF documents.
    Detects compression discrepancies between modified and original regions.
    Saves the ELA visualization separately, preserving the original file.
    """
    if not file_path or not os.path.exists(file_path):
        return None, []

    findings = []
    ela_rel_path = None

    try:
        os.makedirs(output_dir, exist_ok=True)
        ext = os.path.splitext(file_path)[1].lower()

        has_rich_text = False
        if ext == ".pdf":
            doc = pymupdf.open(file_path)
            if len(doc) == 0:
                doc.close()
                return None, []
            # Check if this is a digital text PDF
            has_rich_text = any(len(p.get_text("text").strip()) > 40 for p in doc)
            page = doc.load_page(0)
            pix = page.get_pixmap(dpi=150)
            img = Image.open(io.BytesIO(pix.tobytes("png"))).convert("RGB")
            doc.close()
        else:
            img = Image.open(file_path).convert("RGB")

        # 1. Re-save image to JPEG at 90% quality in-memory
        resaved_buffer = io.BytesIO()
        img.save(resaved_buffer, "JPEG", quality=90)
        resaved_buffer.seek(0)
        resaved_img = Image.open(resaved_buffer)

        # 2. Compute absolute difference between original and re-compressed version
        diff = ImageChops.difference(img, resaved_img)

        # 3. Amplify difference for visual analysis
        extrema = diff.getextrema()
        max_diff = max([ex[1] for ex in extrema]) if extrema else 1
        scale = 255.0 / max_diff if max_diff > 0 else 1.0
        # Limit amplification scale between 8x and 25x
        scale = max(8.0, min(scale, 25.0))

        enhancer = ImageEnhance.Brightness(diff)
        ela_img = enhancer.enhance(scale)

        # 4. Save ELA visualization in private output directory
        ela_filename = f"ela_doc_{doc_id}_{datetime.utcnow().strftime('%Y%m%d_%H%M%S')}.png"
        ela_disk_path = os.path.join(output_dir, ela_filename)
        ela_img.save(ela_disk_path, "PNG")
        ela_rel_path = os.path.join("ela_analysis", ela_filename).replace("\\", "/")

        if has_rich_text:
            findings.append({
                "detection_type": "image_ela",
                "severity": "info",
                "confidence_score": 1.0,
                "evidence_description": (
                    "Error Level Analysis (ELA): Not applicable (digital text PDF). "
                    "ELA evaluates compression discrepancies in raster pixel matrices. "
                    "Page 1 raster projection generated with uniform baseline map."
                ),
                "page_number": 1,
                "region_coordinates": None,
                "rule_id": "RULE_TECH_04_NA",
                "weight": 0.0,
            })
            return ela_rel_path, findings

        # 5. Measure block-level compression variance
        # Divide image into 32x32 blocks and compute mean brightness per block
        w, h = img.size
        block_size = 32
        block_means = []
        suspicious_blocks = []

        # Convert ELA diff to grayscale for statistical evaluation
        gray_diff = diff.convert("L")
        for y in range(0, h, block_size):
            for x in range(0, w, block_size):
                box = (x, y, min(x + block_size, w), min(y + block_size, h))
                crop = gray_diff.crop(box)
                stat = crop.getextrema()
                if stat:
                    mean_val = (stat[0] + stat[1]) / 2.0
                    block_means.append(mean_val)
                    if mean_val > 40.0:  # Noticeable local compression discrepancy
                        suspicious_blocks.append((box, mean_val))

        if block_means:
            avg_mean = sum(block_means) / len(block_means)
            variance = sum((m - avg_mean) ** 2 for m in block_means) / len(block_means)
            std_dev = variance ** 0.5

            # If there are localized error spikes exceeding 3 standard deviations
            high_error_blocks = [b for b, m in suspicious_blocks if m > (avg_mean + 3.0 * std_dev + 10.0)]
            if high_error_blocks:
                first_box = high_error_blocks[0]
                findings.append({
                    "detection_type": "image_ela",
                    "severity": "medium",
                    "confidence_score": 0.70,
                    "evidence_description": (
                        f"Compression Error Level Discrepancy (ELA): Localized compression error rate spikes detected "
                        f"(Block error rate {round(avg_mean + 3*std_dev, 1)} vs average {round(avg_mean, 1)}). "
                        f"In digitally modified or spliced documents, pasted regions exhibit differing compression signatures. "
                        f"Limitations: High-contrast graphics, crisp font edges, and re-saved images naturally produce higher ELA error; "
                        f"ELA should be assessed as an indicator alongside OCR and metadata, not as definitive proof."
                    ),
                    "page_number": 1,
                    "region_coordinates": json.dumps({
                        "x0": first_box[0],
                        "y0": first_box[1],
                        "x1": first_box[2],
                        "y1": first_box[3],
                        "page": 1,
                        "label": "ELA Compression Discrepancy",
                    }),
                    "rule_id": "RULE_TECH_04",
                    "weight": 20.0,
                })
            else:
                # Normal uniform compression note (informational)
                findings.append({
                    "detection_type": "image_ela",
                    "severity": "info",
                    "confidence_score": 0.90,
                    "evidence_description": (
                        "Error Level Analysis (ELA) Uniform: Image compression artifacts are distributed uniformly "
                        "with no localized compression rate divergence."
                    ),
                    "page_number": 1,
                    "region_coordinates": None,
                    "rule_id": "RULE_TECH_04_INFO",
                    "weight": 0.0,
                })

    except Exception as exc:
        logger.exception(f"Error performing ELA analysis for Doc #{doc_id}: {exc}")

    return ela_rel_path, findings


def validate_dates_and_timeline(extracted_fields: List[ExtractedField], upload_timestamp: datetime) -> List[Dict[str, Any]]:
    """
    Validates chronological sequence of report date, sample collection date, and upload date.
    Detects impossible date sequences and future dates.
    """
    if not extracted_fields:
        return [{
            "detection_type": "date_timeline",
            "severity": "info",
            "confidence_score": 0.50,
            "evidence_description": (
                "Insufficient data - dates not extracted. Chronological sequence verification cannot be evaluated."
            ),
            "page_number": 1,
            "region_coordinates": None,
            "rule_id": "RULE_TIME_INFO",
            "weight": 0.0,
        }]

    findings = []
    sample_dt = None
    report_dt = None
    now = datetime.utcnow()

    # Search extracted fields for date entities
    for f in extracted_fields:
        name_lower = (f.field_name or "").lower()
        val = (f.display_value or "").strip()
        if not val:
            continue

        if any(term in name_lower for term in ("sample", "collection", "specimen")):
            dt = parse_clinical_date(val)
            if dt and not sample_dt:
                sample_dt = dt

        elif any(term in name_lower for term in ("report_date", "result_date", "test_date")):
            dt = parse_clinical_date(val)
            if dt and not report_dt:
                report_dt = dt

    # 1. Impossible Sequence: Result / Report date strictly precedes Sample Collection Date
    if sample_dt and report_dt and report_dt < sample_dt:
        findings.append({
            "detection_type": "date_timeline",
            "severity": "high",
            "confidence_score": 0.90,
            "evidence_description": (
                f"Timeline Sequence Violation: Report result date ({report_dt.strftime('%d/%m/%Y')}) is chronologically "
                f"earlier than sample collection date ({sample_dt.strftime('%d/%m/%Y')}). "
                f"Diagnostic laboratory analyses cannot precede physical specimen collection."
            ),
            "page_number": 1,
            "region_coordinates": None,
            "rule_id": "RULE_TIME_01",
            "weight": 30.0,
        })

    # 2. Future Dates (Beyond current date + 1 day for timezone buffer)
    tomorrow = now + timedelta(days=1)
    if report_dt and report_dt > tomorrow:
        findings.append({
            "detection_type": "date_timeline",
            "severity": "high",
            "confidence_score": 0.95,
            "evidence_description": (
                f"Future Date Anomaly: Extracted report date ({report_dt.strftime('%d/%m/%Y')}) is in the future "
                f"relative to the current system date ({now.strftime('%d/%m/%Y')}). "
                f"Indicates prospective document fabrication or device clock misconfiguration."
            ),
            "page_number": 1,
            "region_coordinates": None,
            "rule_id": "RULE_TIME_02",
            "weight": 25.0,
        })

    if sample_dt and sample_dt > tomorrow:
        findings.append({
            "detection_type": "date_timeline",
            "severity": "high",
            "confidence_score": 0.95,
            "evidence_description": (
                f"Future Specimen Date: Sample collection date ({sample_dt.strftime('%d/%m/%Y')}) is in the future "
                f"relative to the current date ({now.strftime('%d/%m/%Y')})."
            ),
            "page_number": 1,
            "region_coordinates": None,
            "rule_id": "RULE_TIME_02B",
            "weight": 25.0,
        })

    return findings


def generate_annotated_preview(doc: MedicalDocument, tamper_records: List[TamperRecord], output_dir: str) -> Optional[str]:
    """
    Renders document page 1 and draws highlighted bounding boxes for suspicious coordinates.
    Saves annotated preview image to disk, preserving the original uploaded file.
    """
    if not doc.file_path or not os.path.exists(doc.file_path):
        return None

    try:
        os.makedirs(output_dir, exist_ok=True)
        ext = os.path.splitext(doc.file_path)[1].lower()

        # Find target page with findings (default to page 1)
        target_page_idx = 0
        for rec in tamper_records:
            if rec.region_coordinates:
                try:
                    c = json.loads(rec.region_coordinates)
                    p_num = int(c.get("page", 1))
                    target_page_idx = max(0, p_num - 1)
                    break
                except Exception:
                    pass

        # Render or open image
        if ext == ".pdf":
            pdf_doc = pymupdf.open(doc.file_path)
            if len(pdf_doc) == 0:
                pdf_doc.close()
                return None
            target_page_idx = min(target_page_idx, len(pdf_doc) - 1)
            page = pdf_doc.load_page(target_page_idx)
            pix = page.get_pixmap(dpi=150)
            base_img = Image.open(io.BytesIO(pix.tobytes("png"))).convert("RGBA")
            pdf_doc.close()
        else:
            base_img = Image.open(doc.file_path).convert("RGBA")

        # Create overlay layer for bounding box drawing
        overlay = Image.new("RGBA", base_img.size, (255, 255, 255, 0))
        draw = ImageDraw.Draw(overlay)

        has_boxes = False
        for rec in tamper_records:
            if not rec.region_coordinates:
                continue
            try:
                coords = json.loads(rec.region_coordinates)
                x0 = float(coords.get("x0", 0))
                y0 = float(coords.get("y0", 0))
                x1 = float(coords.get("x1", 0))
                y1 = float(coords.get("y1", 0))

                # If coordinates are valid
                if x1 > x0 and y1 > y0:
                    has_boxes = True
                    # Fill semi-transparent red/orange
                    fill_color = (239, 68, 68, 60) if rec.severity in ("high", "critical") else (245, 158, 11, 60)
                    outline_color = (220, 38, 38, 220) if rec.severity in ("high", "critical") else (217, 119, 6, 220)

                    draw.rectangle([x0, y0, x1, y1], fill=fill_color, outline=outline_color, width=3)
                    label = coords.get("label", rec.detection_type)
                    draw.text((x0, max(0, y0 - 15)), f"⚠️ {label}", fill=(185, 28, 28, 255))
            except Exception:
                continue

        # Composite overlay with base image
        composite = Image.alpha_composite(base_img, overlay).convert("RGB")

        preview_filename = f"annotated_doc_{doc.document_id}.png"
        preview_disk_path = os.path.join(output_dir, preview_filename)
        composite.save(preview_disk_path, "PNG")

        return os.path.join("annotated_previews", preview_filename).replace("\\", "/")

    except Exception as exc:
        logger.exception(f"Error generating annotated preview for Doc #{doc.document_id}: {exc}")
        return None


IMAGE_EDITORS = (
    "photoshop", "gimp", "canva", "illustrator", "pixlr", "snapseed",
    "picsart", "lightroom", "photopea", "corel", "paint.net", "ms paint",
    "affinity", "inkscape", "fotor", "nitro",
)


def compute_file_sha256(file_path: str) -> Optional[str]:
    """Computes SHA-256 hex digest of a file on disk."""
    if not file_path or not os.path.exists(file_path):
        return None
    h = hashlib.sha256()
    with open(file_path, "rb") as f:
        for chunk in iter(lambda: f.read(8192), b""):
            h.update(chunk)
    return h.hexdigest()


def analyze_image_metadata(file_path: str) -> List[Dict[str, Any]]:
    """
    Analyzes raster image EXIF/XMP/PNG info metadata for editing software traces,
    timestamp spoofing, and stripped provenance metadata.
    """
    if not file_path or not os.path.exists(file_path):
        return []
    ext = os.path.splitext(file_path)[1].lower()
    if ext not in (".png", ".jpg", ".jpeg", ".bmp", ".tiff", ".webp"):
        return []

    findings: List[Dict[str, Any]] = []
    try:
        with Image.open(file_path) as img:
            exif_dict: Dict[str, str] = {}
            try:
                raw_exif = img.getexif()
                if raw_exif:
                    for tag_id, val in raw_exif.items():
                        tag_name = ExifTags.TAGS.get(tag_id, str(tag_id))
                        exif_dict[str(tag_name)] = str(val)
            except Exception:
                pass

            info_meta = {str(k): str(v) for k, v in (img.info or {}).items() if isinstance(v, (str, bytes, int, float))}
            software_blob = " ".join([
                exif_dict.get("Software", ""),
                exif_dict.get("ProcessingSoftware", ""),
                info_meta.get("Software", ""),
                info_meta.get("Author", ""),
                info_meta.get("Creator", ""),
                info_meta.get("Comment", ""),
                info_meta.get("XML:com.adobe.xmp", ""),
            ]).lower()

            matched_editors = [ed for ed in IMAGE_EDITORS if ed in software_blob]
            if matched_editors:
                findings.append({
                    "detection_type": "image_metadata",
                    "severity": "medium",
                    "confidence_score": 0.85,
                    "evidence_description": (
                        f"Image Editing Software Signature in EXIF/Info Metadata: Detected '{', '.join(matched_editors)}' "
                        f"in image provenance tags. Indicates post-capture manipulation or re-export using graphics editor."
                    ),
                    "page_number": 1,
                    "region_coordinates": None,
                    "rule_id": "RULE_IMG_META_01",
                    "weight": 15.0,
                })

            # EXIF Chronological Check: DateTime < DateTimeOriginal
            dt_orig_raw = exif_dict.get("DateTimeOriginal") or exif_dict.get("DateTimeDigitized")
            dt_mod_raw = exif_dict.get("DateTime")
            if dt_orig_raw and dt_mod_raw:
                try:
                    dt_orig = datetime.strptime(dt_orig_raw.strip()[:19], "%Y:%m:%d %H:%M:%S")
                    dt_mod = datetime.strptime(dt_mod_raw.strip()[:19], "%Y:%m:%d %H:%M:%S")
                    if dt_mod < dt_orig:
                        findings.append({
                            "detection_type": "image_metadata",
                            "severity": "high",
                            "confidence_score": 0.90,
                            "evidence_description": (
                                f"Image EXIF Chronology Inconsistency: ModifyDate ({dt_mod}) is earlier than "
                                f"Original Capture Date ({dt_orig})."
                            ),
                            "page_number": 1,
                            "region_coordinates": None,
                            "rule_id": "RULE_IMG_META_02",
                            "weight": 30.0,
                        })
                except Exception:
                    pass

            if ext in (".jpg", ".jpeg", ".tiff") and len(exif_dict) == 0:
                findings.append({
                    "detection_type": "image_metadata",
                    "severity": "low",
                    "confidence_score": 0.55,
                    "evidence_description": (
                        "Stripped EXIF Camera/Scanner Metadata: Raster JPEG/TIFF contains no EXIF provenance tags "
                        "(common after screenshot capture or external image re-saving)."
                    ),
                    "page_number": 1,
                    "region_coordinates": None,
                    "rule_id": "RULE_IMG_META_03",
                    "weight": 5.0,
                })
    except Exception as exc:
        logger.warning(f"Image metadata inspection error for {file_path}: {exc}")

    return findings


def analyze_suspicious_text_modifications(file_path: str) -> List[Dict[str, Any]]:
    """
    Detects suspicious PDF text manipulation indicators:
    1. Opaque white-out rectangle overlays placed beneath/over text spans (manual PDF patching).
    2. Hidden or microscopic (< 3.5pt) or white-on-white text spans hiding forged keywords.
    """
    if not file_path or not os.path.exists(file_path) or not file_path.lower().endswith(".pdf"):
        return []

    findings: List[Dict[str, Any]] = []
    try:
        doc = pymupdf.open(file_path)
        for p_idx in range(len(doc)):
            page = doc.load_page(p_idx)
            page_rect = page.rect
            words = page.get_text("words") or []

            # 1. Inspect white opaque patch rectangles overlapping text
            white_patches = []
            try:
                for d in page.get_drawings():
                    fill = d.get("fill")
                    rect = d.get("rect")
                    if not fill or not rect or len(fill) < 3:
                        continue
                    is_white_fill = all(c >= 0.94 for c in fill[:3])
                    rw = rect.width
                    rh = rect.height
                    # Small localized opaque patch (avoid full-page backgrounds or hairline rules)
                    if is_white_fill and (10.0 <= rw <= page_rect.width * 0.55) and (7.0 <= rh <= 55.0):
                        if 50.0 < rect.y0 < (page_rect.height - 50.0):
                            # Check if any word intersects this white patch
                            hit_words = [
                                w[4] for w in words
                                if not (w[2] < rect.x0 or w[0] > rect.x1 or w[3] < rect.y0 or w[1] > rect.y1)
                            ]
                            if hit_words:
                                white_patches.append((rect, hit_words))
            except Exception:
                pass

            if white_patches:
                first_rect, hit_words = white_patches[0]
                findings.append({
                    "detection_type": "text_modification",
                    "severity": "medium",
                    "confidence_score": 0.80,
                    "evidence_description": (
                        f"Opaque White-Out Overlay Detected on Page {p_idx + 1}: Found {len(white_patches)} localized "
                        f"white rectangle patch(es) intersecting text ({' '.join(hit_words[:5])}). "
                        f"Indicates possible white-out masking and re-typed text replacement."
                    ),
                    "page_number": p_idx + 1,
                    "region_coordinates": json.dumps({
                        "x0": round(first_rect.x0 * (150.0 / 72.0), 1),
                        "y0": round(first_rect.y0 * (150.0 / 72.0), 1),
                        "x1": round(first_rect.x1 * (150.0 / 72.0), 1),
                        "y1": round(first_rect.y1 * (150.0 / 72.0), 1),
                        "page": p_idx + 1,
                        "label": "White-Out Overlay Patch",
                    }),
                    "rule_id": f"RULE_TEXT_MOD_01_P{p_idx + 1}",
                    "weight": 15.0,
                })

            # 2. Hidden / microscopic / white-ink spans
            hidden_spans = []
            for block in page.get_text("dict").get("blocks", []):
                if "lines" not in block:
                    continue
                for line in block["lines"]:
                    for sp in line.get("spans", []):
                        txt = (sp.get("text") or "").strip()
                        if len(txt) < 3 or not re.search(r"[A-Za-z0-9]", txt):
                            continue
                        size = float(sp.get("size", 10.0))
                        color = sp.get("color", 0)
                        if (0.1 < size < 3.5) or (color == 0xFFFFFF):
                            hidden_spans.append((sp.get("bbox", (0, 0, 0, 0)), txt, size, color))

            if hidden_spans:
                bbox, txt, size, _ = hidden_spans[0]
                findings.append({
                    "detection_type": "text_modification",
                    "severity": "medium",
                    "confidence_score": 0.85,
                    "evidence_description": (
                        f"Hidden/Microscopic Text Layer on Page {p_idx + 1}: Detected {len(hidden_spans)} span(s) "
                        f"rendered invisible (size={size:.1f}pt or white ink), e.g. '{txt[:40]}'. "
                        f"Can indicate invisible OCR injection or covert report manipulation."
                    ),
                    "page_number": p_idx + 1,
                    "region_coordinates": json.dumps({
                        "x0": round(bbox[0] * (150.0 / 72.0), 1),
                        "y0": round(bbox[1] * (150.0 / 72.0), 1),
                        "x1": round(bbox[2] * (150.0 / 72.0), 1),
                        "y1": round(bbox[3] * (150.0 / 72.0), 1),
                        "page": p_idx + 1,
                        "label": "Hidden/Invisible Text Span",
                    }),
                    "rule_id": f"RULE_TEXT_MOD_02_P{p_idx + 1}",
                    "weight": 15.0,
                })

        doc.close()
    except Exception as exc:
        logger.warning(f"Suspicious text modification check error for {file_path}: {exc}")

    return findings


def analyze_digital_signatures(doc: MedicalDocument) -> Tuple[Dict[str, Any], List[Dict[str, Any]]]:
    """
    Validates cryptographic integrity & digital signatures for a MedicalDocument:
    1. Live on-disk SHA-256 file hash vs ingested sha256_hash.
    2. Embedded PDF cryptographic signature objects (/Type /Sig, /ByteRange, AcroForm Sig widgets).
    3. Attached MediTrust DocumentDigitalCertificate HMAC-SHA256 & revocation status.
    """
    summary: Dict[str, Any] = {
        "stored_sha256": doc.sha256_hash,
        "live_sha256": None,
        "hash_verified": None,
        "pdf_signed": False,
        "pdf_sig_count": 0,
        "certificate_present": False,
        "certificate_valid": None,
        "certificate_status": "No MediTrust Digital Certificate Attached",
        "signature_algorithm": None,
        "verification_token": None,
    }
    findings: List[Dict[str, Any]] = []

    # 1. Cryptographic File Hash Check
    live_sha = compute_file_sha256(doc.file_path)
    summary["live_sha256"] = live_sha
    is_real_hex_sha = bool(doc.sha256_hash and len(doc.sha256_hash) == 64 and re.fullmatch(r"[0-9a-fA-F]{64}", doc.sha256_hash))
    if live_sha and is_real_hex_sha:
        summary["hash_verified"] = (live_sha.lower() == doc.sha256_hash.lower())
        if not summary["hash_verified"]:
            findings.append({
                "detection_type": "signature_validation",
                "severity": "critical",
                "confidence_score": 1.0,
                "evidence_description": (
                    f"Cryptographic SHA-256 Integrity Failure: Current file digest ({live_sha[:16]}...) does NOT match "
                    f"ingested SHA-256 ({doc.sha256_hash[:16]}...). File bytes were altered on storage after upload."
                ),
                "page_number": 1,
                "region_coordinates": None,
                "rule_id": "RULE_HASH_MISMATCH",
                "weight": 50.0,
            })

    # 2. Embedded PDF Digital Signatures
    if doc.file_path and os.path.exists(doc.file_path) and doc.file_path.lower().endswith(".pdf"):
        try:
            with open(doc.file_path, "rb") as pf:
                raw_bytes = pf.read()
            has_byterange = b"/ByteRange" in raw_bytes and (b"/Type/Sig" in raw_bytes or b"/Type /Sig" in raw_bytes)
            pdf_doc = pymupdf.open(doc.file_path)
            sig_widgets = 0
            for page in pdf_doc:
                try:
                    for w in (page.widgets() or []):
                        if getattr(w, "field_type", None) == pymupdf.PDF_WIDGET_TYPE_SIGNATURE:
                            sig_widgets += 1
                except Exception:
                    pass
            pdf_doc.close()
            if has_byterange or sig_widgets > 0:
                summary["pdf_signed"] = True
                summary["pdf_sig_count"] = max(sig_widgets, 1)
        except Exception as exc:
            logger.warning(f"Embedded PDF signature check failed for Doc #{doc.document_id}: {exc}")

    # 3. MediTrust DocumentDigitalCertificate HMAC-SHA256 Validation
    try:
        from models.qr_verification import DocumentDigitalCertificate
        from services.qr_verification_service import compute_payload_signature

        cert = DocumentDigitalCertificate.query.filter_by(document_id=doc.document_id).first()
        if cert:
            summary["certificate_present"] = True
            summary["signature_algorithm"] = cert.signature_algorithm
            summary["verification_token"] = cert.verification_token
            payload = json.loads(cert.qr_payload_json or "{}")
            claimed_sig = payload.get("sig", "")
            expected_sig = compute_payload_signature({k: v for k, v in payload.items() if k != "sig"})
            sig_ok = bool(claimed_sig) and hmac.compare_digest(claimed_sig, expected_sig)
            sha_ok = (not payload.get("sha256")) or (payload.get("sha256") == doc.sha256_hash)

            if cert.is_revoked:
                summary["certificate_valid"] = False
                summary["certificate_status"] = f"REVOKED ({cert.revocation_reason or 'Issuer Revoked'})"
                findings.append({
                    "detection_type": "signature_validation",
                    "severity": "critical",
                    "confidence_score": 1.0,
                    "evidence_description": (
                        f"Revoked Digital Signature: Certificate {cert.verification_token[:12]}... has been revoked "
                        f"({cert.revocation_reason or 'No reason specified'})."
                    ),
                    "page_number": 1,
                    "region_coordinates": None,
                    "rule_id": "RULE_SIG_REVOKED",
                    "weight": 45.0,
                })
            elif not sig_ok or not sha_ok:
                summary["certificate_valid"] = False
                summary["certificate_status"] = "INVALID / TAMPERED SIGNATURE"
                findings.append({
                    "detection_type": "signature_validation",
                    "severity": "critical",
                    "confidence_score": 1.0,
                    "evidence_description": (
                        "Digital Signature Cryptographic Verification Failed: HMAC-SHA256 signature or bound SHA-256 "
                        "does not match issued certificate payload."
                    ),
                    "page_number": 1,
                    "region_coordinates": None,
                    "rule_id": "RULE_SIG_INVALID",
                    "weight": 45.0,
                })
            elif cert.expires_at and cert.expires_at < datetime.utcnow():
                summary["certificate_valid"] = False
                summary["certificate_status"] = "EXPIRED"
                findings.append({
                    "detection_type": "signature_validation",
                    "severity": "medium",
                    "confidence_score": 0.90,
                    "evidence_description": f"Digital Signature Expired on {cert.expires_at.strftime('%Y-%m-%d')}.",
                    "page_number": 1,
                    "region_coordinates": None,
                    "rule_id": "RULE_SIG_EXPIRED",
                    "weight": 15.0,
                })
            else:
                summary["certificate_valid"] = True
                summary["certificate_status"] = f"VERIFIED ({cert.signature_algorithm})"
    except Exception:
        pass

    return summary, findings


def compare_forensic_documents(orig_doc_id: int, mod_doc_id: int) -> Dict[str, Any]:
    """
    Performs forensic original-vs-modified document comparison:
    - Cryptographic SHA-256 match/mismatch
    - Perceptual Hash (pHash) Hamming distance & visual similarity %
    - File size & page count delta
    - PDF / Image metadata comparison
    - Line-by-line extracted text diff (difflib)
    - Extracted clinical/administrative field changes
    - Tampering score & indicator deltas
    """
    orig = MedicalDocument.query.get(orig_doc_id)
    mod = MedicalDocument.query.get(mod_doc_id)
    if not orig or not mod:
        raise ValueError("Both original and modified documents must exist.")

    def _get_pdf_meta(path: str) -> Dict[str, str]:
        if not path or not os.path.exists(path) or not path.lower().endswith(".pdf"):
            return {}
        try:
            d = pymupdf.open(path)
            m = {k: (v or "") for k, v in (d.metadata or {}).items()}
            d.close()
            return m
        except Exception:
            return {}

    sha_identical = bool(orig.sha256_hash and mod.sha256_hash and orig.sha256_hash == mod.sha256_hash)

    phash_dist = None
    phash_sim = None
    if orig.phash and mod.phash:
        try:
            import imagehash
            phash_dist = int(imagehash.hex_to_hash(orig.phash) - imagehash.hex_to_hash(mod.phash))
            phash_sim = round(max(0.0, (1.0 - phash_dist / 64.0) * 100.0), 1)
        except Exception:
            pass

    orig_lines = (orig.extracted_text_raw or "").splitlines()
    mod_lines = (mod.extracted_text_raw or "").splitlines()
    diff_lines = list(difflib.unified_diff(
        orig_lines, mod_lines,
        fromfile=f"Original #{orig.document_id} ({orig.original_filename})",
        tofile=f"Modified #{mod.document_id} ({mod.original_filename})",
        lineterm="",
    ))
    added_lines = [ln[1:] for ln in diff_lines if ln.startswith("+") and not ln.startswith("+++")]
    removed_lines = [ln[1:] for ln in diff_lines if ln.startswith("-") and not ln.startswith("---")]

    # Compare extracted fields
    orig_fields = {(f.field_name or f.field_label): (f.display_value or "") for f in orig.extracted_fields.all()}
    mod_fields = {(f.field_name or f.field_label): (f.display_value or "") for f in mod.extracted_fields.all()}
    field_diffs = []
    for key in sorted(set(orig_fields.keys()) | set(mod_fields.keys())):
        ov = orig_fields.get(key, "N/A")
        mv = mod_fields.get(key, "N/A")
        if ov != mv:
            field_diffs.append({"field": key, "original_value": ov, "modified_value": mv})

    orig_meta = _get_pdf_meta(orig.file_path)
    mod_meta = _get_pdf_meta(mod.file_path)
    metadata_diffs = []
    for mkey in ("creator", "producer", "creationDate", "modDate", "author"):
        ov = orig_meta.get(mkey, "")
        mv = mod_meta.get(mkey, "")
        if ov or mv:
            metadata_diffs.append({"key": mkey, "original": ov or "—", "modified": mv or "—", "changed": (ov != mv)})

    return {
        "original": {
            "document_id": orig.document_id,
            "filename": orig.original_filename,
            "sha256_hash": orig.sha256_hash,
            "phash": orig.phash,
            "file_size_bytes": orig.file_size_bytes,
            "page_count": orig.page_count,
            "tamper_risk_score": round(orig.tamper_risk_score or 0.0, 1),
            "tamper_risk_level": orig.tamper_risk_level or "low",
            "upload_timestamp": orig.upload_timestamp.strftime("%Y-%m-%d %H:%M") if orig.upload_timestamp else "",
        },
        "modified": {
            "document_id": mod.document_id,
            "filename": mod.original_filename,
            "sha256_hash": mod.sha256_hash,
            "phash": mod.phash,
            "file_size_bytes": mod.file_size_bytes,
            "page_count": mod.page_count,
            "tamper_risk_score": round(mod.tamper_risk_score or 0.0, 1),
            "tamper_risk_level": mod.tamper_risk_level or "low",
            "upload_timestamp": mod.upload_timestamp.strftime("%Y-%m-%d %H:%M") if mod.upload_timestamp else "",
        },
        "sha256_identical": sha_identical,
        "file_size_delta": (mod.file_size_bytes or 0) - (orig.file_size_bytes or 0),
        "phash_hamming_distance": phash_dist,
        "phash_similarity_pct": phash_sim,
        "text_diff": diff_lines[:150],
        "added_lines_count": len(added_lines),
        "removed_lines_count": len(removed_lines),
        "field_diffs": field_diffs,
        "metadata_diffs": metadata_diffs,
        "tamper_score_delta": round((mod.tamper_risk_score or 0.0) - (orig.tamper_risk_score or 0.0), 1),
    }


def record_document_version(
    doc_id: int,
    event_type: str = "forensic_scan",
    change_summary: Optional[str] = None,
    user_id: Optional[int] = None,
) -> Optional[DocumentVersion]:
    """Records an immutable DocumentVersion snapshot for audit & version history."""
    try:
        doc = MedicalDocument.query.get(doc_id)
        if not doc:
            return None
        latest = DocumentVersion.query.filter_by(document_id=doc_id).order_by(DocumentVersion.version_number.desc()).first()
        next_ver = (latest.version_number + 1) if latest else 1
        ver = DocumentVersion(
            document_id=doc_id,
            version_number=next_ver,
            event_type=event_type,
            sha256_hash=doc.sha256_hash,
            phash=doc.phash,
            tamper_risk_score=doc.tamper_risk_score or 0.0,
            tamper_risk_level=doc.tamper_risk_level or "low",
            change_summary=change_summary or f"Forensic state recorded (Risk: {(doc.tamper_risk_level or 'low').upper()} {doc.tamper_risk_score or 0.0}/100)",
            created_by=user_id,
            created_at=datetime.utcnow(),
        )
        db.session.add(ver)
        db.session.commit()
        return ver
    except Exception:
        db.session.rollback()
        return None


def get_document_version_history(doc_id: int) -> List[Dict[str, Any]]:
    """
    Builds a chronological Document Version History combining:
    - Stored DocumentVersion snapshots (upload, forensic scans)
    - FieldCorrectionHistory manual value edits
    - VerificationCase compliance decisions
    - Related DuplicateRecord file lineage (prior/subsequent revisions)
    """
    doc = MedicalDocument.query.get(doc_id)
    if not doc:
        return []

    events: List[Dict[str, Any]] = []

    # 1. Explicit DocumentVersion rows
    try:
        rows = DocumentVersion.query.filter_by(document_id=doc_id).order_by(DocumentVersion.version_id.asc()).all()
        for r in rows:
            events.append({
                "version_label": f"v{r.version_number}",
                "event_type": r.event_type,
                "timestamp": r.created_at.strftime("%Y-%m-%d %H:%M:%S") if r.created_at else "",
                "sort_dt": r.created_at or datetime.min,
                "sha256_short": (r.sha256_hash or "")[:16],
                "risk_score": r.tamper_risk_score,
                "risk_level": r.tamper_risk_level,
                "summary": r.change_summary,
                "related_doc_id": doc_id,
            })
    except Exception:
        pass

    # Seed baseline ingestion entry if no initial_upload row exists
    if not any(e["event_type"] == "initial_upload" for e in events):
        events.append({
            "version_label": "v1 (Ingested)",
            "event_type": "initial_upload",
            "timestamp": doc.upload_timestamp.strftime("%Y-%m-%d %H:%M:%S") if doc.upload_timestamp else "",
            "sort_dt": doc.upload_timestamp or datetime.min,
            "sha256_short": (doc.sha256_hash or "")[:16],
            "risk_score": round(doc.tamper_risk_score or 0.0, 1),
            "risk_level": doc.tamper_risk_level or "low",
            "summary": f"Uploaded '{doc.original_filename}' ({doc.file_size_bytes} bytes, {doc.ocr_method or 'Pending OCR'}).",
            "related_doc_id": doc_id,
        })

    # 2. FieldCorrectionHistory edits
    try:
        field_ids = [f.field_id for f in ExtractedField.query.filter_by(document_id=doc_id).all()]
        if field_ids:
            corrs = FieldCorrectionHistory.query.filter(FieldCorrectionHistory.field_id.in_(field_ids)).all()
            for c in corrs:
                events.append({
                    "version_label": "Edit",
                    "event_type": "field_correction",
                    "timestamp": c.changed_at.strftime("%Y-%m-%d %H:%M:%S") if c.changed_at else "",
                    "sort_dt": c.changed_at or datetime.min,
                    "sha256_short": (doc.sha256_hash or "")[:16],
                    "risk_score": round(doc.tamper_risk_score or 0.0, 1),
                    "risk_level": doc.tamper_risk_level or "low",
                    "summary": f"Field #{c.field_id} modified: '{c.old_value}' -> '{c.new_value}' ({c.reason or 'Manual correction'}).",
                    "related_doc_id": doc_id,
                })
    except Exception:
        pass

    # 3. VerificationCase decisions
    try:
        vcases = VerificationCase.query.filter_by(document_id=doc_id).all()
        for vc in vcases:
            events.append({
                "version_label": "Review",
                "event_type": "verification_update",
                "timestamp": vc.created_at.strftime("%Y-%m-%d %H:%M:%S") if vc.created_at else "",
                "sort_dt": vc.created_at or datetime.min,
                "sha256_short": (doc.sha256_hash or "")[:16],
                "risk_score": round(doc.tamper_risk_score or 0.0, 1),
                "risk_level": doc.tamper_risk_level or "low",
                "summary": f"Verification '{vc.decision}' (from '{vc.previous_status}'): {vc.notes or vc.rejection_reason or 'Reviewed'}",
                "related_doc_id": doc_id,
            })
    except Exception:
        pass

    # 4. Related Duplicate / Revision documents
    try:
        dups = DuplicateRecord.query.filter(
            (DuplicateRecord.document_id == doc_id) | (DuplicateRecord.matched_document_id == doc_id)
        ).all()
        seen_other = set()
        for d in dups:
            other_id = d.matched_document_id if d.document_id == doc_id else d.document_id
            if other_id in seen_other:
                continue
            seen_other.add(other_id)
            other = MedicalDocument.query.get(other_id)
            if other:
                events.append({
                    "version_label": f"Doc #{other_id}",
                    "event_type": "linked_revision",
                    "timestamp": other.upload_timestamp.strftime("%Y-%m-%d %H:%M:%S") if other.upload_timestamp else "",
                    "sort_dt": other.upload_timestamp or datetime.min,
                    "sha256_short": (other.sha256_hash or "")[:16],
                    "risk_score": round(other.tamper_risk_score or 0.0, 1),
                    "risk_level": other.tamper_risk_level or "low",
                    "summary": f"Linked variant '{other.original_filename}' ({d.match_type}, {round(d.similarity_percentage, 1)}% similarity).",
                    "related_doc_id": other_id,
                })
    except Exception:
        pass

    events.sort(key=lambda x: x["sort_dt"], reverse=True)
    for e in events:
        e.pop("sort_dt", None)
    return events


def run_tampering_rules_engine(target_doc_id: int) -> Dict[str, Any]:
    """
    Executes the comprehensive Tampering Detection & Fraud Indicator Rules Engine:
    1. PDF Metadata Analysis
    2. Embedded Font Inconsistency Detection
    3. Image Error Level Analysis (ELA)
    4. Clinical Date & Timeline Validation
    5. Identity & Multi-Modal Duplicate Correlation (Reusing Module 3 without re-duplication)
    6. Calculates explainable Composite Fraud Risk Score (0-100) and risk level.
    7. Persists TamperRecord entries and updates MedicalDocument.
    """
    doc = MedicalDocument.query.get(target_doc_id)
    if not doc:
        raise ValueError(f"Document #{target_doc_id} not found.")

    all_findings: List[Dict[str, Any]] = []

    # Setup directories
    base_upload_dir = os.path.dirname(doc.file_path) if doc.file_path else "private_uploads"
    ela_dir = os.path.join(base_upload_dir, "ela_analysis")
    annotated_dir = os.path.join(base_upload_dir, "annotated_previews")

    # 1. PDF & Image Metadata Analysis
    metadata_findings = analyze_pdf_metadata(doc.file_path)
    all_findings.extend(metadata_findings)
    img_meta_findings = analyze_image_metadata(doc.file_path)
    all_findings.extend(img_meta_findings)

    # 2. Font Inconsistency & Suspicious Text Modification Detection
    font_findings = analyze_font_inconsistencies(doc.file_path)
    all_findings.extend(font_findings)
    text_mod_findings = analyze_suspicious_text_modifications(doc.file_path)
    all_findings.extend(text_mod_findings)

    # 3. Image Error Level Analysis (ELA) & Digital Signature Validation
    ela_rel_path, ela_findings = analyze_image_ela(doc.file_path, ela_dir, doc.document_id)
    all_findings.extend(ela_findings)
    sig_summary, sig_findings = analyze_digital_signatures(doc)
    all_findings.extend(sig_findings)

    # 4. Clinical Date & Timeline Validation
    extracted_fields = ExtractedField.query.filter_by(document_id=doc.document_id).all()
    timeline_findings = validate_dates_and_timeline(extracted_fields, doc.upload_timestamp)
    all_findings.extend(timeline_findings)
    if not timeline_findings:
        has_extracted_dates = any((f.field_category == "date" or "date" in (f.field_name or "")) and (f.display_value or f.extracted_value) for f in extracted_fields)
        if not has_extracted_dates:
            all_findings.append({
                "detection_type": "date_timeline",
                "severity": "info",
                "confidence_score": 0.50,
                "evidence_description": (
                    "Insufficient data - dates not extracted. Chronological sequence verification cannot be evaluated."
                ),
                "page_number": 1,
                "region_coordinates": None,
                "rule_id": "RULE_TIME_INFO",
                "weight": 0.0,
            })

    # 5. Module 3 Duplicate Correlation (Reuse Module 3 Results without duplicate counting!)
    duplicate_records = DuplicateRecord.query.filter(
        (DuplicateRecord.document_id == doc.document_id) |
        (DuplicateRecord.matched_document_id == doc.document_id)
    ).all()

    cross_patient_dups = [d for d in duplicate_records if d.is_cross_patient_duplicate]
    if cross_patient_dups:
        # Determine highest severity duplicate match
        has_exact = any(d.match_type == "exact_sha256" for d in cross_patient_dups)
        has_phash = any(d.match_type == "perceptual_image_hash" for d in cross_patient_dups)
        has_text = any(d.match_type == "text_cosine_similarity" for d in cross_patient_dups)

        if has_exact:
            dup_rec = next(d for d in cross_patient_dups if d.match_type == "exact_sha256")
            all_findings.append({
                "detection_type": "duplicate_collision",
                "severity": "critical",
                "confidence_score": 1.0,
                "evidence_description": (
                    f"CRITICAL CROSS-PATIENT DUPLICATE COLLISION (Module 3 Forensics): Exact cryptographic SHA-256 collision "
                    f"with Document #{dup_rec.matched_document_id if dup_rec.document_id == doc.document_id else dup_rec.document_id}. "
                    f"Identical report submitted across distinct patient records."
                ),
                "page_number": 1,
                "region_coordinates": None,
                "rule_id": "RULE_DUP_01",
                "weight": 45.0,
            })
        elif has_phash:
            dup_rec = next(d for d in cross_patient_dups if d.match_type == "perceptual_image_hash")
            all_findings.append({
                "detection_type": "duplicate_collision",
                "severity": "high",
                "confidence_score": 0.90,
                "evidence_description": (
                    f"Perceptual Image Hash Match Across Patients (Module 3 Forensics): {dup_rec.similarity_percentage}% "
                    f"visual layout match with Document #{dup_rec.matched_document_id if dup_rec.document_id == doc.document_id else dup_rec.document_id}."
                ),
                "page_number": 1,
                "region_coordinates": None,
                "rule_id": "RULE_DUP_02",
                "weight": 35.0,
            })
        elif has_text:
            dup_rec = next(d for d in cross_patient_dups if d.match_type == "text_cosine_similarity")
            all_findings.append({
                "detection_type": "duplicate_collision",
                "severity": "medium",
                "confidence_score": 0.85,
                "evidence_description": (
                    f"Text Cosine Similarity Across Patients (Module 3 Forensics): {dup_rec.similarity_percentage}% "
                    f"clinical text match with Document #{dup_rec.matched_document_id if dup_rec.document_id == doc.document_id else dup_rec.document_id}."
                ),
                "page_number": 1,
                "region_coordinates": None,
                "rule_id": "RULE_DUP_03",
                "weight": 30.0,
            })

    # 6. Fraud Indicator Rules Engine: Deduplicate rule firings and compute Composite Score
    # We maintain unique rule firings so the same evidence is never counted multiple times
    seen_rules = set()
    total_score = 0.0
    for finding in all_findings:
        rule_id = finding.get("rule_id", "GENERAL")
        if rule_id not in seen_rules:
            seen_rules.add(rule_id)
            total_score += finding.get("weight", 0.0)

    # Composite risk score capped at 100.0
    composite_score = min(100.0, round(total_score, 1))

    # Categorize Risk Level (LOW 0 - 25.0 inclusive, MEDIUM 25.01 - 59.9, HIGH >= 60.0)
    if composite_score >= 60.0:
        risk_level = "high"
    elif composite_score > 25.0:
        risk_level = "medium"
    else:
        risk_level = "low"

    # 7. Persistence: Clear previous tamper records for this doc and persist new records
    TamperRecord.query.filter_by(document_id=doc.document_id).delete()

    created_records = []
    for f in all_findings:
        rec = TamperRecord(
            document_id=doc.document_id,
            detection_type=f["detection_type"],
            severity=f["severity"],
            confidence_score=f.get("confidence_score", 1.0),
            evidence_description=f["evidence_description"],
            page_number=f.get("page_number", 1),
            region_coordinates=f.get("region_coordinates"),
            analysis_status="flagged" if f["severity"] in ("high", "critical", "medium") else "info",
        )
        db.session.add(rec)
        created_records.append(rec)

    # Update MedicalDocument risk columns
    doc.tamper_risk_level = risk_level
    doc.tamper_risk_score = composite_score
    doc.tamper_scan_timestamp = datetime.utcnow()
    db.session.commit()

    # 8. Record forensic DocumentVersion snapshot
    record_document_version(
        doc.document_id,
        event_type="forensic_scan",
        change_summary=f"Forensic scan completed: Risk {risk_level.upper()} ({composite_score}/100), {len(created_records)} indicator(s).",
        user_id=doc.uploader_id,
    )

    # 9. Generate annotated preview if bounding boxes exist
    annotated_rel_path = generate_annotated_preview(doc, created_records, annotated_dir)

    return {
        "document_id": doc.document_id,
        "tamper_risk_level": risk_level,
        "tamper_risk_score": composite_score,
        "total_indicators": len(created_records),
        "records": created_records,
        "ela_image_path": ela_rel_path,
        "annotated_preview_path": annotated_rel_path,
        "signature_summary": sig_summary,
    }
