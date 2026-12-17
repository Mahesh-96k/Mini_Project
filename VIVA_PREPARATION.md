# MediTrust: Medical Report & Diagnosis Fraud Detection System
## Comprehensive VTU Project Viva Voce & Technical Defense Manual

**Project Title:** Medical Report and Diagnosis Fraud Detection System  
**Academic Scheme:** Visvesvaraya Technological University (VTU) B.E. / B.Tech Computer Science & Engineering  
**Expanded Platform Scope:** Enterprise Medical Document Intelligence, Verification & Healthcare Analytics Platform (*MediTrust*)  
**Technology Stack:** Python 3.14, Flask, SQLAlchemy ORM, SQLite / PostgreSQL-ready, PyMuPDF, Tesseract OCR, OpenCV, scikit-learn, Chart.js, ReportLab, HL7 FHIR R4, ABDM Sandbox  

---

## 1. Executive Summary & Project Abstract

### Problem Statement
Digital medical reports, laboratory test results, prescriptions, and hospital discharge summaries are increasingly utilized in paperless health systems, health insurance reimbursement claims, and telemedicine consultations. However, digital documents (PDFs and JPEG/PNG scans) are susceptible to malicious tampering:
1. **Financial Fraud:** Inflated charges, billing math discrepancies, fabricated line-items, and phantom billing.
2. **Clinical Fraud:** Manipulated biomarker readings (e.g., HbA1c, fasting blood sugar, creatinine, or lipid profiles altered to pass insurance medical checks or fabricate medical necessity).
3. **Identity Fraud:** Recycling laboratory reports under different patient names, forge practitioner licenses, and claim reimbursements for blacklisted healthcare facilities.
4. **Visual & Forensic Splicing:** Altering diagnostic figures or dates using image editing tools (Photoshop, online PDF editors, copy-move cloning).

### The MediTrust Solution
MediTrust provides an enterprise, multi-modal fraud intelligence platform that shifts fraud detection from manual human spot-checking to an automated, defense-in-depth pipeline. It combines:
- **Layer 1 (Cryptographic & Visual):** SHA-256 exact deduplication and DCT-based Perceptual Hashing (pHash) for cross-patient template recycling detection.
- **Layer 2 (Digital Image Forensics):** Copy-Move Forgery Detection (ORB + Spatial Clustering), second-derivative FFT resampling frequency detection, and block-wise Error Level Analysis (ELA).
- **Layer 3 (Clinical & Mathematical Auditing):** Longitudinal biomarker trend kinetic analysis, LOINC/ICD-10 clinical rule validation, prescription-diagnosis coherence checking, and itemized billing discrepancy verification.
- **Layer 4 (Machine Learning & NLP):** TF-IDF document classification, Random Forest supervised fraud ensemble, and Clinical NLP entity recognition.
- **Layer 5 (National Healthcare Interoperability):** HL7 FHIR R4 standard bundle generation, Ayushman Bharat Digital Mission (ABDM) ABHA Health ID integration, NMC Doctor Registry, and ROHINI Hospital Registry verification.
- **Layer 6 (Governance & Explainability):** Patient-directed tokenized consent gateway and SHAP-style Explainable AI (XAI) feature attribution with decision rule tracing.

---

## 2. Platform Architecture & Data Flow

```
                           +-----------------------------------------------+
                           |          Uploaded Medical Document            |
                           |           (PDF, JPEG, PNG, TIFF)              |
                           +-----------------------+-----------------------+
                                                   |
                        +--------------------------+--------------------------+
                        |                                                     |
                        v                                                     v
          [Stage 1: Multi-Modal Ingestion]                      [Stage 2: Forensic Vision Engine]
          - SHA-256 Checksum Calculation                        - Error Level Analysis (ELA Quality 90)
          - Hybrid OCR (PyMuPDF + Tesseract)                    - Copy-Move Forgery Detection (ORB)
          - Multilingual Script Detection (Indic)               - FFT Resampling Frequency Analysis
          - 64-bit DCT Perceptual Hashing                       - Font Divergence & Metadata Scanner
                        |                                                     |
                        +--------------------------+--------------------------+
                                                   |
                                                   v
                                 [Stage 3: Clinical & Semantic NLP]
                                 - Clinical NLP (ICD-10, RxNorm, LOINC)
                                 - Prescription vs Diagnosis Coherence
                                 - Longitudinal Biomarker Delta Checks
                                 - National Registry Cross-Check (NMC/ROHINI)
                                 - ABHA National Health ID Verification
                                                   |
                                                   v
                                  [Stage 4: Unified Risk Scoring & ML]
                                  - Tabular Multi-Modal Feature Extraction
                                  - Calibrated Random Forest Classifier
                                  - Unified Explainable Risk Aggregator
                                  - Automated Tamper Escalation Engine
                                                   |
                                                   v
                               [Stage 5: Explainable AI & Human Adjudication]
                               - Localized SHAP Feature Attribution Waterfall
                               - Hierarchical Decision Rule Path
                               - Plain-Language Clinical Narrative
                               - Human Verification Queue & SLA Monitor
                                                   |
                                                   v
                              [Stage 6: Interoperability & Secure Exchange]
                              - HL7 FHIR R4 Document Bundle Generator
                              - ABDM Tokenized Patient Consent Gateway
                              - Automated Signed PDF Verification Reports
```

---

## 3. Comprehensive Module Inventory (All 29 Modules)

### Phase 1: Mini Project Foundation (Modules 1–12)
1. **Module 1 (Feature 11, 4): Authentication, 2FA Gmail OTP & RBAC**
   - Secure PBKDF2-SHA256 password hashing, Gmail SMTP 6-digit OTP delivery with 5-minute expiry and cooldown throttling, role-based access control (`admin`, `auditor`, `patient`, `hospital_staff`, `lab_staff`).
2. **Module 2 (Feature 5, 7): Document Upload, Hybrid OCR & Field Correction**
   - Drag-and-drop file upload (PDF/PNG/JPG), secure file storage, SHA-256 calculation, hybrid text extraction (native PyMuPDF text stream with Tesseract OCR fallback), and audited field correction with audit logging.
3. **Module 3 (Feature 4, 6): Advanced Multi-Modal Duplicate Detection**
   - Exact file duplicate detection via cryptographic SHA-256 matching; cross-patient document recycling detection; 64-bit DCT perceptual hashing (pHash) with Hamming distance matching for resized/recompressed scans.
4. **Module 4 (Feature 4, 6): Tampering Detection & Fraud Rules Engine**
   - PDF metadata producer inspection (Photoshop, Canva, PDFedit tampering traces), font typography inconsistency detection, physiological reference range validation, and rule engine escalation to `TamperRecord`.
5. **Module 5 (Feature 12, 11): Human Verification Workflow & Audit Trail**
   - Three-state human-in-the-loop adjudication (`pending`, `verified`, `rejected`), assigned reviewer workflows, immutable append-only audit trail logging (`audit_trail_logs`), and real-time dashboard notifications.
6. **Module 6 (Feature 3): Patient Medical History Timeline & Secure Download**
   - Chronological patient timeline aggregating lab visits, prescriptions, and diagnostic records; interactive biomarker trend sparks; and secure time-stamped document downloads.
7. **Module 7 (Feature 2): Medical Report Comparison Engine**
   - Side-by-side differential cockpit (`/compare/<id1>/<id2>`); absolute ($\Delta$) and percent shift computation across biomarkers; detection of unit mismatches (`mg/dL` vs `mmol/L`) and baseline reference range shifts.
8. **Module 8 (Feature 9): Prescription & Report Consistency Engine**
   - Bi-directional cross-check between doctor prescriptions and diagnostic test records; verifies patient identity consistency, chronological timeline validity (prescription preceding lab test), and test fulfillment.
9. **Module 9 (Feature 8): Medical Billing Discrepancy Detection**
   - Automated itemized charge parsing, mathematical sum reconciliation (`total_billed == sum(line_items)`), duplicate charge detection, and unperformed/unprescribed procedure flagging.
10. **Module 10 (Feature 6): Unified Explainable Risk Scoring Engine**
    - Multi-modal weighted aggregation engine computing a single calibrated fraud risk index (0.0–100.0) across 5 risk dimensions: visual tampering, duplicate similarity, metadata integrity, clinical contradiction, and billing variance.
11. **Module 11 (Feature 1): Interactive Healthcare Analytics Dashboard**
    - Executive analytics command center with Chart.js visualizations: monthly fraud trends, risk distribution doughnut, common tamper vulnerability bar charts, and reviewer KPI metrics.
12. **Module 12 (Feature 10): Automated PDF Verification Report Engine**
    - Automated generation of downloadable official verification certificates using ReportLab, containing cryptographic file hashes, tamper scan breakdowns, clinical findings, and digital QR verification codes.

### Phase 2: Advanced Clinical & Forensics (Modules 13–19)
13. **Module 13 (Feature 13): Laboratory Quality & Calibration Monitoring**
    - Laboratory facility profile registry, delta-check longitudinal kinetics, Westgard multi-rule quality control checks ($1_{3s}$, $2_{2s}$, $R_{4s}$, $4_{1s}$), and laboratory equipment calibration drift tracking.
14. **Module 14 (Feature 14): Insurance Claim Adjudication & Fraud Verification**
    - End-to-end insurance claim adjudication gateway; cross-verifies claimed amounts against medical documentation; automated claim decisions (`APPROVED`, `FLAGGED_FOR_INVESTIGATION`, `REJECTED`).
15. **Module 15 (Feature 15): Medical Terminology & LOINC / ICD-10 Normalization**
    - Clinical vocabulary normalization; maps unstructured laboratory biomarker strings to standard LOINC codes and clinical diagnoses to ICD-10-CM codes.
16. **Module 16 (Feature 16): Secure QR-Code Digital Signature & Document Sealing**
    - HMAC-SHA256 asymmetric-ready cryptographic document sealing; embeds verifiable signed payload into QR codes; public verification route (`/qr/verify/<sig>`).
17. **Module 17 (Feature 17): Longitudinal Biomarker Trend Analysis & Alerts**
    - Time-series tracking of patient biomarkers; physiological velocity checks ($> 30\%$ abrupt shifts); generates kinetic alerts for clinical follow-up without falsely labeling biological variations as fraud.
18. **Module 18 (Feature 18): Advanced Image Forensics, CMFD & Splicing Localization**
    - Computer vision forensics: ORB-based Copy-Move Forgery Detection with spatial vector clustering; high-pass Median Filter Residual (MFR) noise analysis; second-derivative 2D-FFT spectral resampling detection; localized JET heatmap generation.
19. **Module 19 (Feature 19): AI Medical Document Type Classification**
    - Multi-class NLP classifier combining TF-IDF vectorization with Multinomial Naive Bayes ($alpha=0.1$) and clinical lexical boosting across 5 document genres (`lab_report`, `prescription`, `medical_bill`, `discharge_summary`, `radiology_report`).

### Phase 3: Major Project Scale & Standards (Modules 20–29)
20. **Module 20 (Feature 20): Supervised Machine Learning Fraud Risk Classification**
    - 9-dimensional multi-modal tabular feature extraction and Random Forest ensemble classifier with calibrated risk probabilities, risk bands (`LOW`, `MEDIUM`, `HIGH`, `CRITICAL`), and feature importance ranking.
21. **Module 21 (Feature 21): Deep Learning Document Tampering & ELA Heatmap Localization**
    - In-memory JPEG recompression at quality 90, absolute difference amplification ($\times 20$), $32\times 32$ block-wise statistical deviation analysis, localized JET colormap heatmap rendering, and automated tamper escalation.
22. **Module 22 (Feature 22): Clinical NLP & Diagnostic Entity Extraction**
    - Named Entity Recognition (NER) across 6 clinical categories (`DIAGNOSIS`, `MEDICATION`, `OBSERVATION`, `ANATOMICAL_SITE`, `DOSAGE_SIG`, `PROVIDER`); character span offsets; and inline HTML `<mark>` clinical annotation rendering.
23. **Module 23 (Feature 23): HL7 FHIR Interoperability & Medical Record Export**
    - Compiles extracted medical records into standardized HL7 FHIR R4 JSON resources (`Patient`, `Observation`, `MedicationRequest`, `DiagnosticReport`, and master `Bundle`); FHIR schema validator.
24. **Module 24 (Feature 24): ABHA National Health ID Sandbox Integration**
    - Ayushman Bharat Digital Mission (ABDM) sandbox adapter; 14-digit ABHA ID and `@abdm` address verification; OTP authentication (M1/M2/M3 milestones); document-to-ABHA token-sort identity cross-matching with tamper escalation.
25. **Module 25 (Feature 25): National Healthcare Facility & Doctor Registry Cross-Verification**
    - Doctor license verification against National Medical Commission (NMC) and State Medical Councils (SMC); hospital and diagnostic center verification against ROHINI / IIB insurance registry; blacklisted facility detection with instant fraud escalation.
26. **Module 26 (Feature 26): Multilingual Indian Medical Document OCR & Normalization**
    - Multi-script Unicode character detection (Devanagari, Kannada, Tamil, Latin); Indic clinical lexicon mapping over 30 vernacular diagnostic terms; lookahead biomarker numeric extraction; side-by-side bilingual inspector.
27. **Module 27 (Feature 27): Enterprise Platform Analytics, Fraud Heatmaps & SLA Monitoring**
    - Executive command cockpit; facility fraud incidence heatmaps and outlier detection; adjudication turnaround time (TAT) monitoring against 24-hour SLA targets; reviewer productivity metrics; and AI vs human confusion matrix.
28. **Module 28 (Feature 28): Patient Consent Management & Secure Data Exchange Gateway**
    - ABDM / FHIR Consent directive lifecycle (`ACTIVE`, `REVOKED`, `EXPIRED`); time-limited cryptographically tokenized gateway access (`/consent/gateway/...`); granular document scoping; and immutable access audit logging.
29. **Module 29 (Feature 29): Explainable AI (XAI) Feature Attribution & Risk Decision Trees**
    - SHAP-style localized additive feature attribution waterfall ($\Delta\%$ weights across 8 multi-modal pillars); hierarchical if-then decision rule path tracing; and plain-language clinical narrative synthesis for non-technical adjudicators.

---

## 4. Algorithmic & Mathematical Foundations

### 1. Cryptographic vs Perceptual Hashing
- **SHA-256 (Secure Hash Algorithm 256-bit):**
  - Computes an avalanche-sensitive 64-character hexadecimal digest $H(M)$.
  - Any single-bit modification of the file changes $>50\%$ of the output hash.
  - Used for **exact deduplication** and cryptographic integrity sealing.
- **Perceptual Hashing (pHash):**
  - Converts image to $32\times 32$ grayscale, applies Discrete Cosine Transform (DCT):
    $$F(u, v) = \frac{2}{N} C(u) C(v) \sum_{x=0}^{N-1} \sum_{y=0}^{N-1} f(x, y) \cos\left[\frac{(2x+1)u\pi}{2N}\right] \cos\left[\frac{(2y+1)v\pi}{2N}\right]$$
  - Extracts the top-left $8\times 8$ low-frequency DCT coefficients, computes median value, and generates a 64-bit binary hash.
  - Similarity between two reports is computed via **Hamming Distance** $D_H$:
    $$\text{Similarity } (\%) = \left(1 - \frac{D_H}{64}\right) \times 100$$
  - Invariant to image resizing, resolution changes, and minor compression.

### 2. Copy-Move Forgery Detection (CMFD)
- Extracts Oriented FAST and Rotated BRIEF (ORB) keypoints $K = \{k_1, k_2, \dots, k_n\}$ and 256-bit binary descriptors.
- Performs brute-force k-Nearest Neighbor ($k=2$) matching with Lowe's ratio test:
  $$\frac{\|d_i - d_{j1}\|}{\|d_i - d_{j2}\|} < 0.75$$
- Computes spatial displacement vector between matched pairs:
  $$\vec{v} = (x_{j1} - x_i, y_{j1} - y_i), \quad \|\vec{v}\| \ge 90.0\text{ px}$$
- Clusters displacement vectors into spatial bins. If any cluster has $\ge 8$ keypoint pairs with identical displacement vectors, localized **cloned pixel tampering** is confirmed.

### 3. Error Level Analysis (ELA)
- Re-compresses the image in-memory using standard baseline JPEG at known quality level $Q=90$.
- Calculates absolute difference between original and recompressed image:
  $$\Delta(x, y) = |I_{\text{orig}}(x, y) - I_{\text{recomp}}(x, y)| \times 20$$
- Unmodified JPEG scans display uniform error levels across the entire page. Spliced or digitally modified text blocks compress at differing error rates, producing pronounced luminance anomalies in localized $32\times 32$ blocks.

### 4. Explainable AI (XAI) Additive Feature Attribution
- Explains final predicted risk score $R(x)$ using an additive linear attribution formulation inspired by Lundberg & Lee (SHAP):
  $$R(x) = \phi_0 + \sum_{i=1}^{M} \phi_i$$
  where $\phi_0$ is the population base prior risk ($10.0\%$), and $\phi_i \in \mathbb{R}$ represents the localized positive (+risk) or negative (-stabilizing) contribution of multi-modal feature $i$.
- Enforces mathematical bounding: $R(x) = \max(0.0, \min(100.0, \phi_0 + \sum \phi_i))$.

---

## 5. Top 30 VTU Viva Voce Examination Questions & Model Answers

#### Q1: What is the main objective of your project?
**Answer:** The primary objective of MediTrust is to detect and prevent digital fraud, tampering, and unverified data in medical documents (lab reports, prescriptions, hospital bills) using a multi-modal architecture combining computer vision forensics, natural language processing, national healthcare registries (NMC & ROHINI), and Explainable AI.

#### Q2: Why did you use both SHA-256 and Perceptual Hashing (pHash)?
**Answer:** SHA-256 is an avalanche-sensitive cryptographic hash where changing even one pixel or byte completely alters the digest; it detects exact binary duplicates. However, fraudsters often resize, re-save, or convert PDFs to images to alter the hash. Perceptual hashing (pHash) computes a frequency-domain fingerprint using DCT low-frequency coefficients, allowing us to detect visually identical recycled reports even after resizing, re-compression, or format conversion.

#### Q3: How does Error Level Analysis (ELA) work in detecting document tampering?
**Answer:** JPEG compression operates in $8\times 8$ pixel discrete cosine transform blocks with lossy quantization. Each time an image is saved as a JPEG, error is introduced until the image reaches an error equilibrium. When a fraudster pastes or alters text on an existing report, the modified region has a different compression history than the background. By recompressing at quality 90 and computing the amplified absolute difference, the altered regions illuminate with high error levels while authentic regions remain dark and uniform.

#### Q4: How do you prevent false positives when a patient has a genuine physiological shift in biomarkers?
**Answer:** We enforce strict clinical governance: biomarker variations are categorized as **data-quality and kinetic flags**, never treated as forensic fraud proof on their own. In Module 17 (Longitudinal Trend Analysis), an abrupt shift in blood glucose or creatinine generates a clinical velocity alert for doctor review, but a `TamperRecord` is ONLY escalated if accompanied by independent physical or forensic tampering evidence (such as ELA compression divergence, font baseline mismatch, or CMFD cloning).

#### Q5: What is Copy-Move Forgery Detection (CMFD) and where is it used?
**Answer:** CMFD identifies instances where a region of a document (e.g., an authentic hospital stamp, doctor signature, or normal biomarker number) is copied and pasted elsewhere on the same document to mask an abnormal finding. We use ORB keypoints with Lowe's ratio test and filter out normal text line spacing by requiring spatial vector displacements $\ge 90.0\text{ px}$ and spatial cluster sizes $\ge 8$ pairs.

#### Q6: How does the system validate hospital bills for fraudulent discrepancies?
**Answer:** Module 9 extracts line-item charges and the billed summary total from digital invoices. It performs mathematical sum reconciliation (`calculated_sum == total_billed`), detects duplicate item charges, and cross-checks billed procedures against the patient's prescription and completed lab reports to flag phantom billing (billing for unperformed tests).

#### Q7: What is HL7 FHIR and why did you implement it in Module 23?
**Answer:** Fast Healthcare Interoperability Resources (FHIR) is the global standard for electronic healthcare data exchange created by HL7. In Module 23, our platform automatically structures unstructured extracted OCR data into standard FHIR Release 4 JSON resources (`Patient`, `Observation` with LOINC coding, `MedicationRequest` with RxNorm coding, and `DiagnosticReport` within a signed `Bundle`), allowing seamless integration with hospital EHRs and insurance claims systems.

#### Q8: How does your system integrate with the Ayushman Bharat Digital Mission (ABDM)?
**Answer:** In Module 24, we built an ABDM sandbox adapter that interfaces with the national ABHA (Ayushman Bharat Health Account) infrastructure. It verifies 14-digit ABHA numbers, handles OTP-based authentication across M1, M2, and M3 milestones, and cross-checks the name and demographic details on the uploaded medical report against the verified national health record using token-sort string similarity.

#### Q9: What happens if a doctor's license number on a report is fake or suspended?
**Answer:** Module 25 queries the National Medical Commission (NMC) and State Medical Council (SMC) registry. If the registration number is non-existent, or registered under a different practitioner's name, or belongs to a suspended/revoked doctor, the system immediately applies a +65.0 risk penalty and escalates an automated `TamperRecord(detection_type="fake_doctor_license")`.

#### Q10: How do you verify hospital accreditation and avoid blacklisted facilities?
**Answer:** Module 25 indexes the 13-character ROHINI (Registry of Hospitals in Network of Insurance) database maintained by the Insurance Information Bureau of India (IIB). If a document originates from a hospital marked as `Blacklisted` (e.g. for fraudulent claim history), the system penalizes the document by +80.0 points and flags `blacklisted_facility`.

#### Q11: How do you handle regional Indian languages on medical documents?
**Answer:** In Module 26, we implemented a multi-script Unicode classifier that detects Devanagari (Hindi), Kannada, Tamil, and Latin text. It applies an Indic clinical lexicon of over 30 medical terms (e.g. `रक्त शर्करा`, `ರಕ್ತದೊತ್ತಡ`, `நீரிழிவு`) mapped to LOINC and ICD-10, extracts adjacent numerical readings, and provides side-by-side bilingual normalization into English.

#### Q12: Why is Explainable AI (XAI) necessary in healthcare fraud detection?
**Answer:** Black-box predictions (e.g. "Fraud Score: 85%") cannot be legally or clinically defended when an insurance claim is rejected or a doctor is accused of malpractice. Module 29 uses a SHAP-style localized additive feature attribution waterfall to show the exact point contribution ($\Delta\%$) of each multi-modal factor (e.g. +35% for ELA compression anomaly, +30% for billing discrepancy, -5% for verified doctor license) along with a human-readable clinical narrative.

#### Q13: How does the Patient Consent Gateway (Module 28) protect privacy?
**Answer:** Under ABDM and HIPAA guidelines, patients own their health data. Module 28 allows patients to grant time-limited, cryptographically tokenized consent directives (`meditrust_tok_...`) to third parties (insurers, external doctors) with granular document scoping. External entities access documents through secure tokenized gateway endpoints without user credentials, and access is immediately revoked when the token expires or is cancelled.

#### Q14: How does the system monitor Reviewer SLA and Turnaround Time (TAT)?
**Answer:** In Module 27, every case assigned to a human reviewer is tracked in `reviewer_sla_logs`. The system calculates turnaround time from document upload to resolution, enforcing a 24-hour target SLA. It reports SLA compliance percentage, median TAT, and flags breached cases on an executive analytics dashboard.

#### Q15: What machine learning algorithms did you implement in the project?
**Answer:** 
1. **Multinomial Naive Bayes with TF-IDF** (Module 19) for 5-class medical document genre categorization.
2. **Supervised Random Forest Ensemble** (Module 20) with calibrated probabilities for multi-modal fraud classification.
3. **Discrete Cosine Transform (DCT)** for Perceptual Hashing (Module 3).
4. **ORB (Oriented FAST and Rotated BRIEF)** for copy-move keypoint matching (Module 18).
5. **SHAP-style Additive Feature Attribution & Decision Trees** (Module 29) for explainability.

#### Q16: How do you handle database migration and schema safety?
**Answer:** We follow strict non-destructive migrations. Before any schema update or module deployment, an automated file-level database backup (`meditrust.db.backup_module<N>`) is created. All new tables and columns use `db.create_all()` with backward-compatible defaults, and all existing regression tests remain 100% green.

#### Q17: What is the Westgard Multi-Rule QC implemented in Module 13?
**Answer:** Westgard rules evaluate laboratory instrument calibration and quality control. We implement $1_{3s}$ (random error when a control measurement exceeds 3 standard deviations), $2_{2s}$ (systematic error when two consecutive controls exceed 2 SDs), and $R_{4s}$ (range error across runs), detecting compromised lab equipment before fraud is suspected.

#### Q18: What is the purpose of the digital QR-code verification certificate?
**Answer:** In Module 16, verified documents receive a tamper-evident digital certificate sealed with an HMAC-SHA256 signature containing document ID, patient ID, SHA-256 hash, and issue timestamp. Evaluators can scan the QR code with any standard smartphone camera to verify the document's authenticity on the live verification portal.

#### Q19: How do you prevent path traversal and unsafe file uploads?
**Answer:** In Module 2, file uploads are validated using `werkzeug.utils.secure_filename`, MIME-type inspection (verifying real file headers beyond the file extension), enforcing maximum payload size limits (16 MB), and saving files under cryptographically random UUID filenames in an isolated `uploads/` directory outside the web root.

#### Q20: What are LOINC and RxNorm codes?
**Answer:** 
- **LOINC (Logical Observation Identifiers Names and Codes):** The universal standard for identifying laboratory and clinical test observations (e.g. `718-7` for Hemoglobin, `2345-7` for Fasting Glucose).
- **RxNorm:** The standardized nomenclature for clinical medications produced by the U.S. National Library of Medicine (e.g. `6809` for Metformin, `161` for Acetaminophen).

#### Q21: What role does Tesseract OCR play versus PyMuPDF?
**Answer:** PyMuPDF extracts pristine vector text streams from digital PDFs with zero optical character recognition error in milliseconds. However, if a document is a scanned image or photo PDF with no embedded text, the system falls back to Tesseract OCR with adaptive image pre-processing (grayscale, thresholding, noise removal) to extract vernacular and alphanumeric text.

#### Q22: What is the Unified Risk Score (Module 10)?
**Answer:** It is a calibrated 0–100 index combining visual tamper evidence (25%), duplicate similarity (20%), clinical contradiction (25%), billing discrepancy (20%), and registry credentials (10%). Scores $<25$ are classified as `LOW`, $25–49$ as `MEDIUM`, $50–74$ as `HIGH`, and $\ge 75$ as `CRITICAL`.

#### Q23: How does the system handle 2-Factor Authentication (2FA)?
**Answer:** In Module 1, upon password verification, a cryptographically secure 6-digit one-time password (OTP) is generated and dispatched to the user's real registered Gmail address via TLS-encrypted SMTP. The session remains unauthenticated until the OTP is verified within its 5-minute lifespan, with brute-force lockout after 3 failed attempts.

#### Q24: What database is used in production versus development?
**Answer:** The development environment uses SQLite via SQLAlchemy ORM (`meditrust.db`). Because all queries are constructed using SQLAlchemy ORM declarative models, the platform is database-agnostic and can transition to PostgreSQL or MySQL in production simply by altering the `DATABASE_URL` environment variable.

#### Q25: How does the system verify prescription-to-diagnosis coherence?
**Answer:** Module 22 (Clinical NLP) extracts clinical entities (`DIAGNOSIS` and `MEDICATION`). Module 8 and Module 29 compare extracted drugs against an established clinical drug-disease correlation table. For example, if a patient is diagnosed with Hypertension but prescribed high-dose chemotherapy without corresponding oncology findings, a clinical contradiction alert is triggered.

#### Q26: What is Resampling Frequency Analysis (Module 18)?
**Answer:** When an image region is scaled or interpolated during digital editing, periodic pixel correlations are introduced. Taking the second derivative followed by a 2-Dimensional Fast Fourier Transform (2D-FFT) reveals periodic spectral harmonic peaks in the high-frequency spectrum ($>6.0$ peak-to-average ratio), signaling non-native image interpolation.

#### Q27: How does the Confusion Matrix in Module 27 evaluate AI performance?
**Answer:** It compares algorithmic screening results (AI flagged High/Critical vs Low/Medium) against final verified human adjudicator determinations (Human Rejected vs Verified). It calculates True Positives, False Positives, True Negatives, False Negatives, AI precision, and overall human-AI consensus agreement percentage.

#### Q28: How many automated tests exist in your test suite?
**Answer:** The MediTrust platform contains over 190 automated unit and integration tests across 29 test files in the `tests/` directory, achieving 100% test passing status across all functional and security modules.

#### Q29: Can this project scale to a hospital or insurance enterprise?
**Answer:** Yes. The architecture is modular and decoupled: services handle business logic, models handle persistence, blueprints handle routing, and standardized HL7 FHIR and ABDM gateways enable direct interoperability with hospital Information Systems (HIS), electronic medical records (EMR), and insurance Third-Party Administrators (TPA).

#### Q30: What is your primary individual contribution to this project?
**Answer:** Architected and implemented the end-to-end multi-modal fraud detection engine, integrating computer vision forensics (ELA, CMFD, pHash), Clinical NLP, national health registries (ABHA, NMC, ROHINI), and Explainable AI (XAI) feature attribution with complete test-driven verification.

---

## 6. Live Demonstration Walkthrough Script (10-Minute Presentation)

### Step 1: Secure Authentication & Role-Based Access (1 Minute)
1. Navigate to `/auth/login`. Demonstrate role-based access control.
2. Sign in as Admin (`admin_demo`) or Auditor. Show Gmail 2FA OTP verification modal.

### Step 2: Uploading a Report & Multi-Modal OCR Ingestion (2 Minutes)
1. Navigate to `/upload`. Drag and drop a sample laboratory PDF report.
2. Highlight instant SHA-256 computation, MIME validation, and hybrid OCR text extraction.
3. Show extracted clinical biomarkers (Hemoglobin, Fasting Glucose, Serum Creatinine) with confidence metrics.

### Step 3: Computer Vision & Forensic Tampering Inspection (2 Minutes)
1. Click **Forensics** $\rightarrow$ `/forensics/inspect/<doc_id>`.
2. Demonstrate **Error Level Analysis (ELA)** heatmap showing compression variance.
3. Demonstrate **Copy-Move Forgery Detection (CMFD)** highlighting cloned pixel clusters.
4. Show 2D-FFT spectral resampling frequency detection.

### Step 4: National Registry & ABHA Cross-Verification (2 Minutes)
1. Navigate to `/registry/dashboard`. Show active NMC doctors and ROHINI hospitals.
2. Open `/registry/inspect/<doc_id>`: Show instant detection of blacklisted facility or suspended doctor license with automated fraud penalty.
3. Open `/abha/link/<patient_id>`: Demonstrate ABDM M1/M2/M3 sandbox profile linking and token-sort identity matching.

### Step 5: Explainable AI (XAI) Feature Attribution & Decision Trees (1.5 Minutes)
1. Navigate to `/xai/inspect/<doc_id>`.
2. Walk through the **SHAP-style Feature Attribution Waterfall**: show how positive risk drivers (+35% ELA, +30% billing) and negative stabilizing factors (-5% registry verification) mathematically combine.
3. Review the plain-language clinical narrative generated for adjudicators.

### Step 6: Patient Consent Gateway & Standard FHIR Export (1.5 Minutes)
1. Open `/consent/portal`: Show patient-created consent directives with time-limited cryptographic tokens.
2. Open tokenized gateway link `/consent/gateway/view/<token>/<doc_id>`: Demonstrate external party access without credentials.
3. Click **Export FHIR R4 JSON**: Display complete, valid HL7 FHIR document bundle.
4. Conclude with `/platform-analytics/dashboard`: Showcase executive SLA monitoring and fraud heatmaps.
