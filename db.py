"""SQLite database initialization and seed helpers for the Law Firm ERP."""

import sqlite3
from datetime import date, datetime, timedelta
from pathlib import Path
from werkzeug.security import generate_password_hash

DB_PATH = Path(__file__).resolve().parent / "law_firm.db"


def get_connection() -> sqlite3.Connection:
    """Return a SQLite connection with row_factory and foreign keys enabled."""
    conn = sqlite3.connect(DB_PATH)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON;")
    return conn


def init_db() -> None:
    """Create tables if needed and seed initial demo data on first run."""
    with get_connection() as conn:
        conn.executescript(
            """
            CREATE TABLE IF NOT EXISTS users (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                username TEXT UNIQUE NOT NULL,
                full_name TEXT NOT NULL,
                email TEXT DEFAULT '',
                phone TEXT DEFAULT '',
                designation TEXT DEFAULT '',
                password_hash TEXT NOT NULL,
                display_password TEXT DEFAULT '',
                role TEXT NOT NULL CHECK(role IN ('super_admin', 'admin')),
                created_by INTEGER REFERENCES users(id),
                is_active INTEGER NOT NULL DEFAULT 1,
                created_at TEXT NOT NULL
            );

            CREATE TABLE IF NOT EXISTS cases (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                case_number TEXT UNIQUE NOT NULL,
                title TEXT NOT NULL,
                client_name TEXT NOT NULL,
                court_name TEXT NOT NULL,
                case_type TEXT NOT NULL,
                hearing_date TEXT NOT NULL,
                status TEXT NOT NULL DEFAULT 'Active',
                notes TEXT DEFAULT '',
                assigned_to_id INTEGER REFERENCES users(id),
                created_by_id INTEGER NOT NULL REFERENCES users(id),
                created_by_role TEXT NOT NULL,
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL
            );

            CREATE TABLE IF NOT EXISTS tasks (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                title TEXT NOT NULL,
                description TEXT DEFAULT '',
                client_id INTEGER REFERENCES clients(id) ON DELETE SET NULL,
                case_id INTEGER REFERENCES cases(id) ON DELETE SET NULL,
                created_by_id INTEGER NOT NULL REFERENCES users(id),
                created_by_role TEXT NOT NULL,
                assigned_to_id INTEGER NOT NULL REFERENCES users(id),
                due_date TEXT NOT NULL,
                priority TEXT NOT NULL DEFAULT 'Medium',
                status TEXT NOT NULL DEFAULT 'pending' CHECK(status IN ('pending', 'completed')),
                completed_by_id INTEGER REFERENCES users(id),
                completed_at TEXT,
                created_at TEXT NOT NULL
            );

            CREATE TABLE IF NOT EXISTS leaves (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                user_id INTEGER NOT NULL REFERENCES users(id),
                leave_type TEXT NOT NULL,
                from_date TEXT NOT NULL,
                to_date TEXT NOT NULL,
                early_time TEXT DEFAULT '',
                reason TEXT NOT NULL,
                status TEXT NOT NULL DEFAULT 'pending' CHECK(status IN ('pending', 'approved', 'rejected')),
                reviewed_by_id INTEGER REFERENCES users(id),
                reviewed_at TEXT,
                created_at TEXT NOT NULL
            );

            CREATE TABLE IF NOT EXISTS expenses (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                title TEXT NOT NULL,
                category TEXT NOT NULL,
                amount REAL NOT NULL,
                expense_date TEXT NOT NULL,
                description TEXT DEFAULT '',
                task_id INTEGER NOT NULL REFERENCES tasks(id) ON DELETE CASCADE,
                submitted_by_id INTEGER NOT NULL REFERENCES users(id),
                submitted_by_role TEXT NOT NULL,
                task_verified INTEGER NOT NULL DEFAULT 0,
                status TEXT NOT NULL DEFAULT 'pending_verification' CHECK(status IN ('pending_verification', 'accepted', 'rejected')),
                verified_by_id INTEGER REFERENCES users(id),
                verified_at TEXT,
                created_at TEXT NOT NULL
            );

            CREATE TABLE IF NOT EXISTS clients (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                name TEXT NOT NULL,
                email TEXT DEFAULT '',
                phone TEXT DEFAULT '',
                company TEXT DEFAULT '',
                created_by_id INTEGER REFERENCES users(id),
                created_at TEXT NOT NULL
            );

            CREATE TABLE IF NOT EXISTS appointments (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                title TEXT NOT NULL,
                client_name TEXT NOT NULL,
                appt_date TEXT NOT NULL,
                appt_time TEXT NOT NULL,
                notes TEXT DEFAULT '',
                assigned_to_id INTEGER REFERENCES users(id),
                created_by_id INTEGER REFERENCES users(id),
                created_at TEXT NOT NULL
            );

            CREATE TABLE IF NOT EXISTS messages (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                sender_id INTEGER NOT NULL REFERENCES users(id),
                recipient_id INTEGER NOT NULL REFERENCES users(id),
                body TEXT NOT NULL,
                created_at TEXT NOT NULL
            );

            CREATE TABLE IF NOT EXISTS invoices (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                firm_entity TEXT DEFAULT 'Lawspicious',
                invoice_type TEXT NOT NULL CHECK(invoice_type IN ('client', 'organization')),
                invoice_number TEXT UNIQUE NOT NULL,
                party_name TEXT NOT NULL,
                amount REAL NOT NULL,
                invoice_date TEXT NOT NULL,
                due_date TEXT DEFAULT '',
                payment_date TEXT DEFAULT 'NA',
                status TEXT NOT NULL DEFAULT 'unpaid' CHECK(status IN ('unpaid', 'paid', 'rejected')),
                task_id INTEGER NOT NULL REFERENCES tasks(id) ON DELETE CASCADE,
                task_verified INTEGER NOT NULL DEFAULT 1,
                team_member_id INTEGER REFERENCES users(id),
                re_cases_json TEXT DEFAULT '[]',
                services_json TEXT DEFAULT '[]',
                gst_note TEXT DEFAULT '',
                pan_number TEXT DEFAULT '',
                created_by_id INTEGER NOT NULL REFERENCES users(id),
                created_by_role TEXT NOT NULL,
                verified_by_id INTEGER REFERENCES users(id),
                verified_at TEXT,
                created_at TEXT NOT NULL
            );

            CREATE TABLE IF NOT EXISTS announcements (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                title TEXT NOT NULL,
                body TEXT NOT NULL,
                created_by_id INTEGER NOT NULL REFERENCES users(id),
                created_at TEXT NOT NULL
            );

            CREATE TABLE IF NOT EXISTS attendance (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                user_id INTEGER NOT NULL REFERENCES users(id),
                att_date TEXT NOT NULL,
                check_in TEXT NOT NULL,
                check_out TEXT DEFAULT '',
                status TEXT NOT NULL DEFAULT 'Present',
                created_at TEXT NOT NULL
            );

            CREATE TABLE IF NOT EXISTS activity_logs (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                action TEXT NOT NULL,
                event_details TEXT NOT NULL,
                event_date TEXT NOT NULL,
                event_time TEXT NOT NULL,
                user_id INTEGER REFERENCES users(id),
                user_name TEXT NOT NULL,
                created_at TEXT NOT NULL
            );

            CREATE TABLE IF NOT EXISTS notifications (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                target_user_id INTEGER REFERENCES users(id) ON DELETE CASCADE,
                kind TEXT NOT NULL,
                title TEXT NOT NULL,
                body TEXT NOT NULL,
                created_by_name TEXT NOT NULL,
                created_at TEXT NOT NULL
            );

            CREATE TABLE IF NOT EXISTS notification_reads (
                user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
                notification_id INTEGER NOT NULL REFERENCES notifications(id) ON DELETE CASCADE,
                read_at TEXT NOT NULL,
                PRIMARY KEY (user_id, notification_id)
            );
            """
        )

        # Safe migration for existing DBs missing profile columns
        cols = {r["name"] for r in conn.execute("PRAGMA table_info(users)").fetchall()}
        for col in ("email", "phone", "designation"):
            if col not in cols:
                conn.execute(f"ALTER TABLE users ADD COLUMN {col} TEXT DEFAULT ''")

        # Seed only if no users exist yet.
        count = conn.execute("SELECT COUNT(*) FROM users").fetchone()[0]
        if count > 0:
            return

        now = datetime.now().isoformat(timespec="seconds")
        today = date.today().isoformat()
        tomorrow = (date.today() + timedelta(days=1)).isoformat()
        next_week = (date.today() + timedelta(days=5)).isoformat()

        conn.execute(
            """
            INSERT INTO users (username, full_name, password_hash, display_password, role, created_by, created_at)
            VALUES (?, ?, ?, '', 'super_admin', NULL, ?)
            """,
            ("superadmin", "Managing Partner (Super Admin)", generate_password_hash("super123"), now),
        )
        super_id = conn.execute("SELECT id FROM users WHERE username = 'superadmin'").fetchone()[0]

        conn.execute(
            """
            INSERT INTO users (username, full_name, password_hash, display_password, role, created_by, created_at)
            VALUES (?, ?, ?, ?, 'admin', ?, ?)
            """,
            ("admin_a", "Advocate A (Admin)", generate_password_hash("admin123"), "admin123", super_id, now),
        )
        admin_a_id = conn.execute("SELECT id FROM users WHERE username = 'admin_a'").fetchone()[0]

        conn.execute(
            """
            INSERT INTO users (username, full_name, password_hash, display_password, role, created_by, created_at)
            VALUES (?, ?, ?, ?, 'admin', ?, ?)
            """,
            ("admin_b", "Advocate B (Admin)", generate_password_hash("admin123"), "admin123", super_id, now),
        )
        admin_b_id = conn.execute("SELECT id FROM users WHERE username = 'admin_b'").fetchone()[0]

        # Seed cases (including Today's Cases)
        cases_seed = [
            (
                "LF-2026-101",
                "Apex Builders vs. Metro Corp",
                "Apex Builders Pvt. Ltd.",
                "High Court — Bench IV",
                "Commercial",
                today,
                "Hearing Today",
                "Submit affidavit and stay order annexures before 11:30 AM.",
                admin_a_id,
                super_id,
                "super_admin",
            ),
            (
                "LF-2026-102",
                "State vs. R. Sharma (Bail Matter)",
                "R. Sharma",
                "Sessions Court — Room 12",
                "Criminal",
                today,
                "Hearing Today",
                "Arguments on regular bail application.",
                admin_b_id,
                admin_a_id,
                "admin",
            ),
            (
                "LF-2026-103",
                "Greenfield Trust Property Partition",
                "Greenfield Trust",
                "Civil Judge (Sr. Div.)",
                "Civil / Property",
                tomorrow,
                "Active",
                "Boundary survey report awaited.",
                admin_a_id,
                admin_a_id,
                "admin",
            ),
            (
                "LF-2026-104",
                "Verma IP Trademark Opposition",
                "Verma Exports",
                "IP Appellate Tribunal",
                "Intellectual Property",
                next_week,
                "Pending",
                "Prepare counter-statement.",
                admin_b_id,
                super_id,
                "super_admin",
            ),
        ]
        for c in cases_seed:
            conn.execute(
                """
                INSERT INTO cases (
                    case_number, title, client_name, court_name, case_type,
                    hearing_date, status, notes, assigned_to_id,
                    created_by_id, created_by_role, created_at, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (*c, now, now),
            )

        case_1 = conn.execute("SELECT id FROM cases WHERE case_number = 'LF-2026-101'").fetchone()[0]
        case_2 = conn.execute("SELECT id FROM cases WHERE case_number = 'LF-2026-102'").fetchone()[0]

        # Seed clients first so tasks/cases can reference them
        conn.executemany(
            "INSERT INTO clients (name, email, phone, company, created_by_id, created_at) VALUES (?, ?, ?, ?, ?, ?)",
            [
                ("Apex Builders Pvt. Ltd.", "legal@apexbuilders.in", "+91 98300 11223", "Apex Group", super_id, now),
                ("R. Sharma", "r.sharma@example.com", "+91 98300 44556", "Individual", admin_a_id, now),
                ("Greenfield Trust", "trust@greenfield.org", "+91 98300 77889", "Greenfield", admin_a_id, now),
            ],
        )
        client_1 = conn.execute("SELECT id FROM clients WHERE name = 'Apex Builders Pvt. Ltd.'").fetchone()[0]
        client_2 = conn.execute("SELECT id FROM clients WHERE name = 'R. Sharma'").fetchone()[0]

        # Seed tasks (one completed, one pending) with client_id
        conn.execute(
            """
            INSERT INTO tasks (
                title, description, client_id, case_id, created_by_id, created_by_role,
                assigned_to_id, due_date, priority, status, completed_by_id, completed_at, created_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, 'completed', ?, ?, ?)
            """,
            (
                "File Certified Copy & Court Stamp",
                "Obtain certified copy of stay order and pay court stamp duty.",
                client_1,
                case_1,
                admin_a_id,
                "admin",
                admin_b_id,
                today,
                "High",
                admin_b_id,
                now,
                now,
            ),
        )
        task_1 = conn.execute("SELECT last_insert_rowid()").fetchone()[0]

        conn.execute(
            """
            INSERT INTO tasks (
                title, description, client_id, case_id, created_by_id, created_by_role,
                assigned_to_id, due_date, priority, status, created_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, 'pending', ?)
            """,
            (
                "Draft Bail Rejoinder",
                "Prepare rejoinder points for afternoon session.",
                client_2,
                case_2,
                super_id,
                "super_admin",
                admin_a_id,
                today,
                "High",
                now,
            ),
        )

        # Seed one sample leave
        conn.execute(
            """
            INSERT INTO leaves (
                user_id, leave_type, from_date, to_date, early_time, reason, status, created_at
            ) VALUES (?, 'Early Leave', ?, ?, '15:30', 'Personal family appointment', 'pending', ?)
            """,
            (admin_b_id, tomorrow, tomorrow, now),
        )

        # Seed one sample expense tied to completed task_1
        conn.execute(
            """
            INSERT INTO expenses (
                title, category, amount, expense_date, description, task_id,
                submitted_by_id, submitted_by_role, task_verified, status, verified_by_id, verified_at, created_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, 'admin', 1, 'accepted', ?, ?, ?)
            """,
            (
                "Court Stamp & Certified Copy Fee",
                "Court Filing",
                1250.0,
                today,
                "Verified against completed filing task.",
                task_1,
                admin_b_id,
                super_id,
                now,
                now,
            ),
        )

        # Seed appointments, messages, invoices
        conn.execute(
            "INSERT INTO appointments (title, client_name, appt_date, appt_time, notes, assigned_to_id, created_by_id, created_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
            ("Stay Order Briefing", "Apex Builders Pvt. Ltd.", today, "16:00", "Review annexures in chamber.", admin_a_id, super_id, now),
        )
        conn.execute(
            "INSERT INTO messages (sender_id, recipient_id, body, created_at) VALUES (?, ?, ?, ?)",
            (super_id, admin_a_id, "Please ensure the Apex Builders stay order filing is ready before 11:30 AM.", now),
        )
        conn.executemany(
            """
            INSERT INTO invoices (
                invoice_type, invoice_number, party_name, amount, invoice_date, payment_date,
                status, task_id, task_verified, team_member_id, created_by_id, created_by_role, created_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, 1, ?, ?, ?, ?)
            """,
            [
                ("client", "LEX-2026-0101", "Apex Builders Pvt. Ltd.", 4500.0, today, "NA", "unpaid", task_1, admin_b_id, super_id, "super_admin", now),
                ("organization", "LEX-2026-0201", "High Court Bar Association", 1250.0, today, today, "paid", task_1, admin_a_id, super_id, "super_admin", now),
            ],
        )
