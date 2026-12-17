# MediTrust Platform: Dashboard Section Diagnostic Report

**Date:** 2026-11-21  
**Project Location:** `C:\Users\Dell\Desktop\vscode\Mini_Project`  
**Database File:** `C:\Users\Dell\Desktop\vscode\Mini_Project\meditrust.db`  
**Database Backup:** `C:\Users\Dell\Desktop\vscode\Mini_Project\meditrust.db.backup_dashboard_fix`  

---

## 1. Complete Database Schema (`PRAGMA table_info`)

The database contains 35 user-defined tables. Below is the exact inventory of all tables and columns:

| Table Name | Column Definitions |
| :--- | :--- |
| **`abha_profiles`** | `abha_id` (INTEGER, PK), `patient_id` (INTEGER), `abha_number` (VARCHAR(20)), `abha_address` (VARCHAR(100)), `is_verified` (BOOLEAN), `kyc_status` (VARCHAR(30)), `full_name` (VARCHAR(150)), `gender` (VARCHAR(20)), `date_of_birth` (DATE), `auth_method` (VARCHAR(30)), `linked_at` (DATETIME) |
| **`analysis_results`** | `analysis_id` (INTEGER, PK), `document_id` (INTEGER), `patient_id` (INTEGER), `internal_reference` (TEXT), `risk_score` (REAL), `risk_level` (TEXT), `review_status` (TEXT), `created_at` (TIMESTAMP) |
| **`audit_trail_logs`** | `log_id` (INTEGER, PK), `user_id` (INTEGER), `action_type` (VARCHAR(60)), `details` (TEXT), `ip_address` (VARCHAR(45)), `timestamp` (DATETIME) |
| **`billing_audit_records`** | `audit_id` (INTEGER, PK), `bill_doc_id` (INTEGER), `prescription_doc_id` (INTEGER), `lab_doc_id` (INTEGER), `patient_id` (INTEGER), `total_billed_amount` (FLOAT), `calculated_sum_amount` (FLOAT), `math_discrepancy_amount` (FLOAT), `math_valid` (BOOLEAN), `line_items_count` (INTEGER), `duplicate_items_count` (INTEGER), `unprescribed_items_count` (INTEGER), `unperformed_lab_items_count` (INTEGER), `unbundled_items_count` (INTEGER), `discrepancy_score` (FLOAT), `audit_status` (VARCHAR(30)), `line_items_json` (TEXT), `findings_json` (TEXT), `audited_at` (DATETIME) |
| **`biomarker_trajectory_alerts`** | `alert_id` (INTEGER, PK), `patient_id` (INTEGER), `analyte_name` (VARCHAR(100)), `alert_type` (VARCHAR(50)), `severity` (VARCHAR(30)), `initial_value` (FLOAT), `latest_value` (FLOAT), `velocity_per_day` (FLOAT), `clinical_interpretation` (TEXT), `is_dismissed` (BOOLEAN), `detected_at` (DATETIME) |
| **`clinical_nlp_entities`** | `entity_id` (INTEGER, PK), `document_id` (INTEGER), `entity_category` (VARCHAR(50)), `entity_text` (VARCHAR(255)), `start_char` (INTEGER), `end_char` (INTEGER), `confidence` (FLOAT), `standard_code` (VARCHAR(50)), `attributes_json` (JSON), `created_at` (DATETIME) |
| **`consent_access_logs`** | `log_id` (INTEGER, PK), `consent_id` (INTEGER), `document_id` (INTEGER), `accessor_ip` (VARCHAR(45)), `accessor_agent` (VARCHAR(255)), `action` (VARCHAR(50)), `accessed_at` (DATETIME) |
| **`doctor_registry_entries`** | `doctor_id` (INTEGER, PK), `reg_number` (VARCHAR(64)), `full_name` (VARCHAR(150)), `qualification` (VARCHAR(100)), `specialty` (VARCHAR(100)), `state_council` (VARCHAR(100)), `registration_year` (INTEGER), `status` (VARCHAR(32)), `hospital_affiliation` (VARCHAR(200)), `created_at` (DATETIME) |
| **`document_classification_records`** | `record_id` (INTEGER, PK), `document_id` (INTEGER), `predicted_type` (VARCHAR(60)), `confidence_score` (FLOAT), `second_predicted_type` (VARCHAR(60)), `second_confidence` (FLOAT), `features_matched` (JSON), `scores_distribution` (JSON), `is_confirmed` (BOOLEAN), `is_overridden` (BOOLEAN), `confirmed_type` (VARCHAR(60)), `reviewer_id` (INTEGER), `classified_at` (DATETIME), `reviewed_at` (DATETIME) |
| **`document_code_tags`** | `tag_id` (INTEGER, PK), `document_id` (INTEGER), `field_id` (INTEGER), `concept_id` (INTEGER), `code_system` (VARCHAR(50)), `code` (VARCHAR(50)), `display_name` (VARCHAR(255)), `matched_text` (VARCHAR(255)), `match_confidence` (FLOAT), `tag_type` (VARCHAR(50)), `tagged_at` (DATETIME) |
| **`document_digital_certificates`** | `certificate_id` (INTEGER, PK), `document_id` (INTEGER), `verification_token` (VARCHAR(100)), `signature_algorithm` (VARCHAR(50)), `digital_signature` (TEXT), `issuer_name` (VARCHAR(150)), `issued_at` (DATETIME), `expires_at` (DATETIME), `is_revoked` (BOOLEAN), `revocation_reason` (TEXT), `qr_payload_json` (TEXT), `qr_image_relative_path` (VARCHAR(500)) |
| **`document_risk_evaluations`** | `evaluation_id` (INTEGER, PK), `document_id` (INTEGER), `patient_id` (INTEGER), `risk_score` (FLOAT), `risk_level` (VARCHAR(30)), `tamper_subscore` (FLOAT), `duplicate_subscore` (FLOAT), `timeline_subscore` (FLOAT), `consistency_subscore` (FLOAT), `billing_subscore` (FLOAT), `clinical_data_quality_subscore` (FLOAT), `indicators_json` (JSON), `clinical_findings_json` (JSON), `recommendations_json` (JSON), `evaluated_at` (DATETIME) |
| **`duplicate_records`** | `dup_id` (INTEGER, PK), `document_id` (INTEGER), `matched_document_id` (INTEGER), `match_type` (VARCHAR(50)), `similarity_percentage` (FLOAT), `is_cross_patient_duplicate` (BOOLEAN), `evidence_text` (TEXT), `status` (VARCHAR(30)), `detected_at` (DATETIME) |
| **`ela_forensic_records`** | `record_id` (INTEGER, PK), `document_id` (INTEGER), `mean_error_level` (FLOAT), `max_error_level` (FLOAT), `anomaly_score` (FLOAT), `is_tampered` (BOOLEAN), `tampered_regions_count` (INTEGER), `heatmap_path` (VARCHAR(255)), `analyzed_at` (DATETIME) |
| **`email_otps`** | `otp_id` (INTEGER, PK), `user_id` (INTEGER), `otp_code` (VARCHAR(10)), `purpose` (VARCHAR(50)), `expires_at` (DATETIME), `is_used` (BOOLEAN), `attempts` (INTEGER), `created_at` (DATETIME) |
| **`extracted_fields`** | `field_id` (INTEGER, PK), `document_id` (INTEGER), `field_category` (VARCHAR(50)), `field_name` (VARCHAR(100)), `field_label` (VARCHAR(150)), `extracted_value` (TEXT), `corrected_value` (TEXT), `unit` (VARCHAR(50)), `reference_range` (VARCHAR(100)), `confidence` (FLOAT), `is_corrected` (BOOLEAN), `corrected_by` (INTEGER), `corrected_at` (DATETIME) |
| **`fhir_export_logs`** | `log_id` (INTEGER, PK), `document_id` (INTEGER), `patient_id` (INTEGER), `fhir_resource_type` (VARCHAR(50)), `fhir_bundle_json` (JSON), `exported_by_user_id` (INTEGER), `exported_at` (DATETIME) |
| **`field_correction_history`** | `history_id` (INTEGER, PK), `field_id` (INTEGER), `old_value` (TEXT), `new_value` (TEXT), `changed_by` (INTEGER), `changed_at` (DATETIME), `reason` (TEXT) |
| **`forensic_image_analyses`** | `analysis_id` (INTEGER, PK), `document_id` (INTEGER), `copy_move_matches_count` (INTEGER), `copy_move_detected` (BOOLEAN), `noise_inconsistency_score` (FLOAT), `resampling_detected` (BOOLEAN), `composite_image_tamper_score` (FLOAT), `tamper_risk_level` (VARCHAR(30)), `forensic_heatmap_relative_path` (VARCHAR(255)), `detected_regions_json` (JSON), `analysis_details_json` (JSON), `analyzed_at` (DATETIME) |
| **`health_measurements`** | `measurement_id` (INTEGER, PK), `patient_id` (INTEGER), `measurement_type` (TEXT), `value` (REAL), `secondary_value` (REAL), `unit` (TEXT), `context` (TEXT), `recorded_at` (TIMESTAMP), `uploaded_at` (TIMESTAMP), `source_document_id` (INTEGER) |
| **`hospital_registry_entries`** | `hospital_id` (INTEGER, PK), `rohini_id` (VARCHAR(32)), `hospital_name` (VARCHAR(150)), `facility_type` (VARCHAR(64)), `city` (VARCHAR(64)), `state` (VARCHAR(64)), `pincode` (VARCHAR(16)), `status` (VARCHAR(32)), `accreditation` (VARCHAR(64)), `created_at` (DATETIME) |
| **`insurance_claims`** | `claim_id` (INTEGER, PK), `claim_number` (VARCHAR(64)), `patient_id` (INTEGER), `policy_number` (VARCHAR(64)), `insurer_name` (VARCHAR(128)), `claimed_amount` (FLOAT), `approved_amount` (FLOAT), `bill_document_id` (INTEGER), `discharge_document_id` (INTEGER), `adjudication_status` (VARCHAR(32)), `fraud_risk_score` (FLOAT), `adjudication_notes` (TEXT), `submitted_at` (DATETIME), `adjudicated_at` (DATETIME), `adjudicated_by` (INTEGER) |
| **`lab_delta_check_logs`** | `check_id` (INTEGER, PK), `patient_id` (INTEGER), `current_document_id` (INTEGER), `previous_document_id` (INTEGER), `biomarker_name` (VARCHAR(100)), `current_value` (FLOAT), `previous_value` (FLOAT), `unit` (VARCHAR(30)), `hours_elapsed` (FLOAT), `delta_percentage` (FLOAT), `is_delta_violation` (BOOLEAN), `violation_severity` (VARCHAR(30)), `clinical_note` (TEXT), `created_at` (DATETIME) |
| **`lab_facilities`** | `facility_id` (INTEGER, PK), `name` (VARCHAR(150)), `license_number` (VARCHAR(100)), `accreditation_status` (VARCHAR(50)), `city` (VARCHAR(100)), `state` (VARCHAR(100)), `contact_email` (VARCHAR(150)), `quality_score` (FLOAT), `total_reports_processed` (INTEGER), `total_flags_count` (INTEGER), `is_trusted` (BOOLEAN), `created_at` (DATETIME) |
| **`login_activities`** | `activity_id` (INTEGER, PK), `user_id` (INTEGER), `username_attempted` (VARCHAR(100)), `ip_address` (VARCHAR(45)), `user_agent` (VARCHAR(255)), `status` (VARCHAR(30)), `timestamp` (DATETIME) |
| **`medical_concept_mappings`** | `concept_id` (INTEGER, PK), `raw_term` (VARCHAR(200)), `canonical_name` (VARCHAR(200)), `standard_system` (VARCHAR(50)), `code` (VARCHAR(50)), `display_name` (VARCHAR(255)), `category` (VARCHAR(50)), `reference_unit` (VARCHAR(50)), `reference_range` (VARCHAR(100)), `confidence` (FLOAT), `is_verified` (BOOLEAN), `created_at` (DATETIME) |
| **`medical_documents`** | `document_id` (INTEGER, PK), `patient_id` (INTEGER), `uploader_id` (INTEGER), `document_type` (VARCHAR(50)), `original_filename` (VARCHAR(255)), `stored_filename` (VARCHAR(255)), `file_path` (VARCHAR(500)), `file_size_bytes` (INTEGER), `mime_type` (VARCHAR(100)), `sha256_hash` (VARCHAR(64)), `phash` (VARCHAR(64)), `upload_status` (VARCHAR(30)), `processing_status` (VARCHAR(30)), `processing_error` (TEXT), `ocr_method` (VARCHAR(50)), `average_confidence` (FLOAT), `extracted_text_raw` (TEXT), `page_count` (INTEGER), `upload_timestamp` (DATETIME), `tamper_risk_level` (VARCHAR(30)), `tamper_risk_score` (FLOAT), `tamper_scan_timestamp` (DATETIME), `unified_risk_score` (FLOAT), `unified_risk_level` (VARCHAR(30)), `risk_evaluated_at` (DATETIME), `verification_status` (VARCHAR(30)), `verified_by` (INTEGER), `verified_at` (DATETIME), `rejection_reason` (TEXT), `reviewer_notes` (TEXT) |
| **`ml_fraud_predictions`** | `prediction_id` (INTEGER, PK), `document_id` (INTEGER), `fraud_probability` (FLOAT), `risk_band` (VARCHAR(20)), `verdict` (VARCHAR(30)), `model_version` (VARCHAR(50)), `feature_vector` (JSON), `top_risk_drivers` (JSON), `evaluated_at` (DATETIME) |
| **`multilingual_ocr_records`** | `record_id` (INTEGER, PK), `document_id` (INTEGER), `detected_languages` (VARCHAR(100)), `primary_language` (VARCHAR(50)), `script_distribution` (JSON), `original_vernacular_text` (TEXT), `translated_normalized_text` (TEXT), `extracted_vernacular_concepts` (JSON), `processed_at` (DATETIME) |
| **`notifications`** | `notif_id` (INTEGER, PK), `user_id` (INTEGER), `title` (VARCHAR(150)), `message` (TEXT), `category` (VARCHAR(50)), `is_read` (BOOLEAN), `link_url` (VARCHAR(255)), `created_at` (DATETIME) |
| **`patient_consent_directives`** | `consent_id` (INTEGER, PK), `patient_id` (INTEGER), `requester_entity` (VARCHAR(150)), `purpose` (VARCHAR(100)), `document_ids` (JSON), `access_token` (VARCHAR(100)), `status` (VARCHAR(30)), `valid_from` (DATETIME), `valid_until` (DATETIME), `created_at` (DATETIME) |
| **`patients`** | `patient_id` (INTEGER, PK), `user_id` (INTEGER), `global_pid` (VARCHAR(50)), `full_name` (VARCHAR(150)), `date_of_birth` (DATE), `gender` (VARCHAR(20)), `blood_group` (VARCHAR(10)), `phone` (VARCHAR(20)), `allergies` (TEXT), `chronic_conditions` (TEXT), `emergency_contact` (VARCHAR(100)), `created_at` (DATETIME) |
| **`prescription_consistency_records`** | `check_id` (INTEGER, PK), `prescription_doc_id` (INTEGER), `clinical_doc_id` (INTEGER), `patient_id` (INTEGER), `patient_match_status` (VARCHAR(30)), `patient_similarity_pct` (FLOAT), `timeline_status` (VARCHAR(30)), `days_difference` (INTEGER), `tests_requested_count` (INTEGER), `tests_completed_count` (INTEGER), `tests_matched_count` (INTEGER), `consistency_score` (FLOAT), `consistency_status` (VARCHAR(30)), `findings_json` (TEXT), `checked_at` (DATETIME) |
| **`qr_scan_verification_logs`** | `scan_id` (INTEGER, PK), `document_id` (INTEGER), `scanned_by` (INTEGER), `verification_status` (VARCHAR(50)), `is_valid` (BOOLEAN), `qr_payload_raw` (TEXT), `discrepancies_found` (TEXT), `scanned_at` (DATETIME) |
| **`registry_verification_audits`** | `audit_id` (INTEGER, PK), `document_id` (INTEGER), `doctor_name_extracted` (VARCHAR(128)), `doctor_reg_extracted` (VARCHAR(64)), `doctor_status` (VARCHAR(32)), `hospital_name_extracted` (VARCHAR(128)), `rohini_id_extracted` (VARCHAR(32)), `hospital_status` (VARCHAR(32)), `fraud_risk_score` (FLOAT), `verification_notes` (TEXT), `verified_at` (DATETIME) |
| **`report_comparisons`** | `comparison_id` (INTEGER, PK), `patient_id` (INTEGER), `base_doc_id` (INTEGER), `target_doc_id` (INTEGER), `performed_by` (INTEGER), `summary_text` (TEXT), `significant_changes_count` (INTEGER), `created_at` (DATETIME) |
| **`reviewer_sla_logs`** | `log_id` (INTEGER, PK), `document_id` (INTEGER), `reviewer_id` (INTEGER), `assigned_at` (DATETIME), `resolved_at` (DATETIME), `turnaround_hours` (FLOAT), `sla_threshold_hours` (FLOAT), `sla_status` (VARCHAR(32)), `resolution_action` (VARCHAR(32)) |
| **`tamper_records`** | `tamper_id` (INTEGER, PK), `document_id` (INTEGER), `detection_type` (VARCHAR(60)), `severity` (VARCHAR(20)), `confidence_score` (FLOAT), `evidence_description` (TEXT), `page_number` (INTEGER), `region_coordinates` (TEXT), `analysis_status` (VARCHAR(30)), `detected_at` (DATETIME) |
| **`users`** | `user_id` (INTEGER, PK), `username` (VARCHAR(100)), `email` (VARCHAR(150)), `password_hash` (VARCHAR(255)), `role` (VARCHAR(50)), `full_name` (VARCHAR(150)), `hospital_name` (VARCHAR(150)), `is_active` (BOOLEAN), `created_at` (DATETIME), `last_login_at` (DATETIME), `failed_login_attempts` (INTEGER), `lockout_until` (DATETIME) |
| **`verification_cases`** | `case_id` (INTEGER, PK), `document_id` (INTEGER), `reviewer_id` (INTEGER), `previous_status` (VARCHAR(30)), `decision` (VARCHAR(30)), `notes` (TEXT), `rejection_reason` (TEXT), `created_at` (DATETIME) |
| **`xai_explanation_records`** | `explanation_id` (INTEGER, PK), `document_id` (INTEGER), `base_value` (FLOAT), `final_predicted_risk` (FLOAT), `feature_attributions` (TEXT), `decision_tree_path` (TEXT), `clinical_narrative` (TEXT), `generated_at` (DATETIME) |

---

## 2. Dashboard, My-Analyses, and Health-Manager Query Inventory & Schema Diff

### A. Route: `GET /my-analyses`
- **Query Executed (`app.py:2202`):**
  ```sql
  SELECT
      d.internal_reference,
      d.created_at,
      a.analysis_id,
      a.risk_score,
      a.risk_level,
      a.review_status
  FROM medical_documents AS d
  JOIN analysis_results AS a ON a.document_id = d.document_id
  JOIN patients AS p ON p.patient_id = d.patient_id
  WHERE p.user_id = %s
  ORDER BY d.created_at DESC
  ```
- **Schema Mismatches in `medical_documents`:**
  - `d.internal_reference`: **MISSING** in `medical_documents`.
  - `d.created_at`: **MISSING** in `medical_documents` (`upload_timestamp` is present instead).

### B. Route: `GET /my-documents`
- **Query Executed (`app.py:2257`):**
  ```sql
  SELECT
      d.document_id,
      d.internal_reference,
      d.report_number,
      d.document_type,
      d.report_date,
      d.created_at,
      a.analysis_id,
      a.risk_score,
      a.risk_level,
      a.review_status
  FROM medical_documents AS d
  INNER JOIN patients AS p ON p.patient_id = d.patient_id
  LEFT JOIN analysis_results AS a ON a.document_id = d.document_id
  WHERE p.user_id = %s
  ORDER BY d.created_at DESC
  ```
- **Schema Mismatches in `medical_documents`:**
  - `d.internal_reference`: **MISSING**.
  - `d.report_number`: **MISSING**.
  - `d.report_date`: **MISSING**.
  - `d.created_at`: **MISSING** (`upload_timestamp` exists).

### C. Route: `GET /my-analyses/<int:analysis_id>`
- **Query Executed (`app.py:2316`):**
  ```sql
  SELECT
      d.internal_reference,
      d.created_at,
      a.analysis_id,
      a.extracted_data,
      a.risk_score,
      a.risk_level,
      a.review_status,
      a.findings
  FROM analysis_results AS a
  JOIN medical_documents AS d ON d.document_id = a.document_id
  JOIN patients AS p ON p.patient_id = d.patient_id
  WHERE a.analysis_id = %s AND p.user_id = %s
  ```
- **Schema Mismatches in `analysis_results`:**
  - `a.extracted_data`: **MISSING**.
  - `a.findings`: **MISSING**.
- **Query Executed (`app.py:2370`):**
  ```sql
  SELECT hospital_id, hospital_name, city
  FROM hospitals
  WHERE is_demo = TRUE
  ORDER BY hospital_name
  ```
- **Schema Mismatch:** Table **`hospitals`** does not exist.

### D. Route: `GET /health-manager/sleep`
- **Query Executed (`app.py:1462`):**
  ```sql
  SELECT
      measurement_id, measurement_type, value, secondary_value, unit,
      context, recorded_at, ended_at, awake_minutes, uploaded_at
  FROM health_measurements
  WHERE patient_id = %s AND measurement_type = 'sleep_duration'
  ORDER BY recorded_at DESC, uploaded_at DESC
  ```
- **Schema Mismatches in `health_measurements`:**
  - `ended_at`: **MISSING**.
  - `awake_minutes`: **MISSING**.

### E. Route: `GET /health-manager/history/pdf` & `GET /health-manager/custom-report/pdf`
- **Query Executed (`app.py:1718`):**
  - Selects `ended_at` and `awake_minutes` from `health_measurements`.
- **Schema Mismatch:** Missing `ended_at` and `awake_minutes`.

### F. Route: `GET /hospital-dashboard` & `/request-hospital-access`
- **Query Executed (`app.py:2555`):**
  ```sql
  SELECT ar.request_id, ar.patient_id, ar.document_id, d.internal_reference, ar.status, ar.requested_at, ar.expires_at
  FROM access_requests AS ar
  JOIN medical_documents AS d ON d.document_id = ar.document_id
  WHERE ar.hospital_id = %s
  ```
- **Schema Mismatches:**
  - Table **`access_requests`**: **MISSING**.
  - Column **`users.hospital_id`**: **MISSING**.
  - Column **`medical_documents.stored_file_name`**: **MISSING** (stored as `stored_filename`).

---

## 3. Route Crawl Results Across User Roles

| Role | Route Tested | Status | Root Cause / Note |
| :--- | :--- | :---: | :--- |
| **`patient`** | `/dashboard` | **200** | Renders patient portal with live metrics. |
| **`patient`** | `/my-analyses` | **500** | `OperationalError: no such column: d.internal_reference`. Caught by `mysql.connector.Error` which does not match SQLite exceptions. |
| **`patient`** | `/my-documents` | **500** | `OperationalError: no such column: d.internal_reference`. |
| **`patient`** | `/health-manager` | **200** | Renders main Health Manager portal. |
| **`patient`** | `/health-manager/blood-sugar` | **200** | Functional. |
| **`patient`** | `/health-manager/blood-pressure` | **200** | Functional. |
| **`patient`** | `/health-manager/heart-rate` | **200** | Functional. |
| **`patient`** | `/health-manager/weight` | **200** | Functional. |
| **`patient`** | `/health-manager/sleep` | **500** | `OperationalError: no such column: ended_at` in `health_measurements`. |
| **`patient`** | `/health-manager/temperature` | **200** | Functional. |
| **`patient`** | `/api/dashboard/stats` | **200** | Returns JSON stats. |
| **`admin`** | `/dashboard` | **200** | Renders dashboard. |
| **`admin`** | `/admin/dashboard` | **302** | Redirects to `/auth/admin/dashboard` (Status: 200). |
| **`reviewer`** | `/reviewer/dashboard` | **302** | Redirects to `/auth/reviewer/dashboard` (Status: 200). |
| **`hospital_staff`** | `/hospital/dashboard` | **302** | Redirects to `/auth/hospital/dashboard` (Status: 200). |
| **`lab_staff`** | `/lab/dashboard` | **302** | Redirects to `/auth/lab/dashboard` (Status: 200). |

---

## 4. UI Deficiencies & Other Bugs

1. **Jinja2 Undefined Variable:** `full_name` is referenced bare in `templates/dashboard.html` lines 462 and 466 without guaranteed template injection if `user` object is passed or session key differs.
2. **Deprecated API Warning:** `warning: The fitz API is deprecated, use import pymupdf` emitted during startup from `services/ela_service.py`, `services/image_forensics_service.py`, `services/qr_verification_service.py`, and `generate_test_reports.py`.
3. **Markdown Artifact Wrapping:** `templates/my_analyses.html` starts with ```html on line 1 and ends with ``` on line 378, rendering raw backticks in browser.
4. **Unstyled Health Manager Buttons:** "Download Custom Report" and "Send Report to My Email" buttons in `templates/health_manager.html` have broken/unstyled icons compared to the upper "Download Full History" and "Email Full History" buttons.
5. **No Search/Filter/Pagination in My Analyses:** `templates/my_analyses.html` does not provide dynamic text search, risk level filtering, or pagination controls.
