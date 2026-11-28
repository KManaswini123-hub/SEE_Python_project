# Daymark Leave Manager

A small Flask and SQLite leave-management application for an MCA project. Employees can view their balance, submit leave requests, and follow request statuses. A manager can approve or reject pending requests.

## Requirements

- Python 3.10 or later
- Flask (install from `requirements.txt`)

## Run on Windows

Open PowerShell in this project folder:

```powershell
python -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install -r requirements.txt
python app.py
```

Open `http://127.0.0.1:5000` in your browser.

## Demo accounts

| Role | Username | Password |
| --- | --- | --- |
| Employee | `Manaswini` | `employee123` |
| Employee | `sam` | `employee123` |
| Manager | `manager` | `manager123` |

Each employee starts with 12 leave days. The SQLite database is created automatically in the `instance` folder. Three failed login attempts lock that username. To unlock an account while running the project, open a second PowerShell window in the project folder and run `flask --app app reset-lockout`; provide the username when prompted.

## Leave rules

- Employees cannot request a start date in the past or an end date earlier than the start date.
- A new request cannot overlap a pending or approved request for the same employee. Rejected requests do not block dates.
- Sundays are excluded when counting leave days. A request consisting only of a Sunday is not accepted.
- A manager cannot approve a request that exceeds the employee's remaining balance. Approved leave is deducted immediately.
- Managers can review requests but cannot use the employee leave-request route.

## Project structure

```text
app.py
requirements.txt
instance/                 # Created automatically; SQLite database lives here
static/style.css
templates/
  base.html
  employee_dashboard.html
  login.html
  manager_dashboard.html
tests/test_app.py
```

## Run tests

```powershell
python -m unittest discover -s tests -v
```

## Before a real deployment

Set a long, random `SECRET_KEY` environment variable and run with debug mode disabled. The included demo credentials and development secret are for local coursework demonstrations only.
