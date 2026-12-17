import os
import json
from pathlib import Path
import re
from datetime import datetime
from dotenv import load_dotenv

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
env_file = os.path.join(BASE_DIR, ".env")
if os.path.exists(env_file):
    load_dotenv(env_file, override=True)
load_dotenv()

from document_extractor import extract_pdf_text
from document_analyzer import analyze_document, summarize_medical_report
from fraud_detector import analyze_report


def extract_fields_locally(report_text):
    """Extract fields from standard and Sterling Accuris reports."""

    lines = [
        line.strip()
        for line in report_text.splitlines()
        if line.strip()
    ]

    def find_after(label):
        for i, line in enumerate(lines):
            if line.rstrip(":").strip().lower() == label.lower():
                if i + 1 < len(lines):
                    value = lines[i + 1].strip().lstrip(":").strip()
                    if value:
                        return value
        return None

    def find_before(label):
        for i, line in enumerate(lines):
            if line.rstrip(":").strip().lower() == label.lower():
                if i > 0:
                    value = lines[i - 1].strip().lstrip(":").strip()
                    if value:
                        return value
        return None

    # Patient name appears before the Name label in this PDF.
    patient_name = find_before("Name")

    # Client name appears after the Client Name label.
    hospital_name = find_after("Client Name")

    # Find the approved date near its label.
    report_date = None
    for i, line in enumerate(lines):
        if line.rstrip(":").strip().lower() == "approved on":
            for candidate in reversed(lines[max(0, i - 3):i]):
                match = re.search(
                    r"\b\d{1,2}-[A-Za-z]{3}-\d{4}\b",
                    candidate
                )
                if match:
                    try:
                        parsed = datetime.strptime(
                            match.group(), "%d-%b-%Y"
                        )
                        report_date = parsed.strftime("%Y-%m-%d")
                        break
                    except ValueError:
                        pass
            break

    # Collect unique doctor names printed as signatories.
    doctors = []
    for line in lines:
        if re.match(r"(?i)^Dr(?:\.|\s)\s*[A-Z]", line):
            if line not in doctors:
                doctors.append(line)

    # Extract laboratory ID without pretending it is a patient ID.
    lab_id = None
    for i, line in enumerate(lines):
        if line.rstrip(":").strip().lower() == "lab id":
            if i + 1 < len(lines):
                candidate = lines[i + 1].strip().lstrip(":").strip()
                if candidate:
                    lab_id = candidate
            break

    # Reference ID is separate from patient ID and report number.
    reference_match = re.search(
        r"\bMC-\d+\b",
        report_text,
        re.IGNORECASE
    )
    reference_id = (
        reference_match.group(0)
        if reference_match else None
    )

    sterling_results = extract_sterling_test_results(report_text)

    primary_test_name = None
    primary_test_result = None
    if sterling_results:
        primary_test_name = sterling_results[0]["test_name"]
        primary_test_result = f"{sterling_results[0]['result']} {sterling_results[0]['unit']}".strip()

    extracted = {
        "patient_name": patient_name,
        "patient_id": None,
        "hospital_name": hospital_name,
        "report_number": None,
        "report_date": report_date,
        "doctor_name": "; ".join(doctors) if doctors else None,
        "lab_id": lab_id,
        "reference_id": reference_id,
        "test_name": primary_test_name,
        "test_result": primary_test_result,
        "tests": sterling_results,
    }

    required_fields = [
        "patient_name",
        "patient_id",
        "hospital_name",
        "report_number",
        "report_date",
        "doctor_name",
    ]

    extracted["missing_fields"] = [
        field for field in required_fields
        if not extracted.get(field)
    ]

    return extracted


def extract_sterling_test_results(report_text):
    """Extract recognized test results from Sterling Accuris reports."""

    lines = [
        line.strip()
        for line in report_text.splitlines()
        if line.strip()
    ]

    known_test_names = {
        "hemoglobin",
        "rbc count",
        "hematocrit",
        "mcv",
        "mch",
        "mchc",
        "rdw cv",
        "wbc count",
        "neutrophils",
        "lymphocytes",
        "eosinophils",
        "monocytes",
        "basophils",
        "platelet count",
        "mpv",
        "esr",
    }

    results = []
    seen = set()

    for i, test_name in enumerate(lines):
        if test_name.lower() not in known_test_names:
            continue

        unit_index = i + 1

        # Skip an optional high/low flag.
        if unit_index < len(lines) and lines[unit_index].upper() in ("H", "L"):
            unit_index += 1

        if unit_index + 3 >= len(lines):
            continue

        unit = lines[unit_index]
        reference_range = lines[unit_index + 1]

        if not re.search(r"\d", reference_range):
            continue

        for candidate in lines[unit_index + 2:unit_index + 5]:
            if re.fullmatch(r"[-+]?\d+(?:\.\d+)?", candidate):
                key = (test_name.lower(), candidate, unit.lower())
                if key not in seen:
                    results.append({
                        "test_name": test_name,
                        "result": candidate,
                        "value": candidate,
                        "unit": unit,
                        "reference_range": reference_range,
                    })
                    seen.add(key)
                break

    return results


def run_analysis(file_path):
    print("\nStep 1: Extracting document / image text...")
    pages = extract_pdf_text(file_path)

    for page in pages:
        print(
            f"Page {page['page']}: "
            f"{page['method']} "
            f"({len(page['text'])} characters)"
        )

    report_text = "\n\n".join(
        f"[Page {page['page']}]\n{page['text']}"
        for page in pages
    )

    if not report_text.strip() or not any(
        page["text"].strip() for page in pages
    ):
        return {
            "status": "manual_review_required",
            "reason": "No usable text could be extracted.",
            "pages": pages,
        }

    if any(page["needs_review"] for page in pages):
        print("WARNING: At least one page needs manual review.")

    print("\nStep 2: Extracting clinical fields...")
    extracted_data = extract_fields_locally(report_text)
    extraction_method = "local_regex"

    # Always use Gemini AI when available for robust clinical extraction across all formats
    has_api_key = bool(os.getenv("GEMINI_API_KEY"))
    needs_ai = has_api_key and (
        bool(extracted_data.get("missing_fields"))
        or len(extracted_data.get("tests", [])) < 3
        or Path(file_path).suffix.lower() != ".pdf"
    )

    if needs_ai:
        print("Extracting rich clinical data and test batteries via Gemini AI...")
        try:
            ai_data = analyze_document(report_text)
            extraction_method = "Gemini Flash AI"
            print(f"AI Extraction successful!")

            fields_to_merge = [
                "patient_name",
                "patient_id",
                "hospital_name",
                "report_number",
                "report_date",
                "collection_date",
                "doctor_name",
                "age",
                "gender",
                "test_name",
                "test_result",
            ]

            sterling_accuris_format = bool(
                re.search(r"Sterling\s+Accuris", report_text, re.IGNORECASE)
            )

            for field in fields_to_merge:
                if sterling_accuris_format and field in (
                    "patient_id",
                    "report_number",
                ):
                    continue

                if not extracted_data.get(field) and ai_data.get(field):
                    extracted_data[field] = ai_data[field]

            # Merge tests array
            if ai_data.get("tests"):
                if not extracted_data.get("tests"):
                    extracted_data["tests"] = ai_data["tests"]
                else:
                    existing_names = {t["test_name"].lower() for t in extracted_data["tests"] if "test_name" in t}
                    for t in ai_data["tests"]:
                        if t.get("test_name", "").lower() not in existing_names:
                            extracted_data["tests"].append(t)

            if ai_data.get("ai_anomalies"):
                extracted_data["ai_anomalies"] = ai_data["ai_anomalies"]
            if "is_medical_document" in ai_data:
                extracted_data["is_medical_document"] = ai_data["is_medical_document"]

            # Recalculate missing fields after merging.
            required_fields = [
                "patient_name",
                "patient_id",
                "hospital_name",
                "report_number",
                "report_date",
                "doctor_name",
            ]

            extracted_data["missing_fields"] = [
                field for field in required_fields
                if not extracted_data.get(field)
            ]

        except Exception as error:
            print(f"AI providers unavailable: {error}")
            print("Continuing with local extraction.")

    print("\nStep 3: Running comprehensive fraud checks...")
    fraud_result = analyze_report(extracted_data)

    missing_fields = extracted_data.get("missing_fields") or []
    review_status = fraud_result["review_status"]

    manual_review_required = (
        bool(missing_fields)
        or any(page["needs_review"] for page in pages)
        or review_status == "manual_review_required"
    )

    status = (
        "manual_review_required"
        if manual_review_required
        else "analysis_complete"
    )

    print("\nStep 4: Generating structured AI clinical summary...")
    try:
        summary = summarize_medical_report(extracted_data)
    except Exception:
        summary = None

    return {
        "status": status,
        "source_file": Path(file_path).name,
        "extraction_method": extraction_method,
        "pages": pages,
        "extracted_data": extracted_data,
        "fraud_analysis": fraud_result,
        "fraud_result": fraud_result,
        "summary": summary,
    }


if __name__ == "__main__":
    test_pdf = Path(__file__).parent / "test_documents" / "test_cbc_report.pdf"
    if test_pdf.exists():
        print(f"Running test analysis on {test_pdf}...")
        res = run_analysis(str(test_pdf))
        print(json.dumps(res, indent=2, default=str))
    else:
        pdf_path = input("Enter path to medical PDF: ").strip().strip('"')
        if pdf_path:
            res = run_analysis(pdf_path)
            print(json.dumps(res, indent=2, default=str))
