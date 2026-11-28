import tempfile
import unittest
from datetime import date, timedelta
from pathlib import Path

from app import count_leave_days, create_app


class LeaveManagerTests(unittest.TestCase):
    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory()
        database = str(Path(self.temp_dir.name) / "test.sqlite3")
        self.app = create_app(
            {
                "TESTING": True,
                "SECRET_KEY": "test-key",
                "DATABASE": database,
            }
        )
        self.client = self.app.test_client()

    def tearDown(self):
        self.temp_dir.cleanup()

    def csrf_token(self):
        with self.client.session_transaction() as session:
            token = session.get("_csrf_token")
            if token is None:
                token = "test-token"
                session["_csrf_token"] = token
            return token

    def login(self, username="Manaswini", password="employee123"):
        return self.client.post(
            "/login",
            data={
                "username": username,
                "password": password,
                "_csrf_token": self.csrf_token(),
            },
            follow_redirects=True,
        )

    def submit_leave(self, start, end, reason="Personal time"):
        return self.client.post(
            "/leave/apply",
            data={
                "from_date": start.isoformat(),
                "to_date": end.isoformat(),
                "reason": reason,
                "_csrf_token": self.csrf_token(),
            },
            follow_redirects=True,
        )

    def test_employee_login_and_manager_route_protection(self):
        response = self.client.get("/employee")
        self.assertEqual(response.status_code, 302)
        self.login()
        self.assertEqual(self.client.get("/employee").status_code, 200)
        self.assertEqual(self.client.get("/manager").status_code, 403)
        self.assertEqual(self.client.get("/dashboard").status_code, 302)
        self.assertEqual(self.client.get("/presentation").status_code, 404)
        css_response = self.client.get("/static/style.css")
        self.assertEqual(css_response.status_code, 200)
        css_response.close()

    def test_three_bad_password_attempts_lock_the_account(self):
        for _ in range(3):
            response = self.client.post(
                "/login",
                data={
                    "username": "Manaswini",
                    "password": "wrong",
                    "_csrf_token": self.csrf_token(),
                },
                follow_redirects=True,
            )
        self.assertIn(b"now locked", response.data)
        self.assertIn(
            b"locked",
            self.client.post(
                "/login",
                data={
                    "username": "Manaswini",
                    "password": "employee123",
                    "_csrf_token": self.csrf_token(),
                },
                follow_redirects=True,
            ).data,
        )

    def test_dates_are_validated_and_pending_ranges_cannot_overlap(self):
        self.login()
        first_day = date.today() + timedelta(days=14)
        response = self.submit_leave(first_day, first_day + timedelta(days=1))
        self.assertIn(b"submitted for review", response.data)
        response = self.submit_leave(first_day + timedelta(days=1), first_day + timedelta(days=2))
        self.assertIn(b"overlap", response.data)
        response = self.submit_leave(first_day, first_day - timedelta(days=1))
        self.assertIn(b"cannot be before", response.data)

    def test_approval_excludes_sundays_and_deducts_balance(self):
        self.login()
        # Find a Sunday so the requested Monday-to-Sunday span counts as six days.
        sunday = date.today() + timedelta(days=7)
        while sunday.weekday() != 6:
            sunday += timedelta(days=1)
        start = sunday - timedelta(days=6)
        self.submit_leave(start, sunday, "Week away")
        self.client.post("/logout", data={"_csrf_token": self.csrf_token()})
        self.login("manager", "manager123")
        self.client.get("/manager")
        with self.app.app_context():
            from app import get_db

            request_id = get_db().execute(
                "SELECT id FROM leave_requests WHERE status = 'Pending'"
            ).fetchone()["id"]
        response = self.client.post(
            f"/manager/requests/{request_id}/approve",
            data={"_csrf_token": self.csrf_token()},
            follow_redirects=True,
        )
        self.assertIn(b"6 leave day(s) deducted", response.data)
        with self.app.app_context():
            from app import get_db

            balance = get_db().execute(
                "SELECT leave_balance FROM users WHERE username = 'manaswini'"
            ).fetchone()["leave_balance"]
        self.assertEqual(balance, 6)

    def test_leave_day_counter_does_not_count_sundays(self):
        sunday = date(2026, 11, 29)
        self.assertEqual(count_leave_days(sunday, sunday), 0)
        self.assertEqual(count_leave_days(sunday, sunday + timedelta(days=1)), 1)


if __name__ == "__main__":
    unittest.main()
