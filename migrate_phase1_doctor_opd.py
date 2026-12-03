"""
Idempotent database migration script for Phase 1:
Doctor Role, OPD Appointments, Consultations, Counters & Audit Trail.
"""

import os
import mysql.connector
from dotenv import load_dotenv

load_dotenv()


MIGRATION_STATEMENTS = [
    # 1. Expand users.role ENUM to include 'doctor' safely
    """
    ALTER TABLE users
    MODIFY COLUMN role ENUM('hospital', 'patient', 'authority', 'doctor') NOT NULL
    """,

    # 2. Doctors table (each doctor belongs to 1 hospital & 1 user login)
    """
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
    )
    """,

    # 3. Atomic daily OPD token sequence counter per hospital
    """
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
    )
    """,

    # 4. OPD Appointments lifecycle table (patient -> hospital -> doctor indirect linking)
    """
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
    )
    """,

    # 5. OPD Consultation Summary & E-Prescription linked to Medical Documents
    """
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
    )
    """,

    # 6. Zero-Trust Doctor Access Audit Trail
    """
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
    )
    """,
]


def run_migration():
    connection = None
    cursor = None
    try:
        connection = mysql.connector.connect(
            host=os.getenv("MYSQL_HOST"),
            port=int(os.getenv("MYSQL_PORT", "3306")),
            user=os.getenv("MYSQL_USER"),
            password=os.getenv("MYSQL_PASSWORD"),
            database=os.getenv("MYSQL_DATABASE"),
        )
        cursor = connection.cursor()

        for idx, stmt in enumerate(MIGRATION_STATEMENTS, start=1):
            cursor.execute(stmt)
            print(f"[{idx}/{len(MIGRATION_STATEMENTS)}] Applied successfully.")

        connection.commit()

        cursor.execute("SHOW TABLES")
        tables = sorted([row[0] for row in cursor.fetchall()])
        print(f"\nPhase 1 Migration Complete! Total live tables ({len(tables)}): {tables}")

    except mysql.connector.Error as err:
        if connection is not None:
            connection.rollback()
        print("Migration failed:", err)
        raise
    finally:
        if cursor is not None:
            cursor.close()
        if connection is not None and connection.is_connected():
            connection.close()


if __name__ == "__main__":
    run_migration()
