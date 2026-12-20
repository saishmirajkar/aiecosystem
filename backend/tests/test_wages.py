"""New users become Workforce employees with a daily wage; wages and efficiency from attendance and the job log."""
from __future__ import annotations

import uuid
from datetime import datetime, time, timedelta
from decimal import Decimal

import pytest
from fastapi.testclient import TestClient

from app.core.database import SessionLocal
from app.models import AttendanceRecord, AttendanceSource, AttendanceStatus
from tests.conftest import PASSWORD, login
from tests.test_workforce import API, TZ, Factory, key, today


@pytest.fixture
def wf(client: TestClient, admin_headers: dict) -> Factory:
    return Factory(client, admin_headers, n_employees=3)


def last_wednesday():
    t = today()
    return t - timedelta(days=((t.weekday() - 2) % 7) or 7)


def new_user(wf: Factory, status: int = 201, **extra) -> dict:
    body = {"email": f"w-{uuid.uuid4().hex[:6]}@demo.example.com", "full_name": "Kiran Jadhav", "password": PASSWORD,
            "role_ids": [], "department_ids": [wf.prod], "primary_department_id": wf.prod, **extra}
    return wf.post("/users", body, wf.admin, status)


def test_a_new_user_is_a_workforce_employee_straight_away(wf: Factory):
    u = new_user(wf, workforce={"daily_wage": "800"})
    emp = u["employee"]
    assert emp["employee_code"].startswith("EMP-") and Decimal(emp["daily_wage"]) == Decimal("800")
    assert "employee" in {r["code"] for r in u["roles"]}, "they can see their own shifts and log jobs"
    detail = wf.get(f"/employees/{emp['id']}", wf.hr)
    assert detail["full_name"] == "Kiran Jadhav" and detail["department_id"] == wf.prod and detail["has_login"]
    assert Decimal(detail["base_hourly_rate"]) == Decimal("100"), "hourly rate = daily wage ÷ 8"
    me = wf.get("/workforce/me", login(wf.c, u["email"]))
    assert me["employee"]["id"] == emp["id"]

    # Without the tick box nothing is created; ticking it later on the edit form adds them, and the wage can change.
    office = new_user(wf)
    assert office["employee"] is None
    r = wf.c.patch(f"{API}/users/{office['id']}", headers=wf.admin, json={"workforce": {"daily_wage": "650"}})
    assert r.status_code == 200 and r.json()["employee"]["employee_code"] != emp["employee_code"]
    r = wf.c.patch(f"{API}/users/{office['id']}", headers=wf.admin, json={"workforce": {"daily_wage": "700"}})
    assert Decimal(r.json()["employee"]["daily_wage"]) == Decimal("700")
    assert Decimal(wf.get(f"/employees/{r.json()['employee']['id']}", wf.hr)["base_hourly_rate"]) == Decimal("87.5")

    # A department is needed, and the code must be free.
    no_dept = wf.post("/users", {"email": f"n-{uuid.uuid4().hex[:6]}@demo.example.com", "full_name": "No Dept",
                                 "password": PASSWORD, "workforce": {"daily_wage": "500"}}, wf.admin, 422)
    assert no_dept["error"]["details"]["field"] == "department_id"
    new_user(wf, 409, workforce={"daily_wage": "500", "employee_code": emp["employee_code"]})
    # Someone who manages users but not employees or pay cannot slip a wage in this way, and no user is left behind.
    code = f"ua_{uuid.uuid4().hex[:6]}"
    wf.post("/roles", {"code": code, "name": "User admin only", "permissions": ["users.view", "users.manage"]}, wf.admin)
    ua = wf.user(code, [])
    email = f"x-{uuid.uuid4().hex[:6]}@demo.example.com"
    r = wf.c.post(f"{API}/users", headers=ua, json={"email": email, "full_name": "X Y", "password": PASSWORD,
                                                    "department_ids": [wf.prod], "workforce": {"daily_wage": "500"}})
    assert r.status_code == 403
    assert not wf.get("/users", wf.admin, q=email)["items"]

def test_wages_and_efficiency_from_attendance_and_jobs(wf: Factory):
    d = last_wednesday()
    acme = wf.post("/jobwork/customers", {"code": "ACME", "name": "Acme Hydraulics"}, wf.mgr)
    rod = wf.post("/jobwork/products", {"code": "ROD40", "name": "Cylinder rod 40 mm"}, wf.mgr)
    body = {"customer_id": acme["id"], "dc_number": "W-1", "received_on": str(d - timedelta(days=1)),
            "lines": [{"product_id": rod["id"], "qty_received": "500", "target_jobs_per_hour": "10"}]}
    denied = wf.c.post(f"{API}/jobwork/dcs", headers={**wf.mgr, **key()}, json=body)
    assert denied.status_code == 403, "only the super admin sets targets"
    body["lines"][0].pop("target_jobs_per_hour")
    dc = wf.post("/jobwork/dcs", body, wf.mgr, extra=key())
    line = dc["lines"][0]["id"]
    assert wf.c.put(f"{API}/jobwork/dc-lines/{line}/target", headers=wf.mgr, json={"target_jobs_per_hour": "10"}).status_code == 403
    dc = wf.c.put(f"{API}/jobwork/dc-lines/{line}/target", headers=wf.admin, json={"target_jobs_per_hour": "10"}).json()
    assert Decimal(dc["lines"][0]["target_jobs_per_hour"]) == Decimal("10")
    other = wf.post("/jobwork/dcs", {**body, "dc_number": "W-2"}, wf.mgr, extra=key())["lines"][0]["id"]  # no target

    wf.c.patch(f"{API}/employees/{wf.emps['A']['id']}", headers=wf.hr, json={"daily_wage": "800"}).raise_for_status()
    for who, ln, done, day in (("A", line, 80, d), ("A", other, 20, d - timedelta(days=1))):
        wf.post("/jobwork/logs", {"dc_line_id": ln, "qty_done": done, "employee_id": wf.emps[who]["id"], "work_date": str(day)},
                wf.mgr, extra=key())
    with SessionLocal() as db:
        for day in (d, d - timedelta(days=1)):
            cin = datetime.combine(day, time(8), TZ)
            db.add(AttendanceRecord(employee_id=wf.emps["A"]["id"], work_date=day, check_in_at=cin, check_out_at=cin + timedelta(hours=10, minutes=30),
                                    break_minutes=30, worked_minutes=600, status=AttendanceStatus.PRESENT, source=AttendanceSource.SUPERVISOR))
        db.commit()

    assert wf.c.get(f"{API}/workforce/wages", headers=wf.mgr).status_code == 403, "pay needs workforce.payroll"
    rep = wf.get("/workforce/wages", wf.hr, date_from=str(d - timedelta(days=1)), date_to=str(d), department_id=wf.prod)
    a = next(r for r in rep["rows"] if r["employee"]["id"] == wf.emps["A"]["id"])
    # 10 h a day: 9 h regular at ₹100, 1 h overtime at 2× (₹200); two days.
    assert (a["worked_minutes"], a["regular_minutes"], a["overtime_minutes"]) == (1200, 1080, 120)
    assert (Decimal(a["regular_pay"]), Decimal(a["overtime_pay"]), Decimal(a["total_pay"])) == (Decimal("1800"), Decimal("400"), Decimal("2200"))
    # Efficiency counts only the day where every job had a target: 80 jobs at 10/h = 8 h earned in 10 h worked.
    assert (a["efficiency_pct"], a["measured_days"], a["unmeasured_job_days"], a["jobs_done"]) == (80, 1, 1, 100)
    b = next(r for r in rep["rows"] if r["employee"]["id"] == wf.emps["B"]["id"])
    # No daily wage: the hourly rate set on the employee is used; nothing logged, so no efficiency.
    assert b["daily_wage"] is None and Decimal(b["hourly_rate"]) == Decimal("200") and b["efficiency_pct"] is None

    det = wf.get(f"/workforce/wages/{wf.emps['A']['id']}", wf.hr, date_from=str(d - timedelta(days=1)), date_to=str(d))
    day = next(x for x in det["days"] if x["date"] == str(d))
    assert day["efficiency_pct"] == 80 and day["check_in"] == "08:00" and day["jobs"][0]["dc_number"] == "W-1"
    assert next(x for x in det["days"] if x["date"] != str(d))["not_measured_reason"] == "Some jobs have no target"


def test_product_default_target_goes_onto_new_dcs(wf: Factory):
    acme = wf.post("/jobwork/customers", {"code": "ACME2", "name": "Acme Two"}, wf.mgr)
    # only the super admin may set a product's jobs per hour
    r = wf.c.post(f"{API}/jobwork/products", headers=wf.mgr, json={"code": "PIN25", "name": "Pivot pin", "target_jobs_per_hour": "12"})
    assert r.status_code == 403
    pin = wf.post("/jobwork/products", {"code": "PIN25", "name": "Pivot pin"}, wf.mgr)
    assert pin["target_jobs_per_hour"] is None
    body = {"customer_id": acme["id"], "dc_number": "P-1", "lines": [{"product_id": pin["id"], "qty_received": "100"}]}
    old = wf.post("/jobwork/dcs", body, wf.mgr, extra=key())  # open DC from before the default
    assert old["lines"][0]["target_jobs_per_hour"] is None
    assert wf.c.patch(f"{API}/jobwork/products/{pin['id']}", headers=wf.mgr, json={"target_jobs_per_hour": "12"}).status_code == 403
    # a manager can still edit other fields; sending the unchanged target is fine
    assert wf.c.patch(f"{API}/jobwork/products/{pin['id']}", headers=wf.mgr, json={"drawing_no": "D-7"}).status_code == 200

    p = wf.c.patch(f"{API}/jobwork/products/{pin['id']}", headers=wf.admin,
                   json={"target_jobs_per_hour": "12", "apply_target_to_open_dcs": True}).json()
    assert Decimal(p["target_jobs_per_hour"]) == 12 and p["target_applied_to_open_dc_lines"] == 1
    assert Decimal(wf.get(f"/jobwork/dcs/{old['id']}", wf.admin)["lines"][0]["target_jobs_per_hour"]) == 12

    # a new DC takes the default, even when entered by a manager
    new = wf.post("/jobwork/dcs", {**body, "dc_number": "P-2"}, wf.mgr, extra=key())
    assert Decimal(new["lines"][0]["target_jobs_per_hour"]) == 12
    same = wf.post("/jobwork/dcs", {**body, "dc_number": "P-3", "lines": [{**body["lines"][0], "target_jobs_per_hour": "12"}]}, wf.mgr, extra=key())
    assert Decimal(same["lines"][0]["target_jobs_per_hour"]) == 12
    # a different number on one DC still needs the super admin
    other = {**body, "dc_number": "P-4", "lines": [{**body["lines"][0], "target_jobs_per_hour": "15"}]}
    assert wf.c.post(f"{API}/jobwork/dcs", headers={**wf.mgr, "Idempotency-Key": key()["Idempotency-Key"]}, json=other).status_code == 403
    assert Decimal(wf.post("/jobwork/dcs", other, wf.admin, extra=key())["lines"][0]["target_jobs_per_hour"]) == 15
    # lines that already had a target are not overwritten when the default changes
    p = wf.c.patch(f"{API}/jobwork/products/{pin['id']}", headers=wf.admin,
                   json={"target_jobs_per_hour": "20", "apply_target_to_open_dcs": True}).json()
    assert p["target_applied_to_open_dc_lines"] == 0
    assert Decimal(wf.get(f"/jobwork/dcs/{new['id']}", wf.admin)["lines"][0]["target_jobs_per_hour"]) == 12
