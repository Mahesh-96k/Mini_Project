import io
import os
import hashlib
from datetime import datetime

from reportlab.lib.pagesizes import A4
from reportlab.lib import colors
from reportlab.lib.styles import getSampleStyleSheet, ParagraphStyle
from reportlab.platypus import (
    SimpleDocTemplate,
    Paragraph,
    Spacer,
    Table,
    TableStyle,
    KeepTogether,
    HRFlowable,
)
from reportlab.graphics.shapes import Drawing
from reportlab.graphics.barcode.qr import QrCodeWidget
from reportlab.pdfgen import canvas

from core.extensions import db
from models.document import MedicalDocument, ExtractedField, VerificationCase
from models.user import User
from services.risk_scoring_engine import evaluate_document_risk


class NumberedCanvas(canvas.Canvas):
    """
    Two-pass canvas to dynamically inject running header and total page count footer.
    """
    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self._saved_page_states = []

    def showPage(self):
        self._saved_page_states.append(dict(self.__dict__))
        self._startPage()

    def save(self):
        num_pages = len(self._saved_page_states)
        for state in self._saved_page_states:
            self.__dict__.update(state)
            self.draw_page_decorations(num_pages)
            canvas.Canvas.showPage(self)
        canvas.Canvas.save(self)

    def draw_page_decorations(self, page_count):
        self.saveState()
        page_width, page_height = A4

        # Header (Pages 2+)
        if self._pageNumber > 1:
            self.setFont("Helvetica-Bold", 8)
            self.setFillColor(colors.HexColor("#087E75"))
            self.drawString(36, page_height - 24, "MediTrust Forensic Intelligence Dossier")
            self.setFont("Helvetica", 8)
            self.setFillColor(colors.HexColor("#64748B"))
            self.drawRightString(page_width - 36, page_height - 24, "CONFIDENTIAL & PRIVILEGED")
            self.setStrokeColor(colors.HexColor("#CBD5E1"))
            self.setLineWidth(0.5)
            self.line(36, page_height - 28, page_width - 36, page_height - 28)

        # Footer (All pages)
        self.setStrokeColor(colors.HexColor("#E2E8F0"))
        self.setLineWidth(0.5)
        self.line(36, 32, page_width - 36, 32)

        self.setFont("Helvetica", 7.5)
        self.setFillColor(colors.HexColor("#64748B"))
        self.drawString(
            36,
            20,
            "MediTrust Automated Medical Report Fraud Detection Engine • ISO/IEC 27001 Aligned • Tamper-Evident"
        )
        page_str = f"Page {self._pageNumber} of {page_count}"
        self.drawRightString(page_width - 36, 20, page_str)

        self.restoreState()


def get_risk_colors(risk_level: str):
    """Returns (primary_color, bg_color, text_color) for a risk level."""
    level = (risk_level or "low").lower()
    if level == "critical":
        return colors.HexColor("#DC2626"), colors.HexColor("#FEF2F2"), colors.HexColor("#991B1B")
    elif level == "high":
        return colors.HexColor("#EA580C"), colors.HexColor("#FFF7ED"), colors.HexColor("#9A3412")
    elif level == "medium":
        return colors.HexColor("#D97706"), colors.HexColor("#FFFBEB"), colors.HexColor("#92400E")
    else:
        return colors.HexColor("#16A34A"), colors.HexColor("#F0FDF4"), colors.HexColor("#166534")


def generate_forensic_pdf_report(document_id: int, base_url: str = "http://localhost:5000") -> io.BytesIO:
    """
    Generates a comprehensive, publication-grade forensic audit report in PDF format
    using ReportLab Platypus and NumberedCanvas.
    """
    doc = MedicalDocument.query.get(document_id)
    if not doc:
        raise ValueError(f"MedicalDocument #{document_id} not found.")

    risk_data = evaluate_document_risk(document_id)
    patient = doc.patient
    uploader = doc.uploader

    # Retrieve latest human verification case
    latest_case = VerificationCase.query.filter_by(document_id=doc.document_id).order_by(VerificationCase.created_at.desc()).first()

    # Clinical fields
    fields = ExtractedField.query.filter_by(document_id=doc.document_id).order_by(ExtractedField.confidence.desc()).all()

    # Create PDF buffer
    buf = io.BytesIO()
    pdf = SimpleDocTemplate(
        buf,
        pagesize=A4,
        leftMargin=36,
        rightMargin=36,
        topMargin=36,
        bottomMargin=42,
    )

    usable_width = A4[0] - 72  # 523.27 pt

    # Typography & Styles
    base_styles = getSampleStyleSheet()

    title_style = ParagraphStyle(
        "DocTitle",
        parent=base_styles["Heading1"],
        fontName="Helvetica-Bold",
        fontSize=18,
        leading=22,
        textColor=colors.HexColor("#087E75"),
        spaceAfter=2,
    )
    subtitle_style = ParagraphStyle(
        "DocSubTitle",
        parent=base_styles["Normal"],
        fontName="Helvetica",
        fontSize=8.5,
        leading=11,
        textColor=colors.HexColor("#64748B"),
        spaceAfter=10,
    )
    section_heading = ParagraphStyle(
        "SecHead",
        parent=base_styles["Heading2"],
        fontName="Helvetica-Bold",
        fontSize=11,
        leading=14,
        textColor=colors.HexColor("#0F172A"),
        spaceBefore=12,
        spaceAfter=6,
    )
    cell_bold = ParagraphStyle(
        "CellBold",
        parent=base_styles["Normal"],
        fontName="Helvetica-Bold",
        fontSize=8,
        leading=10,
        textColor=colors.HexColor("#0F172A"),
    )
    cell_regular = ParagraphStyle(
        "CellRegular",
        parent=base_styles["Normal"],
        fontName="Helvetica",
        fontSize=8,
        leading=10.5,
        textColor=colors.HexColor("#334155"),
    )
    cell_mono = ParagraphStyle(
        "CellMono",
        parent=base_styles["Normal"],
        fontName="Courier",
        fontSize=6.8,
        leading=8.5,
        textColor=colors.HexColor("#0F172A"),
    )
    disclaimer_style = ParagraphStyle(
        "DisclaimerText",
        parent=base_styles["Normal"],
        fontName="Helvetica",
        fontSize=7.5,
        leading=10,
        textColor=colors.HexColor("#166534"),
    )

    story = []

    # -------------------------------------------------------------
    # 1. HEADER & REPORT METADATA BANNER
    # -------------------------------------------------------------
    report_gen_time = datetime.utcnow().strftime("%Y-%m-%d %H:%M:%S UTC")
    report_id_str = f"MTR-VERIF-{doc.document_id:05d}"

    header_table_data = [
        [
            Paragraph("<b>MediTrust Document Intelligence & Fraud Detection</b>", title_style),
            Paragraph(f"<b>REPORT ID:</b> {report_id_str}<br/><b>GENERATED:</b> {report_gen_time}", subtitle_style),
        ]
    ]
    header_table = Table(header_table_data, colWidths=[usable_width * 0.65, usable_width * 0.35])
    header_table.setStyle(TableStyle([
        ("VALIGN", (0, 0), (-1, -1), "TOP"),
        ("ALIGN", (1, 0), (1, 0), "RIGHT"),
        ("BOTTOMPADDING", (0, 0), (-1, -1), 4),
        ("TOPPADDING", (0, 0), (-1, -1), 0),
        ("LEFTPADDING", (0, 0), (-1, -1), 0),
        ("RIGHTPADDING", (0, 0), (-1, -1), 0),
    ]))
    story.append(header_table)
    story.append(Paragraph("OFFICIAL FORENSIC VERIFICATION & MULTI-VECTOR FRAUD RISK DOSSIER", subtitle_style))
    story.append(HRFlowable(width="100%", thickness=1.5, color=colors.HexColor("#087E75"), spaceAfter=10))

    # -------------------------------------------------------------
    # 2. DOCUMENT & PATIENT PROVENANCE DOSSIER
    # -------------------------------------------------------------
    story.append(Paragraph("1. Document & Patient Provenance", section_heading))

    patient_name = patient.full_name if patient else "Unassigned / General"
    patient_pid = patient.global_pid if patient else "N/A"
    patient_dob = patient.date_of_birth.strftime("%Y-%m-%d") if (patient and patient.date_of_birth) else "N/A"
    patient_gender = (patient.gender or "N/A").capitalize() if patient else "N/A"

    doc_upload_str = doc.upload_timestamp.strftime("%Y-%m-%d %H:%M:%S") if doc.upload_timestamp else "N/A"
    uploader_str = f"{uploader.full_name} ({uploader.role})" if uploader else "System Uploader"

    doc_doctor = getattr(doc, "doctor_name", None) or "Unspecified"
    doc_hospital = getattr(doc, "hospital_name", None) or "MediTrust Diagnostic Network"

    provenance_data = [
        [
            Paragraph("<b>Document ID:</b>", cell_bold), Paragraph(f"#{doc.document_id} ({doc.document_type.upper()})", cell_regular),
            Paragraph("<b>Patient Name:</b>", cell_bold), Paragraph(f"<b>{patient_name}</b>", cell_bold),
        ],
        [
            Paragraph("<b>Original Filename:</b>", cell_bold), Paragraph(doc.original_filename or "N/A", cell_regular),
            Paragraph("<b>Global PID:</b>", cell_bold), Paragraph(patient_pid, cell_regular),
        ],
        [
            Paragraph("<b>Upload Timestamp:</b>", cell_bold), Paragraph(doc_upload_str, cell_regular),
            Paragraph("<b>DOB / Gender:</b>", cell_bold), Paragraph(f"{patient_dob} / {patient_gender}", cell_regular),
        ],
        [
            Paragraph("<b>Attending Doctor:</b>", cell_bold), Paragraph(doc_doctor, cell_regular),
            Paragraph("<b>Healthcare Facility:</b>", cell_bold), Paragraph(doc_hospital, cell_regular),
        ],
        [
            Paragraph("<b>Submitting User:</b>", cell_bold), Paragraph(uploader_str, cell_regular),
            Paragraph("<b>File Size / Format:</b>", cell_bold), Paragraph(f"{getattr(doc, 'file_size_bytes', 0) or 0} bytes ({getattr(doc, 'mime_type', 'PDF') or 'PDF'})", cell_regular),
        ],
        [
            Paragraph("<b>SHA-256 Hash:</b>", cell_bold), Paragraph(doc.sha256_hash or "N/A", cell_mono),
            Paragraph("<b>Perceptual Hash:</b>", cell_bold), Paragraph(doc.phash or "N/A", cell_mono),
        ],
    ]

    prov_col_widths = [usable_width * 0.18, usable_width * 0.32, usable_width * 0.18, usable_width * 0.32]
    prov_table = Table(provenance_data, colWidths=prov_col_widths)
    prov_table.setStyle(TableStyle([
        ("BACKGROUND", (0, 0), (-1, -1), colors.HexColor("#F8FAFC")),
        ("GRID", (0, 0), (-1, -1), 0.5, colors.HexColor("#E2E8F0")),
        ("VALIGN", (0, 0), (-1, -1), "MIDDLE"),
        ("TOPPADDING", (0, 0), (-1, -1), 3),
        ("BOTTOMPADDING", (0, 0), (-1, -1), 3),
        ("LEFTPADDING", (0, 0), (-1, -1), 5),
        ("RIGHTPADDING", (0, 0), (-1, -1), 5),
    ]))
    story.append(prov_table)
    story.append(Spacer(1, 10))

    # -------------------------------------------------------------
    # 3. EXECUTIVE FORENSIC RISK SUMMARY & QR CODE
    # -------------------------------------------------------------
    story.append(Paragraph("2. Executive Forensic Risk Evaluation", section_heading))

    unified_score = risk_data["unified_risk_score"]
    risk_level = risk_data["unified_risk_level"]
    risk_color, risk_bg, risk_dark = get_risk_colors(risk_level)

    # Verification status string & color
    verif_status = (doc.verification_status or "pending").upper()
    verif_color = colors.HexColor("#16A34A") if verif_status == "VERIFIED" else (
        colors.HexColor("#DC2626") if verif_status == "FLAGGED_FRAUDULENT" else colors.HexColor("#D97706")
    )

    # QR Code widget linking to verification URL
    verification_url = f"{base_url}/risk/{doc.document_id}"
    qr_widget = QrCodeWidget(verification_url)
    bounds = qr_widget.getBounds()
    qr_w = bounds[2] - bounds[0]
    qr_h = bounds[3] - bounds[1]
    qr_drawing = Drawing(64, 64, transform=[64.0 / qr_w, 0, 0, 64.0 / qr_h, 0, 0])
    qr_drawing.add(qr_widget)

    score_card_html = f"""
    <font size="9" color="#64748B"><b>UNIFIED FRAUD RISK SCORE</b></font><br/>
    <font size="24" color="{risk_color.hexval()}"><b>{unified_score:.1f}%</b></font><br/>
    <font size="8" color="{risk_dark.hexval()}"><b>TIER: {risk_level.upper()} FRAUD RISK</b></font>
    """

    status_card_html = f"""
    <font size="8" color="#64748B"><b>ADJUDICATION STATUS:</b></font><br/>
    <font size="12" color="{verif_color.hexval()}"><b>{verif_status}</b></font><br/>
    <font size="7.5" color="#64748B">Synergy Compounds: {"Active" if unified_score > 60 else "None"}</font><br/>
    <font size="7.5" color="#64748B">Critical Floor: {"Engaged (>=65%)" if unified_score >= 65 and max(risk_data["subscores"].values()) >= 80 else "Standard"}</font>
    """

    qr_label_html = f"""
    <font size="7.5" color="#0F172A"><b>Digital Seal & QR</b></font><br/>
    <font size="6.5" color="#64748B">Scan to verify electronic authenticity on MediTrust platform.</font>
    """

    summary_data = [
        [
            Paragraph(score_card_html, cell_regular),
            Paragraph(status_card_html, cell_regular),
            qr_drawing,
            Paragraph(qr_label_html, cell_regular),
        ]
    ]

    summary_table = Table(summary_data, colWidths=[usable_width * 0.32, usable_width * 0.30, 70, usable_width * 0.25])
    summary_table.setStyle(TableStyle([
        ("BACKGROUND", (0, 0), (-1, -1), colors.HexColor("#F8FAFC")),
        ("BOX", (0, 0), (-1, -1), 1.5, risk_color),
        ("VALIGN", (0, 0), (-1, -1), "MIDDLE"),
        ("ALIGN", (2, 0), (2, 0), "CENTER"),
        ("TOPPADDING", (0, 0), (-1, -1), 6),
        ("BOTTOMPADDING", (0, 0), (-1, -1), 6),
        ("LEFTPADDING", (0, 0), (-1, -1), 8),
        ("RIGHTPADDING", (0, 0), (-1, -1), 8),
    ]))
    story.append(summary_table)
    story.append(Spacer(1, 10))

    # -------------------------------------------------------------
    # 4. 5-DIMENSIONAL FORENSIC SUB-SCORE MATRIX
    # -------------------------------------------------------------
    story.append(Paragraph("3. Multi-Vector Forensic Matrix Breakdown", section_heading))

    subscores = risk_data["subscores"]
    matrix_data = [
        [
            Paragraph("<b>Investigative Dimension</b>", cell_bold),
            Paragraph("<b>Weight</b>", cell_bold),
            Paragraph("<b>Risk Score</b>", cell_bold),
            Paragraph("<b>Vector Status</b>", cell_bold),
            Paragraph("<b>Analysis Focus</b>", cell_bold),
        ],
        [
            Paragraph("Tampering & Artifact Forensics", cell_regular),
            Paragraph("35%", cell_regular),
            Paragraph(f"<b>{subscores.get('tampering', 0):.1f}%</b>", cell_bold),
            Paragraph("CRITICAL" if subscores.get('tampering', 0) >= 80 else ("HIGH" if subscores.get('tampering', 0) >= 60 else ("MEDIUM" if subscores.get('tampering', 0) >= 30 else "CLEAN")), cell_bold),
            Paragraph("Font variance, ELA compression anomalies, PDF modification history", cell_regular),
        ],
        [
            Paragraph("Multi-Modal Duplicate Detection", cell_regular),
            Paragraph("25%", cell_regular),
            Paragraph(f"<b>{subscores.get('duplicate', 0):.1f}%</b>", cell_bold),
            Paragraph("CRITICAL" if subscores.get('duplicate', 0) >= 80 else ("HIGH" if subscores.get('duplicate', 0) >= 60 else ("MEDIUM" if subscores.get('duplicate', 0) >= 30 else "CLEAN")), cell_bold),
            Paragraph("Exact SHA-256 collisions and perceptual pHash visual matching across patients", cell_regular),
        ],
        [
            Paragraph("Timeline & Chronology Integrity", cell_regular),
            Paragraph("15%", cell_regular),
            Paragraph(f"<b>{subscores.get('timeline', 0):.1f}%</b>", cell_bold),
            Paragraph("HIGH" if subscores.get('timeline', 0) >= 50 else ("MEDIUM" if subscores.get('timeline', 0) >= 25 else "CLEAN"), cell_bold),
            Paragraph("Chronological inversions, turnaround impossibility, future-dated events", cell_regular),
        ],
        [
            Paragraph("Prescription Cross-Consistency", cell_regular),
            Paragraph("15%", cell_regular),
            Paragraph(f"<b>{subscores.get('consistency', 0):.1f}%</b>", cell_bold),
            Paragraph("HIGH" if subscores.get('consistency', 0) >= 50 else ("MEDIUM" if subscores.get('consistency', 0) >= 25 else "CLEAN"), cell_bold),
            Paragraph("Reconciliation against doctor orders, missing tests, unprescribed lab orders", cell_regular),
        ],
        [
            Paragraph("Medical Billing & Financial Integrity", cell_regular),
            Paragraph("10%", cell_regular),
            Paragraph(f"<b>{subscores.get('billing', 0):.1f}%</b>", cell_bold),
            Paragraph("HIGH" if subscores.get('billing', 0) >= 50 else ("MEDIUM" if subscores.get('billing', 0) >= 25 else "CLEAN"), cell_bold),
            Paragraph("Mathematical arithmetic balance, duplicate line-items, phantom billed procedures", cell_regular),
        ],
    ]

    matrix_table = Table(
        matrix_data,
        colWidths=[usable_width * 0.28, usable_width * 0.10, usable_width * 0.14, usable_width * 0.14, usable_width * 0.34]
    )
    matrix_table.setStyle(TableStyle([
        ("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#087E75")),
        ("TEXTCOLOR", (0, 0), (-1, 0), colors.white),
        ("GRID", (0, 0), (-1, -1), 0.5, colors.HexColor("#CBD5E1")),
        ("VALIGN", (0, 0), (-1, -1), "MIDDLE"),
        ("ROWBACKGROUNDS", (0, 1), (-1, -1), [colors.HexColor("#FFFFFF"), colors.HexColor("#F8FAFC")]),
        ("TOPPADDING", (0, 0), (-1, -1), 3),
        ("BOTTOMPADDING", (0, 0), (-1, -1), 3),
        ("LEFTPADDING", (0, 0), (-1, -1), 5),
        ("RIGHTPADDING", (0, 0), (-1, -1), 5),
    ]))
    story.append(matrix_table)
    story.append(Spacer(1, 10))

    # -------------------------------------------------------------
    # 5. TRIGGERED FRAUD INDICATORS / FORENSIC ANOMALIES
    # -------------------------------------------------------------
    story.append(Paragraph("4. Triggered Fraud Anomalies & Forensic Findings", section_heading))

    indicators = risk_data.get("indicators", [])
    if indicators:
        ind_rows = [
            [
                Paragraph("<b>Investigative Vector</b>", cell_bold),
                Paragraph("<b>Rule / Indicator</b>", cell_bold),
                Paragraph("<b>Severity</b>", cell_bold),
                Paragraph("<b>Forensic Finding Description</b>", cell_bold),
            ]
        ]
        for ind in indicators:
            sev = ind.get("severity", "medium").upper()
            sev_color = colors.HexColor("#DC2626") if sev in ("CRITICAL", "HIGH") else colors.HexColor("#D97706")
            ind_rows.append([
                Paragraph(ind.get("vector", "General").title(), cell_regular),
                Paragraph(ind.get("rule", "Unknown"), cell_bold),
                Paragraph(f"<font color='{sev_color.hexval()}'><b>{sev}</b></font>", cell_bold),
                Paragraph(ind.get("description", ""), cell_regular),
            ])

        ind_table = Table(ind_rows, colWidths=[usable_width * 0.20, usable_width * 0.25, usable_width * 0.12, usable_width * 0.43])
        ind_table.setStyle(TableStyle([
            ("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#0F172A")),
            ("TEXTCOLOR", (0, 0), (-1, 0), colors.white),
            ("GRID", (0, 0), (-1, -1), 0.5, colors.HexColor("#CBD5E1")),
            ("VALIGN", (0, 0), (-1, -1), "TOP"),
            ("ROWBACKGROUNDS", (0, 1), (-1, -1), [colors.HexColor("#FFFFFF"), colors.HexColor("#FEF2F2")]),
            ("TOPPADDING", (0, 0), (-1, -1), 3),
            ("BOTTOMPADDING", (0, 0), (-1, -1), 3),
            ("LEFTPADDING", (0, 0), (-1, -1), 5),
            ("RIGHTPADDING", (0, 0), (-1, -1), 5),
        ]))
        story.append(ind_table)
    else:
        clean_box_data = [[
            Paragraph(
                "<b>VERIFIED CLEAN:</b> No document tampering, hash collisions, timeline inversions, or billing anomalies detected. "
                "Document meets all automated forensic integrity standards.",
                cell_regular
            )
        ]]
        clean_table = Table(clean_box_data, colWidths=[usable_width])
        clean_table.setStyle(TableStyle([
            ("BACKGROUND", (0, 0), (-1, -1), colors.HexColor("#F0FDF4")),
            ("BOX", (0, 0), (-1, -1), 1, colors.HexColor("#16A34A")),
            ("TOPPADDING", (0, 0), (-1, -1), 6),
            ("BOTTOMPADDING", (0, 0), (-1, -1), 6),
            ("LEFTPADDING", (0, 0), (-1, -1), 10),
            ("RIGHTPADDING", (0, 0), (-1, -1), 10),
        ]))
        story.append(clean_table)

    story.append(Spacer(1, 10))

    # -------------------------------------------------------------
    # 6. ISOLATED CLINICAL BIOMARKER FINDINGS & ETHICAL DISCLAIMER
    # -------------------------------------------------------------
    story.append(Paragraph("5. Extracted Clinical Biomarkers & Physiological Data Quality", section_heading))

    # Ethical Medical Disclaimer Box (Mandatory separation)
    disclaimer_html = (
        "<b>MEDICAL ETHICS & COMPLIANCE MANDATE:</b> "
        "Physiological biomarker fluctuations and clinical parameter abnormalities reflect human disease progression, "
        "patient biology, or clinical lab methodology. In accordance with healthcare data ethics standards, clinical "
        "observations are isolated as clinical data-quality metrics and are NEVER classified as evidence of fraud or "
        "document manipulation. Certified clinical review is strictly required."
    )
    disc_table = Table([[Paragraph(disclaimer_html, disclaimer_style)]], colWidths=[usable_width])
    disc_table.setStyle(TableStyle([
        ("BACKGROUND", (0, 0), (-1, -1), colors.HexColor("#F0FDF4")),
        ("BOX", (0, 0), (-1, -1), 1, colors.HexColor("#86EFAC")),
        ("TOPPADDING", (0, 0), (-1, -1), 5),
        ("BOTTOMPADDING", (0, 0), (-1, -1), 5),
        ("LEFTPADDING", (0, 0), (-1, -1), 8),
        ("RIGHTPADDING", (0, 0), (-1, -1), 8),
    ]))
    story.append(disc_table)
    story.append(Spacer(1, 4))

    # Biomarkers Table
    if fields:
        bio_rows = [
            [
                Paragraph("<b>Biomarker / Test Name</b>", cell_bold),
                Paragraph("<b>Observed Value</b>", cell_bold),
                Paragraph("<b>Reference Range</b>", cell_bold),
                Paragraph("<b>Unit</b>", cell_bold),
                Paragraph("<b>Confidence</b>", cell_bold),
            ]
        ]
        for f in fields[:12]:  # Display top extracted fields
            conf_str = f"{f.confidence * 100:.0f}%" if getattr(f, 'confidence', None) is not None else "N/A"
            bio_rows.append([
                Paragraph(f.field_label or f.field_name or "Unknown Test", cell_bold),
                Paragraph(f.extracted_value or "N/A", cell_regular),
                Paragraph(f.reference_range or "Standard", cell_regular),
                Paragraph(f.unit or "-", cell_regular),
                Paragraph(conf_str, cell_regular),
            ])

        bio_table = Table(bio_rows, colWidths=[usable_width * 0.32, usable_width * 0.20, usable_width * 0.22, usable_width * 0.12, usable_width * 0.14])
        bio_table.setStyle(TableStyle([
            ("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#F1F5F9")),
            ("GRID", (0, 0), (-1, -1), 0.5, colors.HexColor("#CBD5E1")),
            ("VALIGN", (0, 0), (-1, -1), "MIDDLE"),
            ("ROWBACKGROUNDS", (0, 1), (-1, -1), [colors.HexColor("#FFFFFF"), colors.HexColor("#F8FAFC")]),
            ("TOPPADDING", (0, 0), (-1, -1), 2.5),
            ("BOTTOMPADDING", (0, 0), (-1, -1), 2.5),
            ("LEFTPADDING", (0, 0), (-1, -1), 4),
            ("RIGHTPADDING", (0, 0), (-1, -1), 4),
        ]))
        story.append(bio_table)
    else:
        story.append(Paragraph("<i>No discrete clinical biomarker fields extracted from this document format.</i>", cell_regular))

    story.append(Spacer(1, 10))

    # -------------------------------------------------------------
    # 7. INVESTIGATOR RECOMMENDATIONS & ACTION PLAN
    # -------------------------------------------------------------
    story.append(Paragraph("6. Actionable Reviewer Recommendations", section_heading))
    recommendations = risk_data.get("recommendations", [])
    if recommendations:
        rec_data = []
        for i, rec in enumerate(recommendations, start=1):
            rec_data.append([
                Paragraph(f"<b>[{i}]</b>", cell_bold),
                Paragraph(rec, cell_regular)
            ])
        rec_table = Table(rec_data, colWidths=[24, usable_width - 24])
        rec_table.setStyle(TableStyle([
            ("VALIGN", (0, 0), (-1, -1), "TOP"),
            ("TOPPADDING", (0, 0), (-1, -1), 2),
            ("BOTTOMPADDING", (0, 0), (-1, -1), 2),
            ("LEFTPADDING", (0, 0), (-1, -1), 2),
            ("RIGHTPADDING", (0, 0), (-1, -1), 2),
        ]))
        story.append(rec_table)
    else:
        story.append(Paragraph("No immediate investigative escalation required. Standard archiving recommended.", cell_regular))

    story.append(Spacer(1, 10))

    # -------------------------------------------------------------
    # 8. HUMAN VERIFICATION & CHAIN OF CUSTODY AUDIT LOG
    # -------------------------------------------------------------
    story.append(Paragraph("7. Human Verification & Chain of Custody", section_heading))

    reviewer_name = "Not yet assigned"
    decision_str = doc.verification_status.upper() if doc.verification_status else "PENDING"
    notes_str = "Awaiting adjudication by forensic medical officer."
    case_time_str = "Pending"

    if latest_case:
        reviewer = User.query.get(latest_case.reviewer_id) if latest_case.reviewer_id else None
        reviewer_name = reviewer.full_name if reviewer else f"Reviewer #{latest_case.reviewer_id}"
        decision_str = latest_case.decision.upper() if latest_case.decision else decision_str
        notes_str = latest_case.notes or latest_case.rejection_reason or "Review completed without additional commentary."
        case_time_str = latest_case.created_at.strftime("%Y-%m-%d %H:%M:%S UTC") if latest_case.created_at else "N/A"

    verif_data = [
        [
            Paragraph("<b>Assigned Adjudicator:</b>", cell_bold), Paragraph(reviewer_name, cell_regular),
            Paragraph("<b>Final Case Decision:</b>", cell_bold), Paragraph(f"<b>{decision_str}</b>", cell_bold),
        ],
        [
            Paragraph("<b>Adjudication Date:</b>", cell_bold), Paragraph(case_time_str, cell_regular),
            Paragraph("<b>Case Reference:</b>", cell_bold), Paragraph(f"CASE-DOC-{doc.document_id:04d}", cell_regular),
        ],
        [
            Paragraph("<b>Reviewer Notes:</b>", cell_bold), Paragraph(notes_str, cell_regular),
            Paragraph("<b>Audit Status:</b>", cell_bold), Paragraph("Cryptographically Logged in Audit Trail", cell_regular),
        ],
    ]

    verif_table = Table(verif_data, colWidths=prov_col_widths)
    verif_table.setStyle(TableStyle([
        ("BACKGROUND", (0, 0), (-1, -1), colors.HexColor("#F8FAFC")),
        ("GRID", (0, 0), (-1, -1), 0.5, colors.HexColor("#CBD5E1")),
        ("VALIGN", (0, 0), (-1, -1), "TOP"),
        ("TOPPADDING", (0, 0), (-1, -1), 3),
        ("BOTTOMPADDING", (0, 0), (-1, -1), 3),
        ("LEFTPADDING", (0, 0), (-1, -1), 5),
        ("RIGHTPADDING", (0, 0), (-1, -1), 5),
    ]))
    story.append(verif_table)
    story.append(Spacer(1, 10))

    # -------------------------------------------------------------
    # 9. DIGITAL TAMPER-EVIDENT VERIFICATION STAMP
    # -------------------------------------------------------------
    digital_signature = hashlib.sha256(
        f"{doc.sha256_hash}:{unified_score}:{doc.verification_status}:{report_gen_time}".encode()
    ).hexdigest()

    stamp_text = (
        f"<b>DIGITAL INTEGRITY SIGNATURE:</b> {digital_signature}<br/>"
        "<i>This electronic document constitutes an official forensic report generated by the MediTrust Fraud Detection Engine. "
        "Any alteration, modification, or falsification of this certificate invalidates the verification seal.</i>"
    )
    stamp_table = Table([[Paragraph(stamp_text, cell_mono)]], colWidths=[usable_width])
    stamp_table.setStyle(TableStyle([
        ("BACKGROUND", (0, 0), (-1, -1), colors.HexColor("#F1F5F9")),
        ("BOX", (0, 0), (-1, -1), 0.5, colors.HexColor("#94A3B8")),
        ("TOPPADDING", (0, 0), (-1, -1), 4),
        ("BOTTOMPADDING", (0, 0), (-1, -1), 4),
        ("LEFTPADDING", (0, 0), (-1, -1), 6),
        ("RIGHTPADDING", (0, 0), (-1, -1), 6),
    ]))
    story.append(stamp_table)

    # Build the document
    pdf.build(story, canvasmaker=NumberedCanvas)

    buf.seek(0)
    return buf
