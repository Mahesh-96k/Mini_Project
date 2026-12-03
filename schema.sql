
CREATE TABLE IF NOT EXISTS hospitals (
    hospital_id VARCHAR(10) PRIMARY KEY,
    hospital_name VARCHAR(150) NOT NULL,
    city VARCHAR(100) NOT NULL,
    district VARCHAR(100) NOT NULL,
    state VARCHAR(100) NOT NULL DEFAULT 'Karnataka',
    is_demo BOOLEAN NOT NULL DEFAULT TRUE,
    is_approved BOOLEAN NOT NULL DEFAULT FALSE,
    created_at TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP
);

CREATE TABLE IF NOT EXISTS users (
    user_id BIGINT UNSIGNED AUTO_INCREMENT PRIMARY KEY,
    username VARCHAR(100) NOT NULL UNIQUE,
    email VARCHAR(150) NULL UNIQUE,
    password_hash VARCHAR(255) NOT NULL,
    role ENUM('hospital', 'patient', 'authority', 'doctor')
        NOT NULL,
    hospital_id VARCHAR(10) NULL,
    is_active BOOLEAN NOT NULL DEFAULT TRUE,
    created_at TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP,

    CONSTRAINT fk_users_hospital
        FOREIGN KEY (hospital_id)
        REFERENCES hospitals(hospital_id)
);

CREATE TABLE IF NOT EXISTS patients (
    patient_id BIGINT UNSIGNED AUTO_INCREMENT PRIMARY KEY,
    global_pid VARCHAR(30) NOT NULL UNIQUE,
    full_name VARCHAR(150) NOT NULL,
    user_id BIGINT UNSIGNED NOT NULL UNIQUE,
    date_of_birth DATE NULL,
    created_at TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP,

    CONSTRAINT fk_patients_user
        FOREIGN KEY (user_id)
        REFERENCES users(user_id)
);

CREATE TABLE IF NOT EXISTS hospital_patient_links (
    link_id BIGINT UNSIGNED AUTO_INCREMENT PRIMARY KEY,
    patient_id BIGINT UNSIGNED NOT NULL,
    hospital_id VARCHAR(10) NOT NULL,
    hpid VARCHAR(50) NOT NULL UNIQUE,
    created_at TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP,

    CONSTRAINT uq_patient_hospital
        UNIQUE (patient_id, hospital_id),

    CONSTRAINT fk_hpl_patient
        FOREIGN KEY (patient_id)
        REFERENCES patients(patient_id),

    CONSTRAINT fk_hpl_hospital
        FOREIGN KEY (hospital_id)
        REFERENCES hospitals(hospital_id)
);

CREATE TABLE IF NOT EXISTS medical_documents (
    document_id BIGINT UNSIGNED AUTO_INCREMENT PRIMARY KEY,
    patient_id BIGINT UNSIGNED NOT NULL,
    hospital_id VARCHAR(10) NOT NULL,
    report_number VARCHAR(100) NOT NULL,
    document_type VARCHAR(100) NULL,
    report_date DATE NULL,
    stored_file_name VARCHAR(255) NOT NULL,
    file_sha256 CHAR(64) NOT NULL,
    uploaded_by BIGINT UNSIGNED NOT NULL,
    created_at TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP,

    CONSTRAINT uq_hospital_report
        UNIQUE (hospital_id, report_number),

    CONSTRAINT fk_docs_patient
        FOREIGN KEY (patient_id)
        REFERENCES patients(patient_id),

    CONSTRAINT fk_docs_hospital
        FOREIGN KEY (hospital_id)
        REFERENCES hospitals(hospital_id),

    CONSTRAINT fk_docs_uploader
        FOREIGN KEY (uploaded_by)
        REFERENCES users(user_id)
);

CREATE TABLE IF NOT EXISTS analysis_results (
    analysis_id BIGINT UNSIGNED AUTO_INCREMENT PRIMARY KEY,
    document_id BIGINT UNSIGNED NOT NULL,
    extracted_data JSON NOT NULL,
    risk_score TINYINT UNSIGNED NOT NULL,
    risk_level ENUM('Low', 'Medium', 'High') NOT NULL,
    review_status VARCHAR(50) NOT NULL,
    findings JSON NOT NULL,
    created_at TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP,

    CONSTRAINT chk_risk_score
        CHECK (risk_score <= 100),

    CONSTRAINT fk_analysis_document
        FOREIGN KEY (document_id)
        REFERENCES medical_documents(document_id)
);

CREATE TABLE IF NOT EXISTS verification_history (
    verification_id BIGINT UNSIGNED AUTO_INCREMENT PRIMARY KEY,
    document_id BIGINT UNSIGNED NULL,
    requested_by BIGINT UNSIGNED NOT NULL,
    result_status VARCHAR(50) NOT NULL,
    details JSON NULL,
    created_at TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP,

    CONSTRAINT fk_verification_document
        FOREIGN KEY (document_id)
        REFERENCES medical_documents(document_id),

    CONSTRAINT fk_verification_user
        FOREIGN KEY (requested_by)
        REFERENCES users(user_id)
);

CREATE TABLE IF NOT EXISTS access_requests (
    request_id BIGINT UNSIGNED AUTO_INCREMENT PRIMARY KEY,
    patient_id BIGINT UNSIGNED NOT NULL,
    hospital_id VARCHAR(10) NOT NULL,
    status ENUM(
        'pending',
        'approved',
        'rejected',
        'expired',
        'revoked'
    ) NOT NULL DEFAULT 'pending',
    requested_at TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP,
    expires_at TIMESTAMP NOT NULL,
    decided_at TIMESTAMP NULL,

    CONSTRAINT fk_requests_patient
        FOREIGN KEY (patient_id)
        REFERENCES patients(patient_id),

    CONSTRAINT fk_requests_hospital
        FOREIGN KEY (hospital_id)
        REFERENCES hospitals(hospital_id)
);

CREATE TABLE IF NOT EXISTS hospital_id_counters (
    hospital_id VARCHAR(10) PRIMARY KEY,
    next_sequence BIGINT UNSIGNED NOT NULL DEFAULT 1,

    CONSTRAINT fk_counter_hospital
        FOREIGN KEY (hospital_id)
        REFERENCES hospitals(hospital_id),

    CONSTRAINT chk_next_sequence
        CHECK (next_sequence >= 1)
);

CREATE TABLE IF NOT EXISTS email_otps (
    otp_id BIGINT UNSIGNED AUTO_INCREMENT PRIMARY KEY,
    user_id BIGINT UNSIGNED NOT NULL,
    otp_code VARCHAR(6) NOT NULL,
    purpose ENUM('login', 'report_delivery') NOT NULL DEFAULT 'login',
    expires_at DATETIME NOT NULL,
    is_used TINYINT(1) NOT NULL DEFAULT 0,
    created_at TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP,

    CONSTRAINT fk_otps_user
        FOREIGN KEY (user_id)
        REFERENCES users(user_id)
        ON DELETE CASCADE
);

CREATE TABLE IF NOT EXISTS doctors (
    doctor_id BIGINT UNSIGNED AUTO_INCREMENT PRIMARY KEY,
    user_id BIGINT UNSIGNED NOT NULL UNIQUE,
    hospital_id VARCHAR(10) NOT NULL,
    full_name VARCHAR(150) NOT NULL,
    specialization VARCHAR(100) NOT NULL,
    qualification VARCHAR(150) NOT NULL,
    registration_no VARCHAR(80) NOT NULL UNIQUE,
    consultation_room VARCHAR(50) NULL,
    available_days VARCHAR(100) NOT NULL DEFAULT 'Mon-Sat',
    available_hours VARCHAR(100) NOT NULL DEFAULT '09:00 AM - 05:00 PM',
    is_available BOOLEAN NOT NULL DEFAULT TRUE,
    is_active BOOLEAN NOT NULL DEFAULT TRUE,
    created_at TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP,

    CONSTRAINT fk_doctors_user
        FOREIGN KEY (user_id)
        REFERENCES users(user_id)
        ON DELETE RESTRICT,

    CONSTRAINT fk_doctors_hospital
        FOREIGN KEY (hospital_id)
        REFERENCES hospitals(hospital_id)
        ON DELETE RESTRICT
);

CREATE TABLE IF NOT EXISTS opd_counters (
    hospital_id VARCHAR(10) NOT NULL,
    counter_date DATE NOT NULL,
    next_sequence INT UNSIGNED NOT NULL DEFAULT 1,
    PRIMARY KEY (hospital_id, counter_date),

    CONSTRAINT fk_opd_counter_hospital
        FOREIGN KEY (hospital_id)
        REFERENCES hospitals(hospital_id)
        ON DELETE RESTRICT,

    CONSTRAINT chk_opd_next_seq
        CHECK (next_sequence >= 1)
);

CREATE TABLE IF NOT EXISTS opd_appointments (
    opd_id BIGINT UNSIGNED AUTO_INCREMENT PRIMARY KEY,
    token_number VARCHAR(40) NULL UNIQUE,
    patient_id BIGINT UNSIGNED NOT NULL,
    hospital_id VARCHAR(10) NOT NULL,
    doctor_id BIGINT UNSIGNED NULL,
    symptoms_summary TEXT NOT NULL,
    recommended_specialty VARCHAR(100) NULL,
    priority_level ENUM('Normal', 'Elevated', 'Urgent') NOT NULL DEFAULT 'Normal',
    priority_reason VARCHAR(255) NULL,
    preferred_date DATE NOT NULL,
    queue_position INT UNSIGNED NULL,
    share_history_consent TINYINT(1) NOT NULL DEFAULT 1,
    status ENUM(
        'requested',
        'hospital_accepted',
        'doctor_selected',
        'in_consultation',
        'completed',
        'rejected',
        'cancelled'
    ) NOT NULL DEFAULT 'requested',
    hospital_note VARCHAR(255) NULL,
    access_expires_at DATETIME NULL,
    accepted_at TIMESTAMP NULL,
    doctor_selected_at TIMESTAMP NULL,
    consultation_started_at TIMESTAMP NULL,
    completed_at TIMESTAMP NULL,
    created_at TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP,

    INDEX idx_opd_patient_status (patient_id, status),
    INDEX idx_opd_hospital_date_status (hospital_id, preferred_date, status),
    INDEX idx_opd_doctor_date_status (doctor_id, preferred_date, status),

    CONSTRAINT fk_opd_patient
        FOREIGN KEY (patient_id)
        REFERENCES patients(patient_id)
        ON DELETE RESTRICT,

    CONSTRAINT fk_opd_hospital
        FOREIGN KEY (hospital_id)
        REFERENCES hospitals(hospital_id)
        ON DELETE RESTRICT,

    CONSTRAINT fk_opd_doctor
        FOREIGN KEY (doctor_id)
        REFERENCES doctors(doctor_id)
        ON DELETE RESTRICT
);

CREATE TABLE IF NOT EXISTS opd_consultations (
    consultation_id BIGINT UNSIGNED AUTO_INCREMENT PRIMARY KEY,
    opd_id BIGINT UNSIGNED NOT NULL UNIQUE,
    doctor_id BIGINT UNSIGNED NOT NULL,
    patient_id BIGINT UNSIGNED NOT NULL,
    diagnosis VARCHAR(255) NOT NULL,
    clinical_notes TEXT NULL,
    prescription_json JSON NULL,
    lifestyle_advice TEXT NULL,
    follow_up_date DATE NULL,
    document_id BIGINT UNSIGNED NULL,
    created_at TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP,

    CONSTRAINT fk_consult_opd
        FOREIGN KEY (opd_id)
        REFERENCES opd_appointments(opd_id)
        ON DELETE RESTRICT,

    CONSTRAINT fk_consult_doctor
        FOREIGN KEY (doctor_id)
        REFERENCES doctors(doctor_id)
        ON DELETE RESTRICT,

    CONSTRAINT fk_consult_patient
        FOREIGN KEY (patient_id)
        REFERENCES patients(patient_id)
        ON DELETE RESTRICT,

    CONSTRAINT fk_consult_document
        FOREIGN KEY (document_id)
        REFERENCES medical_documents(document_id)
        ON DELETE SET NULL
);

CREATE TABLE IF NOT EXISTS doctor_access_logs (
    log_id BIGINT UNSIGNED AUTO_INCREMENT PRIMARY KEY,
    opd_id BIGINT UNSIGNED NOT NULL,
    doctor_id BIGINT UNSIGNED NOT NULL,
    patient_id BIGINT UNSIGNED NOT NULL,
    resource_type ENUM(
        'clinical_brief',
        'biometrics',
        'lab_report',
        'health_records',
        'ai_brief'
    ) NOT NULL,
    document_id BIGINT UNSIGNED NULL,
    action_summary VARCHAR(255) NOT NULL,
    accessed_at TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP,

    INDEX idx_access_patient_time (patient_id, accessed_at),
    INDEX idx_access_opd (opd_id),

    CONSTRAINT fk_access_opd
        FOREIGN KEY (opd_id)
        REFERENCES opd_appointments(opd_id)
        ON DELETE RESTRICT,

    CONSTRAINT fk_access_doctor
        FOREIGN KEY (doctor_id)
        REFERENCES doctors(doctor_id)
        ON DELETE RESTRICT,

    CONSTRAINT fk_access_patient
        FOREIGN KEY (patient_id)
        REFERENCES patients(patient_id)
        ON DELETE RESTRICT,

    CONSTRAINT fk_access_document
        FOREIGN KEY (document_id)
        REFERENCES medical_documents(document_id)
        ON DELETE SET NULL
);



