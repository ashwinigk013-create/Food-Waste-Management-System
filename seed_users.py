"""Create the USERS table and seed default login accounts (idempotent)."""
import os

import mysql.connector
from werkzeug.security import generate_password_hash

DEFAULT_USERS = [
    ("admin", "admin123", "admin", None),
    ("donor", "donor123", "donor", 1),
    ("volunteer", "volunteer123", "volunteer", 1),
    ("ngo", "ngo123", "ngo", 1),
]

DDL = """
CREATE TABLE IF NOT EXISTS USERS (
    User_ID INT AUTO_INCREMENT PRIMARY KEY,
    Username VARCHAR(50) NOT NULL UNIQUE,
    Password_Hash VARCHAR(255) NOT NULL,
    Role ENUM('admin','donor','volunteer','ngo') NOT NULL,
    Ref_ID INT NULL,
    Created_At TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP
)
"""


def main():
    db = mysql.connector.connect(
        host=os.getenv("MYSQL_HOST", "localhost"),
        port=int(os.getenv("MYSQL_PORT", "3306")),
        user=os.getenv("MYSQL_USER", "root"),
        password=os.getenv("MYSQL_PASSWORD", ""),
        database=os.getenv("MYSQL_DATABASE", "food_waste_management"),
    )
    cursor = db.cursor()
    cursor.execute(DDL)
    for username, password, role, ref_id in DEFAULT_USERS:
        cursor.execute(
            "INSERT IGNORE INTO USERS (Username,Password_Hash,Role,Ref_ID) VALUES (%s,%s,%s,%s)",
            (username, generate_password_hash(password), role, ref_id),
        )
    db.commit()
    cursor.execute("SELECT Username, Role, Ref_ID FROM USERS ORDER BY User_ID")
    print("Seeded users:")
    for row in cursor.fetchall():
        print(f"  - {row[0]:<12} role={row[1]:<10} ref={row[2]}")
    db.close()


if __name__ == "__main__":
    main()
