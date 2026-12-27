#!/usr/bin/env python3
"""
Lawspicious ERP — Law Firm Management System
Flask + SQLite backend with Super Admin / Admin role enforcement.
"""

import os
import secrets
import sys
from datetime import date, datetime
from functools import wraps

from flask import Flask, jsonify, redirect, render_template, request, session, url_for
from werkzeug.security import check_password_hash, generate_password_hash

from db import get_connection, init_db

app = Flask(__name__)
app.secret_key = os.environ.get("ERP_SECRET_KEY") or secrets.token_hex(32)
app.config["TEMPLATES_AUTO_RELOAD"] = True

init_db()


# ---------------------------------------------------------------------------
# Auth & Role Helpers
# ---------------------------------------------------------------------------
def current_user():
    uid = session.get("user_id")
    if not uid:
        return None
    with get_connection() as conn:
        row = conn.execute(
            "SELECT id, username, full_name, email, phone, designation, role, is_active FROM users WHERE id = ?",
            (uid,),
        ).fetchone()
    if not row or not row["is_active"]:
        session.clear()
        return None
    return dict(row)


def login_required(fn):
    @wraps(fn)
    def wrapper(*args, **kwargs):
        user = current_user()
        if not user:
            if request.path.startswith("/api/"):
                return jsonify({"error": "Authentication required."}), 401
            return redirect(url_for("login_page"))
        return fn(*args, **kwargs)

    return wrapper


def super_admin_required(fn):
    @wraps(fn)
    def wrapper(*args, **kwargs):
        user = current_user()
        if not user:
            return jsonify({"error": "Authentication required."}), 401
        if user["role"] != "super_admin":
            return jsonify({"error": "Forbidden: Super Admin access required."}), 403
        return fn(*args, **kwargs)

    return wrapper


def now_iso() -> str:
    return datetime.now().isoformat(timespec="seconds")


def log_event(conn, action: str, details: str, user_id=None, user_name: str = "System"):
    now = datetime.now()
    conn.execute(
        """
        INSERT INTO activity_logs (action, event_details, event_date, event_time, user_id, user_name, created_at)
        VALUES (?, ?, ?, ?, ?, ?, ?)
        """,
        (
            action.upper(),
            details,
            now.strftime("%Y-%m-%d"),
            now.strftime("%I:%M %p"),
            user_id,
            user_name,
            now.isoformat(timespec="seconds"),
        ),
    )


def push_notification(conn, target_user_id, kind: str, title: str, body: str, created_by_name: str):
    conn.execute(
        """
        INSERT INTO notifications (target_user_id, kind, title, body, created_by_name, created_at)
        VALUES (?, ?, ?, ?, ?, ?)
        """,
        (target_user_id, kind, title, body, created_by_name, now_iso()),
    )


# ---------------------------------------------------------------------------
# Page Routes (Login, Logout, Main App)
# ---------------------------------------------------------------------------
@app.route("/")
def index():
    user = current_user()
    if not user:
        return redirect(url_for("login_page"))
    return render_template("app.html", user=user, color_idx=session.get("color_idx", 0))


@app.route("/lawspicious-logo.html")
def lawspicious_logo_page():
    return render_template("lawspicious-logo.html")


@app.route("/login", methods=["GET", "POST"])
def login_page():
    if request.method == "GET":
        if current_user():
            return redirect(url_for("index"))
        return render_template("login.html", logged_out=request.args.get("logged_out") == "1")

    data = request.get_json(silent=True) or request.form
    username = (data.get("username") or "").strip()
    password = data.get("password") or ""

    with get_connection() as conn:
        row = conn.execute(
            "SELECT * FROM users WHERE username = ?",
            (username,),
        ).fetchone()

    if not row or not check_password_hash(row["password_hash"], password):
        return jsonify({"error": "Invalid username or password."}), 401
    if not row["is_active"]:
        return jsonify({"error": "Account is deactivated by Super Admin."}), 403

    prev_idx = session.get("color_idx", -1)
    session["user_id"] = row["id"]
    session["role"] = row["role"]
    session["color_idx"] = (prev_idx + 1) % 6

    # Auto-record attendance check-in on login + log LOGIN event
    today = date.today().isoformat()
    time_now = datetime.now().strftime("%H:%M")
    with get_connection() as conn:
        existing_att = conn.execute(
            "SELECT id FROM attendance WHERE user_id = ? AND att_date = ?",
            (row["id"], today),
        ).fetchone()
        if not existing_att:
            conn.execute(
                "INSERT INTO attendance (user_id, att_date, check_in, status, created_at) VALUES (?, ?, ?, 'Present', ?)",
                (row["id"], today, time_now, now_iso()),
            )
        log_event(conn, "LOGIN", f"User logged in ({row['role']})", row["id"], row["full_name"])

    return jsonify(
        {
            "ok": True,
            "user": {
                "id": row["id"],
                "username": row["username"],
                "full_name": row["full_name"],
                "role": row["role"],
            },
        }
    )


@app.route("/logout", methods=["GET", "POST"])
def logout_page():
    user = current_user()
    if user:
        today = date.today().isoformat()
        time_now = datetime.now().strftime("%H:%M")
        with get_connection() as conn:
            conn.execute(
                "UPDATE attendance SET check_out = ? WHERE user_id = ? AND att_date = ?",
                (time_now, user["id"], today),
            )
            log_event(conn, "LOGOUT", "User logged out", user["id"], user["full_name"])
    session.clear()
    if request.method == "POST":
        return jsonify({"ok": True})
    return redirect(url_for("login_page", logged_out="1"))


@app.route("/api/me")
@login_required
def api_me():
    return jsonify({"user": current_user()})


# ---------------------------------------------------------------------------
# Dashboard API
# ---------------------------------------------------------------------------
@app.route("/api/dashboard")
@login_required
def api_dashboard():
    selected_date = (request.args.get("date") or date.today().isoformat()).strip()
    with get_connection() as conn:
        today_cases = [
            dict(r)
            for r in conn.execute(
                """
                SELECT c.*, u.full_name AS assigned_to_name, cr.full_name AS created_by_name
                FROM cases c
                LEFT JOIN users u ON u.id = c.assigned_to_id
                LEFT JOIN users cr ON cr.id = c.created_by_id
                WHERE c.hearing_date = ?
                ORDER BY c.id DESC
                """,
                (selected_date,),
            ).fetchall()
        ]
        total_cases = conn.execute("SELECT COUNT(*) FROM cases").fetchone()[0]
        active_cases = conn.execute(
            "SELECT COUNT(*) FROM cases WHERE status != 'Closed'"
        ).fetchone()[0]
        high_priority_cases = conn.execute(
            "SELECT COUNT(*) FROM cases WHERE status IN ('Hearing Today', 'Active')"
        ).fetchone()[0]
        decided_cases = conn.execute(
            "SELECT COUNT(*) FROM cases WHERE status = 'Closed'"
        ).fetchone()[0]
        total_clients = conn.execute("SELECT COUNT(*) FROM clients").fetchone()[0]
        total_tasks = conn.execute("SELECT COUNT(*) FROM tasks").fetchone()[0]
        completed_tasks = conn.execute(
            "SELECT COUNT(*) FROM tasks WHERE status = 'completed'"
        ).fetchone()[0]
        pending_leaves = conn.execute(
            "SELECT COUNT(*) FROM leaves WHERE status = 'pending'"
        ).fetchone()[0]
        unpaid_invoices = conn.execute(
            "SELECT COUNT(*) FROM invoices WHERE status = 'unpaid'"
        ).fetchone()[0]

    task_pct = round((completed_tasks / total_tasks) * 100) if total_tasks else 0

    return jsonify(
        {
            "today": selected_date,
            "today_cases": today_cases,
            "stats": {
                "today_cases_count": len(today_cases),
                "total_clients": total_clients,
                "total_cases": total_cases,
                "active_cases": active_cases,
                "high_priority_cases": high_priority_cases,
                "decided_cases": decided_cases,
                "total_tasks": total_tasks,
                "completed_tasks": completed_tasks,
                "task_completion_pct": task_pct,
                "pending_leaves": pending_leaves,
                "unpaid_invoices": unpaid_invoices,
                "notifications": pending_leaves + unpaid_invoices + (total_tasks - completed_tasks),
            },
        }
    )


# ---------------------------------------------------------------------------
# Users API (Super Admin Only for Creation / Management)
# ---------------------------------------------------------------------------
@app.route("/api/users", methods=["GET"])
@login_required
def list_users():
    me = current_user()
    with get_connection() as conn:
        if me["role"] == "super_admin":
            rows = conn.execute(
                """
                SELECT id, username, full_name, email, phone, designation, role, is_active, created_at,
                       CASE WHEN role = 'admin' THEN display_password ELSE '' END AS display_password
                FROM users
                ORDER BY CASE WHEN role = 'super_admin' THEN 0 ELSE 1 END, id ASC
                """
            ).fetchall()
        else:
            rows = conn.execute(
                """
                SELECT id, username, full_name, email, phone, designation, role, is_active, created_at
                FROM users
                ORDER BY CASE WHEN role = 'super_admin' THEN 0 ELSE 1 END, id ASC
                """
            ).fetchall()
    return jsonify({"users": [dict(r) for r in rows]})


@app.route("/api/users", methods=["POST"])
@super_admin_required
def create_user():
    data = request.get_json(silent=True) or {}
    username = (data.get("username") or "").strip().lower()
    full_name = (data.get("full_name") or "").strip()
    password = data.get("password") or ""
    role = data.get("role") or "admin"

    if not username or not full_name or len(password) < 4:
        return jsonify({"error": "Username, full name, and password (4+ chars) are required."}), 400
    if role not in ("admin", "super_admin"):
        return jsonify({"error": "Invalid role."}), 400

    me = current_user()
    with get_connection() as conn:
        exists = conn.execute("SELECT id FROM users WHERE username = ?", (username,)).fetchone()
        if exists:
            return jsonify({"error": f"Username '{username}' already exists."}), 409
        conn.execute(
            """
            INSERT INTO users (username, full_name, password_hash, display_password, role, created_by, created_at)
            VALUES (?, ?, ?, ?, ?, ?, ?)
            """,
            (username, full_name, generate_password_hash(password), password if role == "admin" else "", role, me["id"], now_iso()),
        )
    return jsonify({"ok": True, "message": f"User '{username}' created."}), 201


@app.route("/api/users/<int:user_id>/toggle", methods=["POST"])
@super_admin_required
def toggle_user(user_id):
    me = current_user()
    if user_id == me["id"]:
        return jsonify({"error": "You cannot deactivate your own account."}), 400
    with get_connection() as conn:
        row = conn.execute("SELECT id, is_active FROM users WHERE id = ?", (user_id,)).fetchone()
        if not row:
            return jsonify({"error": "User not found."}), 404
        new_state = 0 if row["is_active"] else 1
        conn.execute("UPDATE users SET is_active = ? WHERE id = ?", (new_state, user_id))
    return jsonify({"ok": True, "is_active": new_state})


@app.route("/api/users/<int:user_id>", methods=["PUT", "DELETE"])
@super_admin_required
def manage_user(user_id):
    me = current_user()
    if request.method == "PUT":
        data = request.get_json(silent=True) or {}
        with get_connection() as conn:
            row = conn.execute("SELECT * FROM users WHERE id = ?", (user_id,)).fetchone()
            if not row:
                return jsonify({"error": "User not found."}), 404
            full_name = (data.get("full_name") or row["full_name"]).strip()
            email = (data.get("email") if data.get("email") is not None else row["email"]).strip()
            phone = (data.get("phone") if data.get("phone") is not None else row["phone"]).strip()
            designation = (data.get("designation") if data.get("designation") is not None else row["designation"]).strip()
            new_pw = data.get("password") or ""
            if new_pw:
                if len(new_pw) < 4:
                    return jsonify({"error": "Password must be at least 4 characters."}), 400
                conn.execute(
                    """
                    UPDATE users SET full_name = ?, email = ?, phone = ?, designation = ?,
                           password_hash = ?, display_password = ? WHERE id = ?
                    """,
                    (full_name, email, phone, designation,
                     generate_password_hash(new_pw),
                     new_pw if row["role"] == "admin" else "",
                     user_id),
                )
            else:
                conn.execute(
                    "UPDATE users SET full_name = ?, email = ?, phone = ?, designation = ? WHERE id = ?",
                    (full_name, email, phone, designation, user_id),
                )
            log_event(conn, "UPDATE", f"Profile Updated - {full_name} (@{row['username']})", me["id"], me["full_name"])
        return jsonify({"ok": True, "message": "Profile updated."})

    if user_id == me["id"]:
        return jsonify({"error": "You cannot delete your own account."}), 400
    with get_connection() as conn:
        row = conn.execute("SELECT id, role FROM users WHERE id = ?", (user_id,)).fetchone()
        if not row:
            return jsonify({"error": "User not found."}), 404
        if row["role"] == "super_admin":
            return jsonify({"error": "Cannot delete a Super Admin account."}), 403
        conn.execute("DELETE FROM users WHERE id = ?", (user_id,))
    return jsonify({"ok": True})


@app.route("/api/profile", methods=["GET", "PUT"])
@login_required
def profile_api():
    me = current_user()
    if request.method == "GET":
        return jsonify({"user": me})
    if me["role"] != "super_admin":
        return jsonify({"error": "Forbidden: Only Super Admin can edit profile details."}), 403
    data = request.get_json(silent=True) or {}
    full_name = (data.get("full_name") or me["full_name"]).strip()
    email = (data.get("email") if data.get("email") is not None else me["email"]).strip()
    phone = (data.get("phone") if data.get("phone") is not None else me["phone"]).strip()
    designation = (data.get("designation") if data.get("designation") is not None else me["designation"]).strip()
    with get_connection() as conn:
        conn.execute(
            "UPDATE users SET full_name = ?, email = ?, phone = ?, designation = ? WHERE id = ?",
            (full_name, email, phone, designation, me["id"]),
        )
        log_event(conn, "UPDATE", f"Super Admin updated own profile ({full_name})", me["id"], full_name)
    return jsonify({"ok": True, "message": "Profile updated."})


# ---------------------------------------------------------------------------
# Cases API (Admin: add & update non-SuperAdmin cases, NO delete)
# ---------------------------------------------------------------------------
@app.route("/api/cases", methods=["GET"])
@login_required
def list_cases():
    with get_connection() as conn:
        rows = conn.execute(
            """
            SELECT c.*, u.full_name AS assigned_to_name, cr.full_name AS created_by_name
            FROM cases c
            LEFT JOIN users u ON u.id = c.assigned_to_id
            LEFT JOIN users cr ON cr.id = c.created_by_id
            ORDER BY c.hearing_date ASC, c.id DESC
            """
        ).fetchall()
    return jsonify({"cases": [dict(r) for r in rows]})


@app.route("/api/cases", methods=["POST"])
@login_required
def create_case():
    me = current_user()
    data = request.get_json(silent=True) or {}
    case_number = (data.get("case_number") or "").strip()
    title = (data.get("title") or "").strip()
    client_id = data.get("client_id")
    client_name = (data.get("client_name") or "").strip()
    court_name = (data.get("court_name") or "").strip()
    case_type = (data.get("case_type") or "Civil").strip()
    hearing_date = (data.get("hearing_date") or date.today().isoformat()).strip()
    status = (data.get("status") or "Active").strip()
    notes = (data.get("notes") or "").strip()
    assigned_to_id = data.get("assigned_to_id") or me["id"]

    if client_id:
        with get_connection() as conn:
            cl = conn.execute("SELECT name FROM clients WHERE id = ?", (client_id,)).fetchone()
            if not cl:
                return jsonify({"error": "Selected client not found."}), 404
            client_name = cl["name"]

    if not case_number or not title or not client_name or not court_name:
        return jsonify({"error": "Case number, title, client, and court name are required."}), 400

    ts = now_iso()
    with get_connection() as conn:
        exists = conn.execute("SELECT id FROM cases WHERE case_number = ?", (case_number,)).fetchone()
        if exists:
            return jsonify({"error": f"Case number '{case_number}' already exists."}), 409
        conn.execute(
            """
            INSERT INTO cases (
                case_number, title, client_name, court_name, case_type,
                hearing_date, status, notes, assigned_to_id,
                created_by_id, created_by_role, created_at, updated_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                case_number,
                title,
                client_name,
                court_name,
                case_type,
                hearing_date,
                status,
                notes,
                assigned_to_id,
                me["id"],
                me["role"],
                ts,
                ts,
            ),
        )
        log_event(conn, "CREATE", f"New Case {case_number} Created - {title}", me["id"], me["full_name"])
    return jsonify({"ok": True, "message": "Case added."}), 201


@app.route("/api/cases/<int:case_id>", methods=["PUT"])
@login_required
def update_case(case_id):
    me = current_user()
    data = request.get_json(silent=True) or {}
    with get_connection() as conn:
        row = conn.execute("SELECT * FROM cases WHERE id = ?", (case_id,)).fetchone()
        if not row:
            return jsonify({"error": "Case not found."}), 404

        # Strict Rule: Admin cannot change anything created/provided by Super Admin.
        if me["role"] != "super_admin" and row["created_by_role"] == "super_admin":
            return jsonify(
                {"error": "Forbidden: Admin cannot modify cases created by Super Admin."}
            ), 403

        status = (data.get("status") or row["status"]).strip()
        hearing_date = (data.get("hearing_date") or row["hearing_date"]).strip()
        notes = data.get("notes") if data.get("notes") is not None else row["notes"]
        title = (data.get("title") or row["title"]).strip()
        court_name = (data.get("court_name") or row["court_name"]).strip()

        conn.execute(
            """
            UPDATE cases
            SET title = ?, court_name = ?, hearing_date = ?, status = ?, notes = ?, updated_at = ?
            WHERE id = ?
            """,
            (title, court_name, hearing_date, status, notes, now_iso(), case_id),
        )
        log_event(conn, "UPDATE", f"Case Updated - {row['case_number']} (Status: {status})", me["id"], me["full_name"])
    return jsonify({"ok": True})


@app.route("/api/cases/<int:case_id>", methods=["DELETE"])
@super_admin_required
def delete_case(case_id):
    me = current_user()
    with get_connection() as conn:
        row = conn.execute("SELECT id, case_number FROM cases WHERE id = ?", (case_id,)).fetchone()
        if not row:
            return jsonify({"error": "Case not found."}), 404
        conn.execute("DELETE FROM cases WHERE id = ?", (case_id,))
        log_event(conn, "DELETE", f"Case Deleted - {row['case_number']}", me["id"], me["full_name"])
    return jsonify({"ok": True})


# ---------------------------------------------------------------------------
# Tasks API (Anyone can create/assign; assignee/creator/Super Admin completes)
# ---------------------------------------------------------------------------
@app.route("/api/tasks", methods=["GET"])
@login_required
def list_tasks():
    with get_connection() as conn:
        rows = conn.execute(
            """
            SELECT t.*,
                   cr.full_name AS created_by_name,
                   asg.full_name AS assigned_to_name,
                   cmp.full_name AS completed_by_name,
                   cl.name AS client_name,
                   c.case_number, c.title AS case_title
            FROM tasks t
            LEFT JOIN users cr ON cr.id = t.created_by_id
            LEFT JOIN users asg ON asg.id = t.assigned_to_id
            LEFT JOIN users cmp ON cmp.id = t.completed_by_id
            LEFT JOIN clients cl ON cl.id = t.client_id
            LEFT JOIN cases c ON c.id = t.case_id
            ORDER BY CASE WHEN t.status = 'pending' THEN 0 ELSE 1 END, t.due_date ASC, t.id DESC
            """
        ).fetchall()
    return jsonify({"tasks": [dict(r) for r in rows]})


@app.route("/api/tasks", methods=["POST"])
@login_required
def create_task():
    me = current_user()
    data = request.get_json(silent=True) or {}
    title = (data.get("title") or "").strip()
    description = (data.get("description") or "").strip()
    client_id = data.get("client_id")
    case_id = data.get("case_id") or None
    assigned_to_id = data.get("assigned_to_id") or me["id"]
    due_date = (data.get("due_date") or date.today().isoformat()).strip()
    priority = (data.get("priority") or "Medium").strip()

    if not title or not client_id:
        return jsonify({"error": "Task title and Client are required."}), 400

    with get_connection() as conn:
        client = conn.execute("SELECT id, name FROM clients WHERE id = ?", (client_id,)).fetchone()
        if not client:
            return jsonify({"error": "Selected client not found."}), 404
        assignee = conn.execute("SELECT id FROM users WHERE id = ?", (assigned_to_id,)).fetchone()
        if not assignee:
            return jsonify({"error": "Assigned user not found."}), 404
        conn.execute(
            """
            INSERT INTO tasks (
                title, description, client_id, case_id, created_by_id, created_by_role,
                assigned_to_id, due_date, priority, status, created_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, 'pending', ?)
            """,
            (title, description, client_id, case_id, me["id"], me["role"], assigned_to_id, due_date, priority, now_iso()),
        )
        log_event(conn, "CREATE", f"Task Created - {title} (Client: {client['name']})", me["id"], me["full_name"])
        push_notification(
            conn,
            assigned_to_id,
            "task",
            "New Task Assigned",
            f"{title} (Client: {client['name']}, Due: {due_date})",
            me["full_name"],
        )
    return jsonify({"ok": True, "message": "Task created."}), 201


@app.route("/api/tasks/<int:task_id>/complete", methods=["POST"])
@login_required
def complete_task(task_id):
    me = current_user()
    with get_connection() as conn:
        row = conn.execute("SELECT * FROM tasks WHERE id = ?", (task_id,)).fetchone()
        if not row:
            return jsonify({"error": "Task not found."}), 404

        if row["status"] == "completed":
            return jsonify({"ok": True, "message": "Task is already completed."})

        # Assignee, creator (if not overriding Super Admin), or Super Admin can mark complete
        if me["role"] != "super_admin" and me["id"] not in (row["assigned_to_id"], row["created_by_id"]):
            return jsonify({"error": "Only the assigned user, creator, or Super Admin can complete this task."}), 403

        conn.execute(
            """
            UPDATE tasks
            SET status = 'completed', completed_by_id = ?, completed_at = ?
            WHERE id = ?
            """,
            (me["id"], now_iso(), task_id),
        )
        log_event(conn, "UPDATE", f"Task Completed - {row['title']}", me["id"], me["full_name"])
    return jsonify({"ok": True, "message": "Task marked as completed."})


@app.route("/api/tasks/<int:task_id>/verify", methods=["GET"])
@login_required
def verify_task(task_id):
    with get_connection() as conn:
        row = conn.execute(
            """
            SELECT t.id, t.title, t.status, t.completed_at, u.full_name AS assigned_to_name
            FROM tasks t
            LEFT JOIN users u ON u.id = t.assigned_to_id
            WHERE t.id = ?
            """,
            (task_id,),
        ).fetchone()
    if not row:
        return jsonify({"error": "Task not found."}), 404
    return jsonify(
        {
            "task": dict(row),
            "is_completed": row["status"] == "completed",
        }
    )


@app.route("/api/tasks/<int:task_id>", methods=["DELETE"])
@super_admin_required
def delete_task(task_id):
    with get_connection() as conn:
        row = conn.execute("SELECT id FROM tasks WHERE id = ?", (task_id,)).fetchone()
        if not row:
            return jsonify({"error": "Task not found."}), 404
        conn.execute("DELETE FROM tasks WHERE id = ?", (task_id,))
    return jsonify({"ok": True})


# ---------------------------------------------------------------------------
# Leaves API (including Early Leave popup from any date)
# ---------------------------------------------------------------------------
@app.route("/api/leaves", methods=["GET"])
@login_required
def list_leaves():
    with get_connection() as conn:
        rows = conn.execute(
            """
            SELECT l.*, u.full_name AS user_name, u.role AS user_role,
                   rv.full_name AS reviewed_by_name
            FROM leaves l
            JOIN users u ON u.id = l.user_id
            LEFT JOIN users rv ON rv.id = l.reviewed_by_id
            ORDER BY l.id DESC
            """
        ).fetchall()
    return jsonify({"leaves": [dict(r) for r in rows]})


@app.route("/api/leaves", methods=["POST"])
@login_required
def apply_leave():
    me = current_user()
    data = request.get_json(silent=True) or {}
    leave_type = (data.get("leave_type") or "Early Leave").strip()
    from_date = (data.get("from_date") or "").strip()
    to_date = (data.get("to_date") or from_date).strip()
    early_time = (data.get("early_time") or "").strip()
    reason = (data.get("reason") or "").strip()

    if not from_date or not reason:
        return jsonify({"error": "Date and reason are required."}), 400
    if leave_type == "Early Leave" and not early_time:
        return jsonify({"error": "Please select an early departure time."}), 400

    with get_connection() as conn:
        conn.execute(
            """
            INSERT INTO leaves (
                user_id, leave_type, from_date, to_date, early_time, reason, status, created_at
            ) VALUES (?, ?, ?, ?, ?, ?, 'pending', ?)
            """,
            (me["id"], leave_type, from_date, to_date, early_time, reason, now_iso()),
        )
        log_event(conn, "CREATE", f"{leave_type} Applied ({from_date})", me["id"], me["full_name"])
    return jsonify({"ok": True, "message": f"{leave_type} application submitted."}), 201


@app.route("/api/leaves/<int:leave_id>/review", methods=["POST"])
@super_admin_required
def review_leave(leave_id):
    me = current_user()
    data = request.get_json(silent=True) or {}
    decision = data.get("status")
    if decision not in ("approved", "rejected"):
        return jsonify({"error": "Decision must be 'approved' or 'rejected'."}), 400
    with get_connection() as conn:
        row = conn.execute("SELECT id, user_id, leave_type, from_date FROM leaves WHERE id = ?", (leave_id,)).fetchone()
        if not row:
            return jsonify({"error": "Leave record not found."}), 404
        conn.execute(
            "UPDATE leaves SET status = ?, reviewed_by_id = ?, reviewed_at = ? WHERE id = ?",
            (decision, me["id"], now_iso(), leave_id),
        )
        log_event(conn, "UPDATE", f"Leave #{leave_id} {decision.title()}", me["id"], me["full_name"])
        push_notification(
            conn,
            row["user_id"],
            "leave",
            f"Leave {decision.title()}",
            f"Your {row['leave_type']} for {row['from_date']} was {decision}.",
            me["full_name"],
        )
    return jsonify({"ok": True})


@app.route("/api/leaves/<int:leave_id>", methods=["PUT", "DELETE"])
@super_admin_required
def manage_leave(leave_id):
    me = current_user()
    if request.method == "DELETE":
        with get_connection() as conn:
            conn.execute("DELETE FROM leaves WHERE id = ?", (leave_id,))
            log_event(conn, "DELETE", f"Leave #{leave_id} Deleted", me["id"], me["full_name"])
        return jsonify({"ok": True})

    data = request.get_json(silent=True) or {}
    with get_connection() as conn:
        row = conn.execute("SELECT * FROM leaves WHERE id = ?", (leave_id,)).fetchone()
        if not row:
            return jsonify({"error": "Leave record not found."}), 404
        leave_type = (data.get("leave_type") or row["leave_type"]).strip()
        from_date = (data.get("from_date") or row["from_date"]).strip()
        to_date = (data.get("to_date") or row["to_date"]).strip()
        early_time = (data.get("early_time") if data.get("early_time") is not None else row["early_time"]).strip()
        reason = (data.get("reason") or row["reason"]).strip()
        status = (data.get("status") or row["status"]).strip()
        if status not in ("pending", "approved", "rejected"):
            return jsonify({"error": "Invalid leave status."}), 400
        conn.execute(
            """
            UPDATE leaves
            SET leave_type = ?, from_date = ?, to_date = ?, early_time = ?, reason = ?, status = ?
            WHERE id = ?
            """,
            (leave_type, from_date, to_date, early_time, reason, status, leave_id),
        )
        log_event(conn, "UPDATE", f"Leave #{leave_id} Edited ({leave_type}, {status})", me["id"], me["full_name"])
    return jsonify({"ok": True, "message": "Leave updated."})


@app.route("/api/leaves/<int:leave_id>/redo", methods=["POST"])
@super_admin_required
def redo_leave(leave_id):
    me = current_user()
    with get_connection() as conn:
        row = conn.execute("SELECT id FROM leaves WHERE id = ?", (leave_id,)).fetchone()
        if not row:
            return jsonify({"error": "Leave record not found."}), 404
        conn.execute(
            "UPDATE leaves SET status = 'pending', reviewed_by_id = NULL, reviewed_at = NULL WHERE id = ?",
            (leave_id,),
        )
        log_event(conn, "UPDATE", f"Leave #{leave_id} Reset to Pending (Redo)", me["id"], me["full_name"])
    return jsonify({"ok": True, "message": "Leave reset to pending for re-review."})


# ---------------------------------------------------------------------------
# Expenses API (Verify Task Completion -> Add -> Verify & Accept)
# ---------------------------------------------------------------------------
@app.route("/api/expenses", methods=["GET"])
@login_required
def list_expenses():
    with get_connection() as conn:
        rows = conn.execute(
            """
            SELECT e.*,
                   t.title AS task_title, t.status AS task_status,
                   sb.full_name AS submitted_by_name,
                   vb.full_name AS verified_by_name
            FROM expenses e
            JOIN tasks t ON t.id = e.task_id
            JOIN users sb ON sb.id = e.submitted_by_id
            LEFT JOIN users vb ON vb.id = e.verified_by_id
            ORDER BY e.id DESC
            """
        ).fetchall()
    return jsonify({"expenses": [dict(r) for r in rows]})


@app.route("/api/expenses", methods=["POST"])
@login_required
def create_expense():
    me = current_user()
    data = request.get_json(silent=True) or {}
    title = (data.get("title") or "").strip()
    category = (data.get("category") or "Court Filing").strip()
    expense_date = (data.get("expense_date") or date.today().isoformat()).strip()
    description = (data.get("description") or "").strip()
    task_id = data.get("task_id")

    try:
        amount = float(data.get("amount", 0))
    except (TypeError, ValueError):
        return jsonify({"error": "Invalid amount."}), 400

    if not title or amount <= 0 or not task_id:
        return jsonify({"error": "Title, positive amount, and linked task are required."}), 400

    with get_connection() as conn:
        task = conn.execute("SELECT id, title, status FROM tasks WHERE id = ?", (task_id,)).fetchone()
        if not task:
            return jsonify({"error": "Selected task does not exist."}), 404

        # Enforce: First verify that the task was completed!
        if task["status"] != "completed":
            return jsonify(
                {
                    "error": f"Task '{task['title']}' is not completed yet. Complete and verify the task before adding expenses."
                }
            ), 400

        conn.execute(
            """
            INSERT INTO expenses (
                title, category, amount, expense_date, description, task_id,
                submitted_by_id, submitted_by_role, task_verified, status, created_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, 1, 'pending_verification', ?)
            """,
            (title, category, amount, expense_date, description, task_id, me["id"], me["role"], now_iso()),
        )
    return jsonify({"ok": True, "message": "Task verified as completed. Expense submitted for acceptance."}), 201


@app.route("/api/expenses/<int:expense_id>/verify-accept", methods=["POST"])
@super_admin_required
def verify_and_accept_expense(expense_id):
    me = current_user()
    with get_connection() as conn:
        row = conn.execute(
            """
            SELECT e.*, t.status AS task_status, t.title AS task_title
            FROM expenses e
            JOIN tasks t ON t.id = e.task_id
            WHERE e.id = ?
            """,
            (expense_id,),
        ).fetchone()
        if not row:
            return jsonify({"error": "Expense not found."}), 404
        if row["task_status"] != "completed":
            return jsonify(
                {"error": f"Cannot accept: linked task '{row['task_title']}' is not completed."}
            ), 400
        conn.execute(
            """
            UPDATE expenses
            SET task_verified = 1, status = 'accepted', verified_by_id = ?, verified_at = ?
            WHERE id = ?
            """,
            (me["id"], now_iso(), expense_id),
        )
    return jsonify({"ok": True, "message": "Task completion verified and expense accepted."})


@app.route("/api/expenses/<int:expense_id>/reject", methods=["POST"])
@super_admin_required
def reject_expense(expense_id):
    me = current_user()
    with get_connection() as conn:
        row = conn.execute("SELECT id FROM expenses WHERE id = ?", (expense_id,)).fetchone()
        if not row:
            return jsonify({"error": "Expense not found."}), 404
        conn.execute(
            "UPDATE expenses SET status = 'rejected', verified_by_id = ?, verified_at = ? WHERE id = ?",
            (me["id"], now_iso(), expense_id),
        )
    return jsonify({"ok": True})


@app.route("/api/expenses/<int:expense_id>", methods=["DELETE"])
@super_admin_required
def delete_expense(expense_id):
    with get_connection() as conn:
        conn.execute("DELETE FROM expenses WHERE id = ?", (expense_id,))
    return jsonify({"ok": True})


# ---------------------------------------------------------------------------
# Clients, Appointments, Messages & Invoices APIs
# ---------------------------------------------------------------------------
@app.route("/api/clients", methods=["GET", "POST"])
@login_required
def clients_api():
    me = current_user()
    if request.method == "GET":
        with get_connection() as conn:
            rows = conn.execute("SELECT * FROM clients ORDER BY id DESC").fetchall()
        return jsonify({"clients": [dict(r) for r in rows]})

    data = request.get_json(silent=True) or {}
    name = (data.get("name") or "").strip()
    if not name:
        return jsonify({"error": "Client name is required."}), 400
    with get_connection() as conn:
        cur = conn.execute(
            "INSERT INTO clients (name, email, phone, company, created_by_id, created_at) VALUES (?, ?, ?, ?, ?, ?)",
            (name, (data.get("email") or "").strip(), (data.get("phone") or "").strip(),
             (data.get("company") or "").strip(), me["id"], now_iso()),
        )
        new_id = cur.lastrowid
        log_event(conn, "CREATE", f"Client Added - {name}", me["id"], me["full_name"])
        row = conn.execute("SELECT * FROM clients WHERE id = ?", (new_id,)).fetchone()
    return jsonify({"ok": True, "client": dict(row)}), 201


@app.route("/api/clients/<int:client_id>", methods=["DELETE"])
@super_admin_required
def delete_client(client_id):
    with get_connection() as conn:
        conn.execute("DELETE FROM clients WHERE id = ?", (client_id,))
    return jsonify({"ok": True})


@app.route("/api/appointments", methods=["GET", "POST"])
@login_required
def appointments_api():
    me = current_user()
    if request.method == "GET":
        with get_connection() as conn:
            rows = conn.execute(
                """
                SELECT a.*, u.full_name AS assigned_to_name
                FROM appointments a
                LEFT JOIN users u ON u.id = a.assigned_to_id
                ORDER BY a.appt_date ASC, a.appt_time ASC
                """
            ).fetchall()
        return jsonify({"appointments": [dict(r) for r in rows]})

    data = request.get_json(silent=True) or {}
    title = (data.get("title") or "").strip()
    client_name = (data.get("client_name") or "").strip()
    appt_date = (data.get("appt_date") or date.today().isoformat()).strip()
    appt_time = (data.get("appt_time") or "11:00").strip()
    if not title or not client_name:
        return jsonify({"error": "Title and client name are required."}), 400
    with get_connection() as conn:
        conn.execute(
            """
            INSERT INTO appointments (title, client_name, appt_date, appt_time, notes, assigned_to_id, created_by_id, created_at)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (title, client_name, appt_date, appt_time, (data.get("notes") or "").strip(),
             data.get("assigned_to_id") or me["id"], me["id"], now_iso()),
        )
    return jsonify({"ok": True}), 201


@app.route("/api/messages", methods=["GET", "POST"])
@login_required
def messages_api():
    me = current_user()
    if request.method == "GET":
        with get_connection() as conn:
            rows = conn.execute(
                """
                SELECT m.*, s.full_name AS sender_name, r.full_name AS recipient_name
                FROM messages m
                JOIN users s ON s.id = m.sender_id
                JOIN users r ON r.id = m.recipient_id
                ORDER BY m.id DESC
                """
            ).fetchall()
        return jsonify({"messages": [dict(r) for r in rows]})

    data = request.get_json(silent=True) or {}
    recipient_id = data.get("recipient_id")
    body = (data.get("body") or "").strip()
    if not recipient_id or not body:
        return jsonify({"error": "Recipient and message body are required."}), 400
    with get_connection() as conn:
        conn.execute(
            "INSERT INTO messages (sender_id, recipient_id, body, created_at) VALUES (?, ?, ?, ?)",
            (me["id"], recipient_id, body, now_iso()),
        )
    return jsonify({"ok": True}), 201


@app.route("/api/invoices", methods=["GET", "POST"])
@login_required
def invoices_api():
    me = current_user()
    if request.method == "GET":
        inv_type = request.args.get("type")
        with get_connection() as conn:
            base_sql = """
                SELECT i.*,
                       t.title AS task_title, t.status AS task_status,
                       tm.full_name AS team_member_name
                FROM invoices i
                JOIN tasks t ON t.id = i.task_id
                LEFT JOIN users tm ON tm.id = i.team_member_id
            """
            if inv_type in ("client", "organization"):
                rows = conn.execute(base_sql + " WHERE i.invoice_type = ? ORDER BY i.id DESC", (inv_type,)).fetchall()
            else:
                rows = conn.execute(base_sql + " ORDER BY i.id DESC").fetchall()
        return jsonify({"invoices": [dict(r) for r in rows]})

    data = request.get_json(silent=True) or {}
    firm_entity = (data.get("firm_entity") or "Lawspicious").strip()
    inv_type = data.get("invoice_type") or "client"
    inv_num = (data.get("invoice_number") or "").strip()
    if not inv_num:
        inv_num = f"LEX-{date.today().year}-{int(datetime.now().timestamp()) % 10000:04d}"
    party = (data.get("party_name") or "").strip()
    inv_date = (data.get("invoice_date") or date.today().isoformat()).strip()
    due_date = (data.get("due_date") or inv_date).strip()
    task_id = data.get("task_id")
    team_member_id = data.get("team_member_id") or me["id"]
    gst_note = (data.get("gst_note") or "").strip()
    pan_number = (data.get("pan_number") or "").strip()
    req_status = (data.get("status") or "unpaid").lower()
    if req_status not in ("unpaid", "paid"):
        req_status = "unpaid"
    # Only Super Admin can create directly as 'paid'
    final_status = req_status if me["role"] == "super_admin" else "unpaid"
    pay_date = date.today().isoformat() if final_status == "paid" else "NA"

    import json
    re_cases = data.get("re_cases") or []
    services = data.get("services") or []
    re_cases_json = json.dumps(re_cases)
    services_json = json.dumps(services)

    try:
        if services:
            amount = sum(float(s.get("amount", 0) or 0) for s in services)
        else:
            amount = float(data.get("amount", 0))
    except (TypeError, ValueError):
        return jsonify({"error": "Invalid service amount."}), 400

    if not party or amount <= 0 or not task_id:
        return jsonify({"error": "Client/Party name, positive service amount, and completed task are required."}), 400

    with get_connection() as conn:
        task = conn.execute("SELECT id, title, status FROM tasks WHERE id = ?", (task_id,)).fetchone()
        if not task:
            return jsonify({"error": "Selected task does not exist."}), 404
        if task["status"] != "completed":
            return jsonify(
                {"error": f"Task '{task['title']}' is not completed yet. Complete the task before adding an invoice."}
            ), 400

        exists = conn.execute("SELECT id FROM invoices WHERE invoice_number = ?", (inv_num,)).fetchone()
        if exists:
            return jsonify({"error": f"Invoice '{inv_num}' already exists."}), 409

        conn.execute(
            """
            INSERT INTO invoices (
                firm_entity, invoice_type, invoice_number, party_name, amount, invoice_date, due_date,
                payment_date, status, task_id, task_verified, team_member_id,
                re_cases_json, services_json, gst_note, pan_number,
                created_by_id, created_by_role, created_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 1, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (firm_entity, inv_type, inv_num, party, amount, inv_date, due_date,
             pay_date, final_status, task_id, team_member_id,
             re_cases_json, services_json, gst_note, pan_number,
             me["id"], me["role"], now_iso()),
        )
        log_event(conn, "CREATE", f"New Invoice {inv_num} Created", me["id"], me["full_name"])
    return jsonify({"ok": True, "message": "Task verified as completed. Invoice added."}), 201


@app.route("/api/invoices/<int:inv_id>/verify-pay", methods=["POST"])
@super_admin_required
def verify_and_pay_invoice(inv_id):
    me = current_user()
    with get_connection() as conn:
        row = conn.execute(
            """
            SELECT i.*, t.status AS task_status, t.title AS task_title
            FROM invoices i
            JOIN tasks t ON t.id = i.task_id
            WHERE i.id = ?
            """,
            (inv_id,),
        ).fetchone()
        if not row:
            return jsonify({"error": "Invoice not found."}), 404
        if row["task_status"] != "completed":
            return jsonify({"error": f"Cannot mark paid: linked task '{row['task_title']}' is not completed."}), 400
        conn.execute(
            """
            UPDATE invoices
            SET status = 'paid', payment_date = ?, task_verified = 1, verified_by_id = ?, verified_at = ?
            WHERE id = ?
            """,
            (date.today().isoformat(), me["id"], now_iso(), inv_id),
        )
        log_event(conn, "UPDATE", f"Invoice {row['invoice_number']} Updated (Paid)", me["id"], me["full_name"])
        if row["team_member_id"]:
            push_notification(
                conn,
                row["team_member_id"],
                "invoice",
                "Invoice Paid",
                f"Invoice {row['invoice_number']} was verified and marked Paid.",
                me["full_name"],
            )
    return jsonify({"ok": True, "message": "Task verified and invoice marked Paid."})


@app.route("/api/invoices/<int:inv_id>/reject", methods=["POST"])
@super_admin_required
def reject_invoice(inv_id):
    me = current_user()
    with get_connection() as conn:
        conn.execute(
            "UPDATE invoices SET status = 'rejected', verified_by_id = ?, verified_at = ? WHERE id = ?",
            (me["id"], now_iso(), inv_id),
        )
    return jsonify({"ok": True})


@app.route("/api/invoices/<int:inv_id>", methods=["DELETE"])
@super_admin_required
def delete_invoice(inv_id):
    with get_connection() as conn:
        conn.execute("DELETE FROM invoices WHERE id = ?", (inv_id,))
    return jsonify({"ok": True})


@app.route("/api/invoices/export")
@super_admin_required
def export_invoices_csv():
    inv_type = request.args.get("type")
    with get_connection() as conn:
        sql = """
            SELECT i.invoice_number, i.invoice_type, i.invoice_date, i.payment_date,
                   i.party_name, i.amount, i.status, t.title AS task_title, tm.full_name AS team_member
            FROM invoices i
            JOIN tasks t ON t.id = i.task_id
            LEFT JOIN users tm ON tm.id = i.team_member_id
        """
        if inv_type in ("client", "organization"):
            rows = conn.execute(sql + " WHERE i.invoice_type = ? ORDER BY i.id DESC", (inv_type,)).fetchall()
        else:
            rows = conn.execute(sql + " ORDER BY i.id DESC").fetchall()

    import csv
    import io
    buf = io.StringIO()
    writer = csv.writer(buf)
    writer.writerow(["Invoice No", "Type", "Date", "Payment Date", "Client/Party", "Total", "Status", "Linked Task", "Team Member"])
    for r in rows:
        writer.writerow([r["invoice_number"], r["invoice_type"], r["invoice_date"], r["payment_date"],
                         r["party_name"], r["amount"], r["status"], r["task_title"], r["team_member"] or ""])

    from flask import Response
    return Response(
        buf.getvalue(),
        mimetype="text/csv",
        headers={"Content-Disposition": "attachment; filename=invoices_export.csv"},
    )


@app.route("/letterhead")
@login_required
def download_letterhead():
    html = """<!DOCTYPE html>
<html><head><meta charset="utf-8"><title>Lawspicious Law Firm Letterhead</title>
<style>body{font-family:Georgia,serif;max-width:800px;margin:40px auto;padding:30px;color:#111}
.hdr{border-bottom:2px solid #272727;padding-bottom:14px;margin-bottom:40px;display:flex;justify-content:space-between;align-items:flex-end}
.hdr h1{margin:0;font-size:26px} .meta{font-family:sans-serif;font-size:12px;color:#555;text-align:right}
.body{min-height:520px;border:1px dashed #ddd;padding:24px} .ftr{margin-top:30px;border-top:1px solid #ccc;padding-top:10px;font-family:sans-serif;font-size:11px;color:#666;text-align:center}
</style></head><body>
<div class="hdr"><div><img src="/static/lawspicious-logo.png" alt="Lawspicious" style="height:64px;"></div>
<div class="meta">High Court Chambers · Chamber 14<br>contact@lawspicious.local</div></div>
<div class="body"><p>Date: _____________________</p><p>To,</p><p>___________________________</p></div>
<div class="ftr">Lawspicious Law Firm ERP · Official Letterhead</div>
<script>window.print();</script></body></html>"""
    return html


# ---------------------------------------------------------------------------
# Super Admin: Announcements, Attendance, Performance Report & Export All Data
# ---------------------------------------------------------------------------
@app.route("/api/announcements", methods=["GET", "POST"])
@login_required
def announcements_api():
    me = current_user()
    if request.method == "GET":
        with get_connection() as conn:
            rows = conn.execute(
                """
                SELECT a.*, u.full_name AS author_name
                FROM announcements a
                JOIN users u ON u.id = a.created_by_id
                ORDER BY a.id DESC
                """
            ).fetchall()
        return jsonify({"announcements": [dict(r) for r in rows]})

    if me["role"] != "super_admin":
        return jsonify({"error": "Forbidden: Only Super Admin can post announcements."}), 403
    data = request.get_json(silent=True) or {}
    title = (data.get("title") or "").strip()
    body = (data.get("body") or "").strip()
    if not title or not body:
        return jsonify({"error": "Title and message body are required."}), 400
    with get_connection() as conn:
        conn.execute(
            "INSERT INTO announcements (title, body, created_by_id, created_at) VALUES (?, ?, ?, ?)",
            (title, body, me["id"], now_iso()),
        )
        log_event(conn, "CREATE", f"Announcement Published - {title}", me["id"], me["full_name"])
        push_notification(conn, None, "announcement", f"Announcement: {title}", body, me["full_name"])
    return jsonify({"ok": True}), 201


@app.route("/api/announcements/<int:ann_id>", methods=["DELETE"])
@super_admin_required
def delete_announcement(ann_id):
    with get_connection() as conn:
        conn.execute("DELETE FROM announcements WHERE id = ?", (ann_id,))
    return jsonify({"ok": True})


@app.route("/api/notifications", methods=["GET"])
@login_required
def notifications_api():
    me = current_user()
    with get_connection() as conn:
        rows = conn.execute(
            """
            SELECT n.*,
                   CASE WHEN nr.notification_id IS NOT NULL THEN 1 ELSE 0 END AS is_read
            FROM notifications n
            LEFT JOIN notification_reads nr
              ON nr.notification_id = n.id AND nr.user_id = ?
            WHERE n.target_user_id IS NULL OR n.target_user_id = ?
            ORDER BY n.id DESC LIMIT 30
            """,
            (me["id"], me["id"]),
        ).fetchall()
    items = [dict(r) for r in rows]
    unread_count = sum(1 for x in items if not x["is_read"])
    return jsonify({"notifications": items, "unread_count": unread_count})


@app.route("/api/notifications/mark-read", methods=["POST"])
@login_required
def mark_notifications_read():
    me = current_user()
    ts = now_iso()
    with get_connection() as conn:
        ids = conn.execute(
            """
            SELECT id FROM notifications
            WHERE target_user_id IS NULL OR target_user_id = ?
            """,
            (me["id"],),
        ).fetchall()
        for r in ids:
            conn.execute(
                "INSERT OR IGNORE INTO notification_reads (user_id, notification_id, read_at) VALUES (?, ?, ?)",
                (me["id"], r["id"], ts),
            )
    return jsonify({"ok": True})


@app.route("/api/attendance", methods=["GET", "POST"])
@login_required
def attendance_api():
    me = current_user()
    if request.method == "GET":
        with get_connection() as conn:
            rows = conn.execute(
                """
                SELECT a.*, u.full_name AS user_name, u.role AS user_role
                FROM attendance a
                JOIN users u ON u.id = a.user_id
                ORDER BY a.att_date DESC, a.id DESC
                """
            ).fetchall()
        return jsonify({"attendance": [dict(r) for r in rows]})

    data = request.get_json(silent=True) or {}
    action = data.get("action") or "check_in"
    today = date.today().isoformat()
    time_now = datetime.now().strftime("%H:%M")

    with get_connection() as conn:
        existing = conn.execute(
            "SELECT * FROM attendance WHERE user_id = ? AND att_date = ?",
            (me["id"], today),
        ).fetchone()
        if action == "check_in":
            if existing:
                return jsonify({"error": "Already checked in today."}), 400
            conn.execute(
                "INSERT INTO attendance (user_id, att_date, check_in, status, created_at) VALUES (?, ?, ?, 'Present', ?)",
                (me["id"], today, time_now, now_iso()),
            )
            return jsonify({"ok": True, "message": f"Checked in at {time_now}."}), 201
        else:
            if not existing:
                return jsonify({"error": "No check-in found for today."}), 400
            conn.execute(
                "UPDATE attendance SET check_out = ? WHERE id = ?",
                (time_now, existing["id"]),
            )
            return jsonify({"ok": True, "message": f"Checked out at {time_now}."})


@app.route("/api/performance", methods=["GET"])
@super_admin_required
def performance_api():
    with get_connection() as conn:
        users = conn.execute("SELECT id, full_name, username, role FROM users ORDER BY id ASC").fetchall()
        report = []
        for u in users:
            uid = u["id"]
            cases_assigned = conn.execute("SELECT COUNT(*) FROM cases WHERE assigned_to_id = ?", (uid,)).fetchone()[0]
            tasks_total = conn.execute("SELECT COUNT(*) FROM tasks WHERE assigned_to_id = ?", (uid,)).fetchone()[0]
            tasks_done = conn.execute("SELECT COUNT(*) FROM tasks WHERE assigned_to_id = ? AND status = 'completed'", (uid,)).fetchone()[0]
            leaves_cnt = conn.execute("SELECT COUNT(*) FROM leaves WHERE user_id = ?", (uid,)).fetchone()[0]
            inv_total = conn.execute("SELECT COALESCE(SUM(amount), 0) FROM invoices WHERE team_member_id = ?", (uid,)).fetchone()[0]
            report.append({
                "id": uid,
                "full_name": u["full_name"],
                "role": u["role"],
                "cases_assigned": cases_assigned,
                "tasks_total": tasks_total,
                "tasks_done": tasks_done,
                "completion_rate": round((tasks_done / tasks_total) * 100) if tasks_total else 0,
                "leaves_count": leaves_cnt,
                "invoice_volume": inv_total,
            })
    return jsonify({"report": report})


@app.route("/api/export-all", methods=["GET"])
@super_admin_required
def export_all_data():
    import json
    from flask import Response
    with get_connection() as conn:
        payload = {}
        for tbl in ("users", "cases", "clients", "appointments", "tasks", "leaves", "invoices", "announcements", "attendance"):
            cols = "id, username, full_name, role, is_active, created_at" if tbl == "users" else "*"
            rows = conn.execute(f"SELECT {cols} FROM {tbl}").fetchall()
            payload[tbl] = [dict(r) for r in rows]
    return Response(
        json.dumps(payload, indent=2),
        mimetype="application/json",
        headers={"Content-Disposition": f"attachment; filename=lawspicious_backup_{date.today().isoformat()}.json"},
    )


@app.route("/api/logs", methods=["GET", "DELETE"])
@super_admin_required
def logs_api():
    me = current_user()
    if request.method == "DELETE":
        with get_connection() as conn:
            conn.execute("DELETE FROM activity_logs")
            log_event(conn, "DELETE", "Logs cleared by Super Admin", me["id"], me["full_name"])
        return jsonify({"ok": True})

    with get_connection() as conn:
        rows = conn.execute(
            "SELECT * FROM activity_logs ORDER BY id DESC LIMIT 500"
        ).fetchall()
    return jsonify({"logs": [dict(r) for r in rows]})


if __name__ == "__main__":
    import socket
    port = 5050
    if len(sys.argv) > 1:
        try:
            port = int(sys.argv[1])
        except ValueError:
            pass
    try:
        s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        s.connect(("8.8.8.8", 80))
        lan_ip = s.getsockname()[0]
        s.close()
    except Exception:
        lan_ip = "127.0.0.1"
    print("\n" + "=" * 60)
    print("  Lawspicious — Law Firm ERP")
    print(f"  Desktop / Laptop : http://127.0.0.1:{port}")
    print(f"  Mobile / Tablet  : http://{lan_ip}:{port}  (same Wi-Fi)")
    print("  Demo Super Admin : superadmin / super123")
    print("  Demo Admin A     : admin_a    / admin123")
    print("  Demo Admin B     : admin_b    / admin123")
    print("=" * 60 + "\n")
    app.run(host="0.0.0.0", port=port, debug=False)
