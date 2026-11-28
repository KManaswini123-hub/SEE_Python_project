import hmac
import os
import secrets
import sqlite3
from datetime import date
from functools import wraps
from pathlib import Path

from flask import (
    Flask,
    abort,
    flash,
    g,
    redirect,
    render_template,
    request,
    session,
    url_for,
)
from werkzeug.security import check_password_hash, generate_password_hash


DEFAULT_ACCOUNTS = (
    ("manager", "manager123", "Taylor Reed", "manager", None),
    ("manaswini", "employee123", "Manaswini", "employee", "EMP001"),
    ("sam", "employee123", "Sam Patel", "employee", "EMP002"),
)


def close_db(error=None):
    db = g.pop("db", None)
    if db is not None:
        db.close()


def create_app(test_config=None):
    app = Flask(__name__, instance_relative_config=True)
    app.config.from_mapping(
        SECRET_KEY=os.environ.get("SECRET_KEY", "local-development-key-change-me"),
        DATABASE=str(Path(app.instance_path) / "leave_manager.sqlite3"),
    )
    if test_config:
        app.config.update(test_config)
    Path(app.instance_path).mkdir(parents=True, exist_ok=True)
    app.teardown_appcontext(close_db)

    with app.app_context():
        init_db()

    @app.before_request
    def protect_forms():
        if request.method == "POST":
            submitted_token = request.form.get("_csrf_token", "")
            session_token = session.get("_csrf_token", "")
            if not session_token or not hmac.compare_digest(
                submitted_token, session_token
            ):
                abort(400, description="Your form session expired. Please try again.")

    @app.context_processor
    def inject_template_values():
        if "_csrf_token" not in session:
            session["_csrf_token"] = secrets.token_urlsafe(32)
        return {"csrf_token": session["_csrf_token"], "today": date.today().isoformat()}

    @app.route("/")
    def index():
        if g.get("user"):
            return redirect(url_for("dashboard"))
        return redirect(url_for("login"))

    @app.route("/login", methods=("GET", "POST"))
    def login():
        if g.get("user"):
            return redirect(url_for("dashboard"))
        if request.method == "POST":
            username = request.form.get("username", "").strip().lower()
            password = request.form.get("password", "")
            db = get_db()
            attempts = db.execute(
                "SELECT failed_attempts, locked FROM login_attempts WHERE username = ?",
                (username,),
            ).fetchone()

            if attempts and attempts["locked"]:
                flash("This account is locked after 3 failed attempts.", "error")
            else:
                user = db.execute(
                    "SELECT * FROM users WHERE username = ?", (username,)
                ).fetchone()
                if user and check_password_hash(user["password_hash"], password):
                    db.execute("DELETE FROM login_attempts WHERE username = ?", (username,))
                    db.commit()
                    session.clear()
                    session["user_id"] = user["id"]
                    flash(f"Welcome back, {user['full_name'].split()[0]}.", "success")
                    return redirect(url_for("dashboard"))

                failed_attempts = (attempts["failed_attempts"] if attempts else 0) + 1
                locked = int(failed_attempts >= 3)
                db.execute(
                    """
                    INSERT INTO login_attempts (username, failed_attempts, locked)
                    VALUES (?, ?, ?)
                    ON CONFLICT(username) DO UPDATE SET
                        failed_attempts = excluded.failed_attempts,
                        locked = excluded.locked
                    """,
                    (username, failed_attempts, locked),
                )
                db.commit()
                if locked:
                    flash("Too many failed attempts. This account is now locked.", "error")
                else:
                    remaining = 3 - failed_attempts
                    flash(
                        f"Incorrect username or password. {remaining} "
                        f"{'attempt' if remaining == 1 else 'attempts'} remaining.",
                        "error",
                    )
        return render_template("login.html")

    @app.route("/logout", methods=("POST",))
    def logout():
        session.clear()
        flash("You have been logged out.", "success")
        return redirect(url_for("login"))

    @app.route("/dashboard")
    @login_required
    def dashboard():
        if g.user["role"] == "manager":
            return redirect(url_for("manager_dashboard"))
        return redirect(url_for("employee_dashboard"))

    @app.route("/employee")
    @role_required("employee")
    def employee_dashboard():
        requests_list = get_db().execute(
            """
            SELECT * FROM leave_requests
            WHERE employee_id = ?
            ORDER BY created_at DESC, id DESC
            """,
            (g.user["id"],),
        ).fetchall()
        return render_template(
            "employee_dashboard.html",
            leave_requests=requests_list,
            count_leave_days=count_leave_days,
        )

    @app.route("/leave/apply", methods=("POST",))
    @role_required("employee")
    def apply_for_leave():
        from_value = request.form.get("from_date", "")
        to_value = request.form.get("to_date", "")
        reason = request.form.get("reason", "").strip()
        try:
            start_date = date.fromisoformat(from_value)
            end_date = date.fromisoformat(to_value)
        except ValueError:
            flash("Enter valid start and end dates.", "error")
            return redirect(url_for("employee_dashboard"))

        if start_date < date.today():
            flash("The start date cannot be in the past.", "error")
            return redirect(url_for("employee_dashboard"))
        if end_date < start_date:
            flash("The end date cannot be before the start date.", "error")
            return redirect(url_for("employee_dashboard"))
        if not reason or len(reason) > 500:
            flash("Please provide a reason of up to 500 characters.", "error")
            return redirect(url_for("employee_dashboard"))
        if count_leave_days(start_date, end_date) == 0:
            flash("A leave request must include at least one non-Sunday.", "error")
            return redirect(url_for("employee_dashboard"))

        db = get_db()
        db.execute("BEGIN IMMEDIATE")
        overlap = db.execute(
            """
            SELECT id FROM leave_requests
            WHERE employee_id = ?
              AND status IN ('Pending', 'Approved')
              AND from_date <= ? AND to_date >= ?
            LIMIT 1
            """,
            (g.user["id"], end_date.isoformat(), start_date.isoformat()),
        ).fetchone()
        if overlap:
            db.rollback()
            flash("Those dates overlap a pending or approved leave request.", "error")
            return redirect(url_for("employee_dashboard"))

        db.execute(
            """
            INSERT INTO leave_requests (employee_id, from_date, to_date, reason)
            VALUES (?, ?, ?, ?)
            """,
            (g.user["id"], start_date.isoformat(), end_date.isoformat(), reason),
        )
        db.commit()
        flash("Your leave request has been submitted for review.", "success")
        return redirect(url_for("employee_dashboard"))

    @app.route("/manager")
    @role_required("manager")
    def manager_dashboard():
        pending_requests = get_db().execute(
            """
            SELECT leave_requests.*, users.full_name, users.employee_number,
                   users.leave_balance
            FROM leave_requests
            JOIN users ON users.id = leave_requests.employee_id
            WHERE leave_requests.status = 'Pending'
            ORDER BY leave_requests.created_at, leave_requests.id
            """
        ).fetchall()
        return render_template(
            "manager_dashboard.html",
            pending_requests=pending_requests,
            count_leave_days=count_leave_days,
        )

    @app.route("/manager/requests/<int:request_id>/<decision>", methods=("POST",))
    @role_required("manager")
    def review_request(request_id, decision):
        if decision not in ("approve", "reject"):
            abort(404)
        db = get_db()
        db.execute("BEGIN IMMEDIATE")
        leave = db.execute(
            "SELECT * FROM leave_requests WHERE id = ?", (request_id,)
        ).fetchone()
        if not leave or leave["status"] != "Pending":
            db.rollback()
            flash("This request is no longer pending.", "error")
            return redirect(url_for("manager_dashboard"))

        if decision == "approve":
            days = count_leave_days(
                date.fromisoformat(leave["from_date"]),
                date.fromisoformat(leave["to_date"]),
            )
            employee = db.execute(
                "SELECT leave_balance FROM users WHERE id = ?", (leave["employee_id"],)
            ).fetchone()
            if days > employee["leave_balance"]:
                db.rollback()
                flash(
                    "This request exceeds the employee's remaining leave balance.",
                    "error",
                )
                return redirect(url_for("manager_dashboard"))
            db.execute(
                "UPDATE users SET leave_balance = leave_balance - ? WHERE id = ?",
                (days, leave["employee_id"]),
            )
            new_status = "Approved"
            message = f"Request approved. {days} leave day(s) deducted."
        else:
            new_status = "Rejected"
            message = "Request rejected."
        db.execute(
            "UPDATE leave_requests SET status = ?, reviewed_by = ? WHERE id = ?",
            (new_status, g.user["id"], request_id),
        )
        db.commit()
        flash(message, "success")
        return redirect(url_for("manager_dashboard"))

    @app.cli.command("reset-lockout")
    def reset_lockout():
        """Clear failed login attempts for a username."""
        import click

        username = click.prompt("Username to unlock").strip().lower()
        db = get_db()
        db.execute("DELETE FROM login_attempts WHERE username = ?", (username,))
        db.commit()
        click.echo(f"Cleared login lockout for {username}.")

    @app.before_request
    def load_logged_in_user():
        user_id = session.get("user_id")
        g.user = (
            get_db().execute("SELECT * FROM users WHERE id = ?", (user_id,)).fetchone()
            if user_id
            else None
        )

    return app


def get_db():
    if "db" not in g:
        connection = sqlite3.connect(current_app_config_database())
        connection.row_factory = sqlite3.Row
        connection.execute("PRAGMA foreign_keys = ON")
        g.db = connection
    return g.db


def current_app_config_database():
    from flask import current_app

    return current_app.config["DATABASE"]


def init_db():
    db = get_db()
    db.executescript(
        """
        CREATE TABLE IF NOT EXISTS users (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            username TEXT NOT NULL UNIQUE,
            password_hash TEXT NOT NULL,
            full_name TEXT NOT NULL,
            role TEXT NOT NULL CHECK (role IN ('employee', 'manager')),
            employee_number TEXT UNIQUE,
            leave_balance INTEGER NOT NULL DEFAULT 12 CHECK (leave_balance >= 0)
        );
        CREATE TABLE IF NOT EXISTS login_attempts (
            username TEXT PRIMARY KEY,
            failed_attempts INTEGER NOT NULL DEFAULT 0,
            locked INTEGER NOT NULL DEFAULT 0 CHECK (locked IN (0, 1))
        );
        CREATE TABLE IF NOT EXISTS leave_requests (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            employee_id INTEGER NOT NULL REFERENCES users(id),
            from_date TEXT NOT NULL,
            to_date TEXT NOT NULL,
            reason TEXT NOT NULL,
            status TEXT NOT NULL DEFAULT 'Pending'
                CHECK (status IN ('Pending', 'Approved', 'Rejected')),
            created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
            reviewed_by INTEGER REFERENCES users(id)
        );
        """
    )
    for username, password, full_name, role, employee_number in DEFAULT_ACCOUNTS:
        db.execute(
            """
            INSERT OR IGNORE INTO users
                (username, password_hash, full_name, role, employee_number)
            VALUES (?, ?, ?, ?, ?)
            """,
            (
                username,
                generate_password_hash(password),
                full_name,
                role,
                employee_number,
            ),
        )
    db.commit()


def count_leave_days(start_date, end_date):
    """Count calendar days in a date range, excluding Sundays."""
    if isinstance(start_date, str):
        start_date = date.fromisoformat(start_date)
    if isinstance(end_date, str):
        end_date = date.fromisoformat(end_date)
    days = 0
    current_day = start_date
    while current_day <= end_date:
        if current_day.weekday() != 6:
            days += 1
        current_day = date.fromordinal(current_day.toordinal() + 1)
    return days


def login_required(view):
    @wraps(view)
    def wrapped_view(**kwargs):
        if g.get("user") is None:
            flash("Please log in to continue.", "error")
            return redirect(url_for("login"))
        return view(**kwargs)

    return wrapped_view


def role_required(role):
    def decorator(view):
        @wraps(view)
        @login_required
        def wrapped_view(**kwargs):
            if g.user["role"] != role:
                abort(403)
            return view(**kwargs)

        return wrapped_view

    return decorator


app = create_app()


if __name__ == "__main__":
    app.run(debug=os.environ.get("FLASK_DEBUG") == "1")
