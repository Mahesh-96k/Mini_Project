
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
        ALTER TABLE medical_documents
        ADD COLUMN internal_reference VARCHAR(50) NULL UNIQUE
        AFTER document_id
    """)

    cur.execute("""
        ALTER TABLE medical_documents
        MODIFY hospital_id VARCHAR(10) NULL
    """)

    cur.execute("""
        ALTER TABLE medical_documents
        MODIFY report_number VARCHAR(100) NULL
    """)

    cur.execute("""
        ALTER TABLE access_requests
        ADD COLUMN document_id BIGINT UNSIGNED NULL
        AFTER request_id
    """)

    cur.execute("""
        ALTER TABLE access_requests
        ADD CONSTRAINT fk_access_document
        FOREIGN KEY (document_id)
        REFERENCES medical_documents(document_id)
        ON DELETE SET NULL
    """)

    db.commit()
    print("Database migration completed successfully.")

except mysql.connector.Error as error:
    db.rollback()
    print("Migration failed:", error)

finally:
    cur.close()
    db.close()
