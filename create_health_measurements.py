
import os
import mysql.connector
from dotenv import load_dotenv

load_dotenv("/home/nxc/Mini_Project/.env")

db = mysql.connector.connect(
    host=os.getenv("MYSQL_HOST"),
    port=int(os.getenv("MYSQL_PORT", "3306")),
    user=os.getenv("MYSQL_USER"),
    password=os.getenv("MYSQL_PASSWORD"),
    database=os.getenv("MYSQL_DATABASE")
)

cur = db.cursor()

try:
    cur.execute("""
        CREATE TABLE IF NOT EXISTS health_measurements (
            measurement_id BIGINT UNSIGNED NOT NULL AUTO_INCREMENT,
            patient_id BIGINT UNSIGNED NOT NULL,
            measurement_type VARCHAR(50) NOT NULL,
            value DECIMAL(10,2) NOT NULL,
            secondary_value DECIMAL(10,2) NULL,
            unit VARCHAR(20) NOT NULL,
            context TEXT NULL,
            recorded_at DATETIME NOT NULL,
            ended_at DATETIME NULL,
            awake_minutes INT UNSIGNED NULL,
            uploaded_at TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP,

            PRIMARY KEY (measurement_id),

            INDEX idx_health_patient_recorded
                (patient_id, recorded_at),

            CONSTRAINT fk_health_patient
                FOREIGN KEY (patient_id)
                REFERENCES patients(patient_id)
                ON DELETE CASCADE
        ) ENGINE=InnoDB
          DEFAULT CHARSET=utf8mb4
          COLLATE=utf8mb4_unicode_ci
    """)

    db.commit()
    print("health_measurements table created successfully.")

except mysql.connector.Error as error:
    db.rollback()
    print("Table creation failed:", error)

finally:
    cur.close()
    db.close()
