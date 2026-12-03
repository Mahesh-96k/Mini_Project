import re
from datetime import date, datetime

# Configured physiological and clinical limits for common laboratory tests
TEST_LIMITS = {
    # Hematology
    "hemoglobin": {
        "aliases": ["hemoglobin", "hb", "haemoglobin", "hgb"],
        "min": 0.0,
        "max": 30.0,
        "unit": "g/dL",
        "alt_units": ["g/dl", "gm/dl", "g/100ml", "g%"]
    },
    "wbc": {
        "aliases": ["wbc", "white blood cells", "total leukocyte count", "tlc", "leukocytes"],
        "min": 200.0,
        "max": 200000.0,
        "unit": "/mcL",
        "alt_units": ["/cumm", "cells/cumm", "cells/mcl", "/ul", "x10^3/ul", "k/ul", "/mm3", "cells/mm3"]
    },
    "rbc": {
        "aliases": ["rbc", "red blood cells", "total rbc count", "erythrocytes"],
        "min": 0.5,
        "max": 10.0,
        "unit": "million/mcL",
        "alt_units": ["million/cumm", "x10^6/ul", "mil/mcl", "m/ul", "mil/cumm"]
    },
    "platelets": {
        "aliases": ["platelets", "platelet count", "thrombocytes"],
        "min": 5000.0,
        "max": 2000000.0,
        "unit": "/mcL",
        "alt_units": ["/cumm", "cells/cumm", "lakhs/cumm", "x10^3/ul", "k/ul", "/ul", "/mm3"]
    },
    "hematocrit": {
        "aliases": ["hematocrit", "packed cell volume", "pcv", "hct"],
        "min": 5.0,
        "max": 75.0,
        "unit": "%",
        "alt_units": ["percent", "vol%"]
    },

    # Glycemic
    "fasting blood sugar": {
        "aliases": ["fasting blood sugar", "fbs", "glucose fasting", "blood sugar fasting"],
        "min": 10.0,
        "max": 1500.0,
        "unit": "mg/dL",
        "alt_units": ["mg/dl", "mg%", "mg/100ml", "mmol/l"]
    },
    "post-meal blood sugar": {
        "aliases": ["post-meal blood sugar", "ppbs", "glucose post prandial", "blood sugar pp"],
        "min": 10.0,
        "max": 1500.0,
        "unit": "mg/dL",
        "alt_units": ["mg/dl", "mg%", "mg/100ml", "mmol/l"]
    },
    "random blood sugar": {
        "aliases": ["random blood sugar", "rbs", "glucose random"],
        "min": 10.0,
        "max": 1500.0,
        "unit": "mg/dL",
        "alt_units": ["mg/dl", "mg%", "mg/100ml", "mmol/l"]
    },
    "hba1c": {
        "aliases": ["hba1c", "glycated hemoglobin", "glycohemoglobin"],
        "min": 2.0,
        "max": 25.0,
        "unit": "%",
        "alt_units": ["percent"]
    },

    # Renal & Metabolic
    "serum creatinine": {
        "aliases": ["serum creatinine", "creatinine"],
        "min": 0.1,
        "max": 30.0,
        "unit": "mg/dL",
        "alt_units": ["mg/dl", "umol/l", "mg/100ml"]
    },
    "blood urea": {
        "aliases": ["blood urea", "urea", "blood urea nitrogen", "bun"],
        "min": 1.0,
        "max": 300.0,
        "unit": "mg/dL",
        "alt_units": ["mg/dl", "mg/100ml", "mmol/l"]
    },
    "uric acid": {
        "aliases": ["uric acid", "serum uric acid"],
        "min": 0.5,
        "max": 30.0,
        "unit": "mg/dL",
        "alt_units": ["mg/dl", "mg/100ml", "umol/l"]
    },

    # Hepatic & Liver Enzymes
    "total bilirubin": {
        "aliases": ["total bilirubin", "bilirubin total", "serum bilirubin"],
        "min": 0.05,
        "max": 50.0,
        "unit": "mg/dL",
        "alt_units": ["mg/dl", "mg/100ml", "umol/l"]
    },
    "direct bilirubin": {
        "aliases": ["bilirubin direct", "direct bilirubin", "conjugated bilirubin"],
        "min": 0.01,
        "max": 30.0,
        "unit": "mg/dL",
        "alt_units": ["mg/dl", "mg/100ml", "umol/l"]
    },
    "indirect bilirubin": {
        "aliases": ["bilirubin indirect", "indirect bilirubin", "unconjugated bilirubin"],
        "min": 0.01,
        "max": 30.0,
        "unit": "mg/dL",
        "alt_units": ["mg/dl", "mg/100ml", "umol/l"]
    },
    "alt (sgpt)": {
        "aliases": ["alt", "sgpt", "alanine aminotransferase", "alt (sgpt)"],
        "min": 1.0,
        "max": 3000.0,
        "unit": "U/L",
        "alt_units": ["u/l", "iu/l", "ukat/l"]
    },
    "ast (sgot)": {
        "aliases": ["ast", "sgot", "aspartate aminotransferase", "ast (sgot)"],
        "min": 1.0,
        "max": 3000.0,
        "unit": "U/L",
        "alt_units": ["u/l", "iu/l", "ukat/l"]
    },
    "alkaline phosphatase": {
        "aliases": ["alkaline phosphatase", "alp"],
        "min": 5.0,
        "max": 3000.0,
        "unit": "U/L",
        "alt_units": ["u/l", "iu/l"]
    },
    "ggtp": {
        "aliases": ["ggtp", "ggt", "gamma-glutamyl transferase"],
        "min": 1.0,
        "max": 2500.0,
        "unit": "U/L",
        "alt_units": ["u/l", "iu/l"]
    },
    "total protein": {
        "aliases": ["total protein", "protein total"],
        "min": 2.0,
        "max": 15.0,
        "unit": "g/dL",
        "alt_units": ["g/dl", "gm/dl", "g%"]
    },
    "albumin": {
        "aliases": ["albumin", "serum albumin"],
        "min": 1.0,
        "max": 10.0,
        "unit": "g/dL",
        "alt_units": ["g/dl", "gm/dl", "g%"]
    },

    # Lipids
    "total cholesterol": {
        "aliases": ["total cholesterol", "serum cholesterol", "cholesterol"],
        "min": 20.0,
        "max": 1500.0,
        "unit": "mg/dL",
        "alt_units": ["mg/dl", "mg/100ml", "mmol/l"]
    },
    "triglycerides": {
        "aliases": ["triglycerides", "tg", "serum triglycerides"],
        "min": 10.0,
        "max": 3000.0,
        "unit": "mg/dL",
        "alt_units": ["mg/dl", "mg/100ml", "mmol/l"]
    },
    "hdl cholesterol": {
        "aliases": ["hdl cholesterol", "hdl", "high density lipoprotein"],
        "min": 5.0,
        "max": 200.0,
        "unit": "mg/dL",
        "alt_units": ["mg/dl", "mg/100ml", "mmol/l"]
    },
    "ldl cholesterol": {
        "aliases": ["ldl cholesterol", "ldl", "low density lipoprotein"],
        "min": 10.0,
        "max": 1000.0,
        "unit": "mg/dL",
        "alt_units": ["mg/dl", "mg/100ml", "mmol/l"]
    },

    # Electrolytes & Minerals
    "calcium": {
        "aliases": ["calcium", "calcium, total", "serum calcium"],
        "min": 2.0,
        "max": 20.0,
        "unit": "mg/dL",
        "alt_units": ["mg/dl", "mmol/l"]
    },
    "phosphorus": {
        "aliases": ["phosphorus", "serum phosphorus"],
        "min": 0.5,
        "max": 15.0,
        "unit": "mg/dL",
        "alt_units": ["mg/dl", "mmol/l"]
    },
    "sodium": {
        "aliases": ["sodium", "serum sodium"],
        "min": 80.0,
        "max": 200.0,
        "unit": "mEq/L",
        "alt_units": ["meq/l", "mmol/l"]
    },
    "potassium": {
        "aliases": ["potassium", "serum potassium"],
        "min": 1.0,
        "max": 12.0,
        "unit": "mEq/L",
        "alt_units": ["meq/l", "mmol/l"]
    },
    "chloride": {
        "aliases": ["chloride", "serum chloride"],
        "min": 50.0,
        "max": 160.0,
        "unit": "mEq/L",
        "alt_units": ["meq/l", "mmol/l"]
    },

    # Thyroid
    "tsh": {
        "aliases": ["tsh", "thyroid stimulating hormone", "thyrotropin"],
        "min": 0.01,
        "max": 150.0,
        "unit": "uIU/mL",
        "alt_units": ["uiu/ml", "ulu/ml", "miu/l", "uu/ml", "ui/l", "mcu/ml"]
    },
    "t3 total": {
        "aliases": ["t3, total", "t3 total", "triiodothyronine"],
        "min": 0.1,
        "max": 20.0,
        "unit": "ng/mL",
        "alt_units": ["ng/ml", "ng/dl", "nmol/l"]
    },
    "t4 total": {
        "aliases": ["t4, total", "t4 total", "thyroxine"],
        "min": 0.5,
        "max": 40.0,
        "unit": "ug/dL",
        "alt_units": ["ug/dl", "mcg/dl", "nmol/l"]
    }
}


def find_matching_limit_key(name):
    """Resolve test name against known aliases."""
    if not name:
        return None
    name_clean = str(name).strip().lower()

    # Exact matches first
    for standard_key, config in TEST_LIMITS.items():
        if name_clean == standard_key or name_clean in [a.lower() for a in config.get("aliases", [])]:
            return standard_key

    # Specific sub-type prioritizations
    if "direct bilirubin" in name_clean or "bilirubin direct" in name_clean:
        return "direct bilirubin"
    if "indirect bilirubin" in name_clean or "bilirubin indirect" in name_clean:
        return "indirect bilirubin"
    if "bilirubin" in name_clean:
        return "total bilirubin"

    if "alt" in name_clean or "sgpt" in name_clean:
        return "alt (sgpt)"
    if "ast" in name_clean or "sgot" in name_clean:
        return "ast (sgot)"
    if "ggtp" in name_clean or "ggt" in name_clean:
        return "ggtp"
    if "alkaline phosphatase" in name_clean or name_clean == "alp":
        return "alkaline phosphatase"

    if "hdl" in name_clean:
        return "hdl cholesterol"
    if "ldl" in name_clean:
        return "ldl cholesterol"
    if "total cholesterol" in name_clean or ("cholesterol" in name_clean and "hdl" not in name_clean and "ldl" not in name_clean):
        return "total cholesterol"

    if ("fasting" in name_clean and "sugar" in name_clean) or "fbs" in name_clean:
        return "fasting blood sugar"
    if ("post" in name_clean and ("meal" in name_clean or "prandial" in name_clean)) or "ppbs" in name_clean:
        return "post-meal blood sugar"
    if ("random" in name_clean and "sugar" in name_clean) or "rbs" in name_clean:
        return "random blood sugar"

    if "hemoglobin" in name_clean or "haemoglobin" in name_clean or name_clean in ["hb", "hgb"]:
        return "hemoglobin"
    if "hematocrit" in name_clean or "pcv" in name_clean or name_clean == "hct":
        return "hematocrit"

    if "total protein" in name_clean or "protein total" in name_clean:
        return "total protein"
    if "albumin" in name_clean:
        return "albumin"
    if "uric acid" in name_clean:
        return "uric acid"
    if "calcium" in name_clean:
        return "calcium"
    if "phosphorus" in name_clean:
        return "phosphorus"
    if "sodium" in name_clean:
        return "sodium"
    if "potassium" in name_clean:
        return "potassium"
    if "chloride" in name_clean:
        return "chloride"

    if "tsh" in name_clean:
        return "tsh"
    if "t3" in name_clean:
        return "t3 total"
    if "t4" in name_clean:
        return "t4 total"

    # General substring matching
    for standard_key, config in TEST_LIMITS.items():
        aliases = config.get("aliases", [standard_key])
        if any(alias in name_clean for alias in aliases if len(alias) >= 4):
            return standard_key

    return None


def parse_numeric_test_value(raw_val):
    """Extract numeric value and unit from a test result string or number."""
    if raw_val is None:
        return None, None
    if isinstance(raw_val, (int, float)):
        return float(raw_val), ""
    match = re.fullmatch(r"\s*([-+]?\d+(?:\.\d+)?)\s*([A-Za-z/%^0-9]+)?\s*", str(raw_val))
    if not match:
        return None, None
    val = float(match.group(1))
    unit = match.group(2) or ""
    return val, unit


def analyze_report(report):
    """
    Comprehensive multi-pattern clinical laboratory report fraud and integrity screening.
    Evaluates:
    - Priority-wise required identity and provider metadata
    - Chronological consistency and timestamps
    - Biological limits for hematology, biochemistry, and metabolic panels
    - Cross-test physiological correlations (e.g. Hct vs Hgb, Lipid fractions, Glucose vs HbA1c)
    - Structural anomaly signals
    """
    findings = []
    score = 0
    missing_fields = []
    checked_tests_map = {}

    def flag(reason, points, check_category="Integrity Check", severity="medium"):
        nonlocal score
        findings.append({
            "check": check_category,
            "reason": reason,
            "message": reason,
            "points": points,
            "severity": severity
        })
        score += points

    # 1. PRIORITY-WISE REQUIRED FIELDS CHECK
    # High Priority (8 pts): Hospital Name, Patient Name, Report Date (Fundamental clinical provenance)
    # Medium Priority (5 pts): Doctor Name
    # Low Priority (2-3 pts): Report Number, Patient ID (Frequently omitted by small or local walk-in clinics)
    field_priority_map = {
        "patient_name": {"points": 8, "severity": "medium"},
        "patient_id": {"points": 2, "severity": "low"},
        "hospital_name": {"points": 8, "severity": "medium"},
        "report_number": {"points": 3, "severity": "low"},
        "report_date": {"points": 8, "severity": "medium"},
        "doctor_name": {"points": 5, "severity": "low"},
    }

    for field, cfg in field_priority_map.items():
        value = report.get(field)
        if value is None or (isinstance(value, str) and not value.strip()):
            missing_fields.append(field)
            flag(
                f"Missing required field: {field}",
                cfg["points"],
                check_category="Document Completeness",
                severity=cfg["severity"]
            )

    # 2. DATE & CHRONOLOGY CHECKS
    raw_date = report.get("report_date")
    parsed_report_date = None
    if raw_date:
        try:
            # Handle YYYY-MM-DD or DD-MM-YYYY or common formats
            date_str = str(raw_date).strip()
            if re.match(r"^\d{4}-\d{2}-\d{2}", date_str):
                parsed_report_date = datetime.strptime(date_str[:10], "%Y-%m-%d").date()
            elif re.match(r"^\d{2}[-/]\d{2}[-/]\d{4}", date_str):
                parsed_report_date = datetime.strptime(date_str[:10].replace("/", "-"), "%d-%m-%Y").date()
            else:
                parsed_report_date = datetime.strptime(date_str, "%Y-%m-%d").date()

            if parsed_report_date > date.today():
                flag("Report date is in the future", 20, check_category="Chronological Integrity", severity="high")
        except (ValueError, TypeError):
            flag(
                "Report date is invalid or has an unsupported format",
                15,
                check_category="Chronological Integrity"
            )

    # Check specimen collection date vs report authorization date
    raw_collection_date = report.get("collection_date")
    if raw_collection_date and parsed_report_date:
        try:
            col_str = str(raw_collection_date).strip()
            if re.match(r"^\d{4}-\d{2}-\d{2}", col_str):
                parsed_col_date = datetime.strptime(col_str[:10], "%Y-%m-%d").date()
                if parsed_col_date > parsed_report_date:
                    flag(
                        "Specimen collection date is after the report authorization date",
                        25,
                        check_category="Chronological Integrity",
                        severity="high"
                    )
        except (ValueError, TypeError):
            pass

    # 3. REPORT IDENTIFIER FORMAT CHECKS
    report_number = report.get("report_number")
    if isinstance(report_number, str) and report_number.strip():
        if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_-]{2,49}", report_number.strip()):
            flag("Report number has an unusual format", 8, check_category="Identifier Validation", severity="low")

    if report.get("duplicate_report_number") is True:
        flag("Report number matches an existing registered record", 30, check_category="Identifier Validation", severity="high")

    # 4. CLINICAL & BIOLOGICAL LIMITS CHECK
    primary_test_name = report.get("test_name")
    primary_test_result = report.get("test_result")

    all_tests_to_evaluate = []
    if primary_test_name and primary_test_result:
        all_tests_to_evaluate.append({
            "test_name": primary_test_name,
            "value": primary_test_result,
            "is_primary": True
        })

    # Also evaluate all items in tests array if present
    multi_tests = report.get("tests", [])
    if isinstance(multi_tests, list):
        for t in multi_tests:
            if isinstance(t, dict) and t.get("test_name"):
                name = t.get("test_name")
                val_combined = f"{t.get('value', '')} {t.get('unit', '')}".strip()
                if not any(item["test_name"].lower() == name.lower() for item in all_tests_to_evaluate):
                    all_tests_to_evaluate.append({
                        "test_name": name,
                        "value": val_combined,
                        "unit": t.get("unit"),
                        "is_primary": False
                    })

    unit_penalty_points_total = 0

    for test_item in all_tests_to_evaluate:
        t_name = test_item["test_name"]
        t_raw_val = test_item["value"]

        limit_key = find_matching_limit_key(t_name)
        val, unit = parse_numeric_test_value(t_raw_val)

        if val is None:
            if limit_key or test_item.get("is_primary"):
                flag(
                    "Test result is not in an interpretable numeric format",
                    12,
                    check_category="Clinical Validation",
                    severity="low"
                )
            continue

        checked_tests_map[limit_key or t_name.lower().strip()] = val

        if limit_key and limit_key in TEST_LIMITS:
            limits = TEST_LIMITS[limit_key]
            allowed_units = [limits["unit"].lower()] + [u.lower() for u in limits.get("alt_units", [])]

            if unit:
                unit_clean = unit.lower().strip().replace(".", "")
                normalized_allowed = [u.replace(".", "") for u in allowed_units]
                if unit_clean not in normalized_allowed and unit_penalty_points_total < 8:
                    flag(
                        f"Test result unit does not match the configured unit",
                        4,
                        check_category="Clinical Validation",
                        severity="low"
                    )
                    unit_penalty_points_total += 4

            if val < limits["min"] or val > limits["max"]:
                flag(
                    "Test result is outside the configured plausibility limits",
                    25,
                    check_category="Clinical Validation",
                    severity="high"
                )

    # 5. CROSS-TEST BIOLOGICAL CORRELATIONS & PATTERNS
    # A. Hematology Rule of Three (Hematocrit % ≈ 3 × Hemoglobin g/dL ± 25%)
    hgb_val = checked_tests_map.get("hemoglobin")
    hct_val = checked_tests_map.get("hematocrit")
    if hgb_val and hct_val and hgb_val > 0:
        expected_hct = hgb_val * 3.0
        ratio = hct_val / expected_hct
        if ratio < 0.55 or ratio > 1.45:
            flag(
                f"Clinical inconsistency: Hematocrit ({hct_val}%) does not correlate with Hemoglobin ({hgb_val} g/dL). Violates standard hematology correlation.",
                20,
                check_category="Biological Correlation",
                severity="high"
            )

    # B. Lipid Fractions Consistency
    chol_val = checked_tests_map.get("total cholesterol")
    hdl_val = checked_tests_map.get("hdl cholesterol")
    ldl_val = checked_tests_map.get("ldl cholesterol")
    tg_val = checked_tests_map.get("triglycerides")
    if chol_val and hdl_val and ldl_val:
        if hdl_val + ldl_val > chol_val:
            flag(
                f"Lipid panel arithmetic anomaly: Total Cholesterol ({chol_val} mg/dL) is lower than sum of HDL ({hdl_val}) + LDL ({ldl_val}).",
                20,
                check_category="Biological Correlation",
                severity="high"
            )
        elif tg_val and tg_val < 400:
            vldl_calc = tg_val / 5.0
            sum_calc = hdl_val + ldl_val + vldl_calc
            discrepancy = abs(chol_val - sum_calc)
            if discrepancy > 35.0:
                flag(
                    f"Lipid panel arithmetic anomaly: Total Cholesterol ({chol_val} mg/dL) significantly contradicts sum of HDL ({hdl_val}) + LDL ({ldl_val}) + VLDL ({round(vldl_calc, 1)}). Discrepancy: {round(discrepancy, 1)} mg/dL.",
                    20,
                    check_category="Biological Correlation",
                    severity="high"
                )

    # C. Glucose vs HbA1c Biological Inconsistency
    hba1c_val = checked_tests_map.get("hba1c")
    fbs_val = checked_tests_map.get("fasting blood sugar")
    if hba1c_val and fbs_val:
        if hba1c_val >= 10.0 and fbs_val < 70.0:
            flag(
                f"Extreme biological discrepancy: Severely elevated HbA1c ({hba1c_val}%) coexists with low fasting glucose ({fbs_val} mg/dL).",
                25,
                check_category="Biological Correlation",
                severity="high"
            )

    # 6. AI EXTRACTION ANOMALIES & OCR CONFIDENCE
    ai_anomalies = report.get("anomaly_analysis") or []
    if isinstance(ai_anomalies, list):
        for anomaly in ai_anomalies:
            if isinstance(anomaly, dict) and anomaly.get("description"):
                desc = anomaly.get("description", "")
                confidence = float(anomaly.get("confidence", 0.5))
                anomaly_pts = 15 if confidence >= 0.8 else (10 if confidence >= 0.5 else 5)
                flag(desc, anomaly_pts, check_category="AI Anomaly Analysis", severity="medium")

    # Score Clamping
    score = max(0, min(100, score))

    # Risk Level Determination (Supports Title-cased "Low", "Medium", "High")
    if score < 20:
        risk_level = "Low"
    elif score < 50:
        risk_level = "Medium"
    else:
        risk_level = "High"

    # Review Status
    has_high_severity = any(item.get("severity") == "high" for item in findings)
    
    # Missing required field or flags trigger manual review
    if findings:
        review_status = "manual_review_required"
    else:
        review_status = "no_configured_flags"

    return {
        "score": score,
        "risk_score": score,
        "risk_level": risk_level,
        "review_status": review_status,
        "findings": findings,
        "missing_fields": missing_fields,
    }
