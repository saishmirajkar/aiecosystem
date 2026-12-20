"""Yantirka job work: DC balance, daily job log, dispatch, permissions, concurrency, and factory-area check-in by emailed code."""
from __future__ import annotations

import threading
import uuid
from datetime import datetime, timedelta

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select

from app.core.database import SessionLocal
from app.core.deps import build_actor
from app.core.errors import AppError
from app.models import AuditLog, Employee, User
from tests.test_workforce import API, TZ, Factory, key, today

FACTORY = (18.520430, 73.856743)  # factory point used in the check-in tests
INSIDE = (18.520900, 73.856743)   # ~52 m north
OUTSIDE = (18.530430, 73.856743)  # ~1.1 km north


@pytest.fixture
def wf(client: TestClient, admin_headers: dict) -> Factory:
    return Factory(client, admin_headers, n_employees=4)


class Shop:
    """Customers, products and helpers on top of the workforce factory (manager = shift manager)."""

    def __init__(self, wf: Factory):
        self.wf = wf
        self.acme = wf.post("/jobwork/customers", {"code": "ACME", "name": "Acme Hydraulics"}, wf.mgr)
        self.bolt = wf.post("/jobwork/customers", {"code": "BOLT", "name": "Bolt Engineering"}, wf.mgr)
        self.rod = wf.post("/jobwork/products", {"code": "ROD40", "name": "Cylinder rod 40 mm", "customer_id": self.acme["id"],
                                                 "raw_material": "EN8 bar 40 mm"}, wf.mgr)
        self.pin = wf.post("/jobwork/products", {"code": "PIN12", "name": "Pivot pin 12 mm", "raw_material": "EN19 bar 12 mm"}, wf.mgr)

    def dc(self, number: str, qty: int | str = 100, customer: dict | None = None, product: dict | None = None, status: int = 201,
           **line) -> dict:
        body = {"customer_id": (customer or self.acme)["id"], "dc_number": number, "dc_date": str(today()),
                "lines": [{"product_id": (product or self.rod)["id"], "qty_received": str(qty), **line}]}
        return self.wf.post("/jobwork/dcs", body, self.wf.mgr, status, extra=key())

    def log(self, who: str | None, line_id: str, done: int, scrap: int = 0, status: int = 201, headers: dict | None = None, **extra):
        body = {"dc_line_id": line_id, "qty_done": done, "qty_scrap": scrap, **extra}
        if scrap:
            body.setdefault("scrap_reason", "Crack found while turning")
        if who and headers is not None:
            body["employee_id"] = self.wf.emps[who]["id"]
        return self.wf.post("/jobwork/logs", body, headers if headers is not None else self.wf.h[who], status, extra=key())

    def dispatch(self, lines: list[tuple[str, int, int]], customer: dict | None = None, status: int = 201) -> dict:
        body = {"customer_id": (customer or self.acme)["id"], "vehicle_no": "MH12 AB 1234",
                "lines": [{"dc_line_id": lid, "qty_ok": ok, "qty_returned": ret, **({"return_reason": "Raw material cracked"} if ret else {})}
                          for lid, ok, ret in lines]}
        return self.wf.post("/jobwork/challans", body, self.wf.mgr, status, extra=key())

    def detail(self, dc: dict) -> dict:
        return self.wf.get(f"/jobwork/dcs/{dc['id']}", self.wf.mgr)


@pytest.fixture
def shop(wf: Factory) -> Shop:
    return Shop(wf)


def test_dc_numbers_are_unique_per_customer(shop: Shop):
    dc = shop.dc("001")
    assert dc["lines"][0]["jobs_expected"] == 100 and dc["status"] == "open"
    dup = shop.dc("001", status=409)
    assert dup["error"]["code"] == "dc_exists"
    shop.dc(" 001 ".strip().lower(), status=409)  # case-insensitive, trimmed
    other = shop.dc("001", customer=shop.bolt, product=shop.pin)
    assert other["customer"]["code"] == "BOLT", "another customer can have their own DC 001"
    # Bar stock: 25 bars at 4 jobs a bar is 100 jobs; the supervisor can also type the job count directly.
    shop.wf.c.patch(f"{API}/jobwork/products/{shop.pin['id']}", headers=shop.wf.mgr, json={"jobs_per_unit": "4", "unit": "BAR"})
    bars = shop.dc("002", qty=25, product=shop.pin)
    assert bars["lines"][0]["jobs_expected"] == 100 and bars["lines"][0]["unit"] == "BAR"
    typed = shop.dc("003", qty="12.5", product=shop.pin, jobs_expected=48)
    assert typed["lines"][0]["jobs_expected"] == 48
    wrong = shop.dc("004", product=shop.rod, customer=shop.bolt, status=422)
    assert "another customer" in wrong["error"]["message"]


def test_dc_001_from_inward_to_closed(shop: Shop):
    """The example from the design page: 100 in, work logged by two workers, three dispatches, scrap, auto-close."""
    wf = shop.wf
    dc = shop.dc("001")
    line = dc["lines"][0]["id"]
    shop.log("A", line, 30)
    shop.log("B", line, 32, headers=wf.mgr)  # supervisor enters for a worker without a phone
    shop.log("A", line, 0, scrap=2)
    d = shop.detail(dc)["lines"][0]
    assert (d["finished"], d["scrapped"], d["to_make"], d["ready"]) == (62, 2, 36, 62)

    too_many = shop.log("A", line, 37, status=409)
    assert too_many["error"]["code"] == "more_than_left" and "Only 36 jobs" in too_many["error"]["message"]

    first = shop.dispatch([(line, 40, 0)])
    assert first["number"] == "YH/OUT-000001" and first["dc_numbers"] == ["001"] and first["total_ok"] == 40
    over = shop.dispatch([(line, 30, 0)], status=409)
    assert over["error"]["code"] == "dispatch_exceeds_balance" and "only 22 finished jobs" in over["error"]["message"]
    d = shop.detail(dc)
    assert (d["totals"]["dispatched"], d["totals"]["ready"], d["totals"]["to_make"]) == (40, 22, 36)
    assert d["challans"][0]["number"] == "YH/OUT-000001"
    assert {w["employee"]["employee_code"]: w["done"] for w in d["workers"]} == {"EMP-A": 30, "EMP-B": 32}

    shop.log("C", line, 35)
    # One piece of raw material arrived cracked: it goes back unworked on the last challan together with the finished jobs.
    last = shop.dispatch([(line, 57, 1)])
    assert last["total_returned"] == 1
    d = shop.detail(dc)
    assert d["status"] == "closed" and d["totals"]["to_make"] == 0 and d["totals"]["ready"] == 0
    assert d["totals"]["dispatched"] + d["totals"]["scrapped"] + d["totals"]["returned"] == 100
    closed_log = shop.log("A", line, 1, status=409)
    assert "closed" in closed_log["error"]["message"]

    # Cancelling a challan puts the jobs back and reopens the DC.
    r = wf.c.post(f"{API}/jobwork/challans/{last['id']}/cancel", headers=wf.mgr, json={"reason": "Vehicle did not leave"})
    assert r.status_code == 200 and r.json()["status"] == "cancelled"
    d = shop.detail(dc)
    assert d["status"] == "open" and d["totals"]["ready"] == 57 and d["totals"]["to_make"] == 1
    again = wf.c.post(f"{API}/jobwork/challans/{last['id']}/cancel", headers=wf.mgr, json={"reason": "twice"})
    assert again.status_code == 409


def test_one_challan_can_carry_several_dcs_of_one_customer(shop: Shop):
    a, b = shop.dc("101", qty=10), shop.dc("102", qty=20)
    c = shop.dc("900", qty=5, customer=shop.bolt, product=shop.pin)
    la, lb, lc = a["lines"][0]["id"], b["lines"][0]["id"], c["lines"][0]["id"]
    for ln, n in ((la, 10), (lb, 8), (lc, 5)):
        shop.log("A", ln, n)
    mixed = shop.dispatch([(la, 10, 0), (lc, 5, 0)], status=409)
    assert "belongs to Bolt Engineering" in mixed["error"]["message"]
    ch = shop.dispatch([(la, 10, 0), (lb, 8, 0)])
    assert ch["dc_numbers"] == ["101", "102"] and ch["total_ok"] == 18
    assert shop.detail(a)["status"] == "closed" and shop.detail(b)["status"] == "open"
    listed = shop.wf.get("/jobwork/challans", shop.wf.mgr, q="102")
    assert [x["number"] for x in listed["items"]] == [ch["number"]]
    open_for_dispatch = shop.wf.get("/jobwork/open-lines", shop.wf.mgr, customer_id=shop.acme["id"], for_dispatch=True)
    assert [x["dc_number"] for x in open_for_dispatch] == ["102"]


def test_log_rules_for_workers_and_supervisors(shop: Shop):
    wf = shop.wf
    line = shop.dc("001", qty=50)["lines"][0]["id"]
    yesterday = shop.log("A", line, 5, status=403, work_date=str(today() - timedelta(days=1)))
    assert yesterday["error"]["code"] == "only_today"
    future = shop.log("A", line, 5, status=422, work_date=str(today() + timedelta(days=1)), headers=wf.mgr)
    assert "future" in future["error"]["message"]
    shop.log("A", line, 5, work_date=str(today() - timedelta(days=1)), headers=wf.mgr)
    other = shop.log("A", line, 5, status=403, employee_id=wf.emps["B"]["id"])
    assert "jobwork.log.manage" in other["error"]["message"], "a worker cannot log for someone else"
    no_reason = wf.post("/jobwork/logs", {"dc_line_id": line, "qty_done": 0, "qty_scrap": 2}, wf.h["A"], 422, extra=key())
    assert "reason" in str(no_reason)

    mine = shop.log("A", line, 10)
    r = wf.c.patch(f"{API}/jobwork/logs/{mine['id']}", headers=wf.h["A"], json={"qty_done": 12, "qty_scrap": 0, "reason": "Miscounted"})
    assert r.status_code == 200 and r.json()["qty_done"] == 12
    r = wf.c.patch(f"{API}/jobwork/logs/{mine['id']}", headers=wf.h["B"], json={"qty_done": 1, "qty_scrap": 0, "reason": "Not mine"})
    assert r.status_code == 404, "workers cannot see or change each other's entries"

    shop.dispatch([(line, 15, 0)])  # 17 finished so far, 15 sent
    r = wf.c.patch(f"{API}/jobwork/logs/{mine['id']}", headers=wf.mgr, json={"qty_done": 1, "qty_scrap": 0, "reason": "Recount"})
    assert r.status_code == 409 and r.json()["error"]["code"] == "already_dispatched"
    r = wf.c.post(f"{API}/jobwork/logs/{mine['id']}/delete", headers=wf.mgr, json={"reason": "Duplicate"})
    assert r.status_code == 409
    small = shop.log("A", line, 2)
    r = wf.c.post(f"{API}/jobwork/logs/{small['id']}/delete", headers=wf.h["A"], json={"reason": "Typed twice"})
    assert r.status_code == 200
    d = wf.get("/jobwork/open-lines", wf.h["A"])[0]
    assert d["finished"] == 17 and d["to_make"] == 33
    with SessionLocal() as db:
        actions = {a for (a,) in db.execute(select(AuditLog.action).where(AuditLog.action.like("jobwork.log.%")))}
    assert actions == {"jobwork.log.create", "jobwork.log.update", "jobwork.log.delete"}


def test_dc_line_correction_and_delete(shop: Shop):
    wf = shop.wf
    dc = shop.dc("001", qty=100)
    line = dc["lines"][0]["id"]
    shop.log("A", line, 60)
    low = wf.c.patch(f"{API}/jobwork/dc-lines/{line}", headers=wf.mgr, json={"qty_received": "50", "reason": "Typo"})
    assert low.status_code == 409 and "60 jobs" in low.json()["error"]["message"]
    ok = wf.c.patch(f"{API}/jobwork/dc-lines/{line}", headers=wf.mgr, json={"qty_received": "60", "reason": "Customer sent 60"})
    assert ok.status_code == 200 and ok.json()["totals"]["to_make"] == 0 and ok.json()["totals"]["ready"] == 60
    assert wf.c.delete(f"{API}/jobwork/dcs/{dc['id']}", headers=wf.mgr).status_code == 409
    empty = shop.dc("002")
    assert wf.c.delete(f"{API}/jobwork/dcs/{empty['id']}", headers=wf.mgr).status_code == 204


def test_permissions(shop: Shop, make_user):
    wf = shop.wf
    line = shop.dc("001")["lines"][0]["id"]
    assert wf.c.get(f"{API}/jobwork/dashboard", headers=wf.h["A"]).status_code == 403
    assert wf.c.get(f"{API}/jobwork/dcs", headers=wf.h["A"]).status_code == 403
    assert wf.c.post(f"{API}/jobwork/challans", headers={**wf.h["A"], **key()},
                     json={"customer_id": shop.acme["id"], "lines": [{"dc_line_id": line, "qty_ok": 1}]}).status_code == 403
    assert wf.c.post(f"{API}/jobwork/customers", headers=wf.h["A"], json={"code": "X", "name": "X"}).status_code == 403
    me = wf.get("/jobwork/me", wf.h["A"])
    assert [x["dc_number"] for x in me["open_lines"]] == ["001"] and me["today_done"] == 0
    viewer = make_user("read_only")
    assert wf.c.get(f"{API}/jobwork/dashboard", headers=viewer).status_code == 200
    assert wf.c.post(f"{API}/jobwork/logs", headers={**viewer, **key()}, json={"dc_line_id": line, "qty_done": 1}).status_code == 403
    stores = make_user("inventory_staff")
    assert wf.c.get(f"{API}/jobwork/dashboard", headers=stores).status_code == 403
    me_out = wf.c.get(f"{API}/auth/me", headers=wf.mgr).json()
    assert me_out["features"] == {"inventory": False, "jobwork": True}


def test_dashboard_and_output_report_flag_work_without_check_in(shop: Shop):
    wf = shop.wf
    line = shop.dc("001")["lines"][0]["id"]
    shop.dc("002", qty=40)
    shop.log("A", line, 30)
    shop.log("B", line, 12)
    shop.dispatch([(line, 20, 0)])
    dash = wf.get("/jobwork/dashboard", wf.mgr)
    assert dash["open_dcs"] == 2 and dash["jobs_to_make"] == 58 + 40 and dash["ready_to_dispatch"] == 22
    assert dash["today"]["done"] == 42 and dash["today"]["logged_without_check_in"] == 2
    assert dash["today"]["by_worker"][0]["employee"]["employee_code"] == "EMP-A"
    assert dash["oldest_open"]["dc_number"] in ("001", "002") and dash["recent_challans"][0]["total_ok"] == 20
    rep = wf.get("/jobwork/reports/output", wf.mgr)
    assert rep["total_done"] == 42 and all(not r["checked_in"] for r in rep["rows"])
    assert rep["by_worker"][0]["unchecked_days"] == [str(today())]
    mine = wf.get("/jobwork/logs", wf.h["B"])
    assert [x["qty_done"] for x in mine] == [12], "a worker's log list only shows their own entries"


def test_parallel_logging_never_exceeds_the_dc(shop: Shop):
    """Two supervisors type the last jobs of a DC at the same moment: only one entry can win."""
    from app.modules.jobwork import schemas as s
    from app.modules.jobwork import service as svc
    line = shop.dc("001", qty=10)["lines"][0]["id"]
    with SessionLocal() as db:
        mgr_user = db.execute(select(User).where(User.email == shop.wf.mgr_email)).scalar_one()
        emp_ids = [db.execute(select(Employee.id).where(Employee.employee_code == f"EMP-{n}")).scalar_one() for n in "AB"]
        mgr_id = mgr_user.id
    results: list[str] = []
    barrier = threading.Barrier(2)

    def worker(emp_id):
        with SessionLocal() as db:
            actor = build_actor(db, db.get(User, mgr_id))
            barrier.wait()
            try:
                svc.create_log(db, actor, s.LogIn(dc_line_id=uuid.UUID(line), qty_done=7, employee_id=emp_id))
                db.commit()
                results.append("ok")
            except AppError as exc:
                db.rollback()
                results.append(exc.code)

    threads = [threading.Thread(target=worker, args=(e,)) for e in emp_ids]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert sorted(results) == ["more_than_left", "ok"]
    assert shop.detail({"id": shop.wf.get("/jobwork/dcs", shop.wf.mgr)["items"][0]["id"]})["totals"]["finished"] == 7


# ------------------------------------------------------------------ factory-area check-in with an emailed code
class Gate:
    def __init__(self, wf: Factory, monkeypatch):
        self.wf = wf
        self.sent: list[tuple[str, str]] = []
        from app.modules.workforce import gate
        monkeypatch.setattr(gate, "send_code", lambda channel, to, subject, body: self.sent.append((to, body)))
        pol = wf.get("/workforce/policies", wf.hr)[0]
        wf.c.put(f"{API}/workforce/policies", headers=wf.hr,
                 json={**{k: v for k, v in pol.items() if k not in ("id", "department_name")}, "allow_self_check_in": True})
        self.loc = wf.post("/workforce/locations", {"code": "PUNE", "name": "Yantirka factory"}, wf.hr)
        soon = datetime.now(TZ) + timedelta(minutes=20)
        self.shift = wf.post("/shifts", {"shift_date": str(soon.date()), "name": "Now", "start_time": soon.strftime("%H:%M"),
                                         "end_time": (soon + timedelta(hours=8)).strftime("%H:%M"), "department_id": wf.prod,
                                         "required_count": 3}, wf.mgr)
        for n in "ABC":
            wf.assign(self.shift, n)
            wf.c.patch(f"{API}/employees/{wf.emps[n]['id']}", headers=wf.hr, json={"email": f"worker.{n.lower()}@yantirka.example.com"})

    def area(self, on: bool = True, radius: int = 150):
        r = self.wf.c.put(f"{API}/workforce/locations/{self.loc['id']}/factory-area", headers=self.wf.hr,
                          json={"latitude": str(FACTORY[0]), "longitude": str(FACTORY[1]), "radius_m": radius, "location_check": on})
        assert r.status_code == 200, r.text
        return r.json()

    def start(self, who: str, where=INSIDE, accuracy=15, device="phone-of-" + "x" * 4, status=201):
        body = {"device_id": device + who, "accuracy_m": accuracy}
        if where:
            body |= {"latitude": where[0], "longitude": where[1]}
        return self.wf.post("/attendance/check-in/start", body, self.wf.h[who], status)

    def code(self) -> str:
        return self.sent[-1][1].split("Your check-in code is ")[1][:6]

    def verify(self, who: str, challenge: dict, code: str, device="phone-of-" + "x" * 4, status=201):
        return self.wf.post("/attendance/check-in/verify", {"challenge_id": challenge["challenge_id"], "code": code,
                                                            "device_id": device + who}, self.wf.h[who], status)


def test_check_in_needs_the_factory_area_and_the_emailed_code(wf: Factory, monkeypatch):
    g = Gate(wf, monkeypatch)
    st = wf.get("/attendance/check-in/status", wf.h["A"])
    assert st["location_check"] is False
    loc = g.area()
    assert loc["radius_m"] == 150 and loc["location_check"] is True
    st = wf.get("/attendance/check-in/status", wf.h["A"])
    assert st["location_check"] and st["email"] == "wo••••••@yantirka.example.com" and st["email_channel"] == "console"

    plain = wf.c.post(f"{API}/attendance/check-in", headers={**wf.h["A"], **key()}, json={})
    assert plain.status_code == 403 and plain.json()["error"]["code"] == "location_check_required"
    no_loc = g.start("A", where=None, status=422)
    assert no_loc["error"]["code"] == "location_required"
    far = g.start("A", where=OUTSIDE, status=403)
    assert far["error"]["code"] == "outside_factory_area" and far["error"]["details"]["distance_m"] > 1000
    assert g.sent == [], "no code is emailed from outside the area"

    ch = g.start("A")
    assert 40 <= ch["distance_m"] <= 60 and ch["sent_to"].endswith("@yantirka.example.com") and ch["flags"] == []
    assert g.sent[-1][0] == "worker.a@yantirka.example.com"
    assert ch["dev_code"] == g.code(), "a test system without email shows the code on screen"
    soon = g.start("A", status=429)
    assert "Wait" in soon["error"]["message"]

    wrong_code = "000000" if g.code() != "000000" else "111111"
    bad = g.verify("A", ch, wrong_code, status=422)
    assert bad["error"]["code"] == "wrong_code" and "4 tries left" in bad["error"]["message"]
    other_phone = g.verify("A", ch, g.code(), device="someone-elses-", status=403)
    assert other_phone["error"]["code"] == "other_device"
    rec = g.verify("A", ch, g.code())
    assert rec["code_verified"] is True and rec["check_in"] != "—" and 40 <= rec["check_in_distance_m"] <= 60
    assert rec["flags"] == [] and rec["source"] == "self"
    used = g.verify("A", ch, g.code(), status=409)
    assert used["error"]["code"] == "code_used"

    with SessionLocal() as db:
        from app.models import AttendanceCheckCode, AttendanceRecord
        stored = db.execute(select(AttendanceCheckCode)).scalars().all()
        assert all(len(c.code_hash) == 64 and g.code() not in c.code_hash for c in stored), "only a hash of the code is kept"
        r = db.execute(select(AttendanceRecord)).unique().scalar_one()
        assert r.device_hash and "phone" not in r.device_hash

    out_far = wf.post("/attendance/check-out", {"latitude": OUTSIDE[0], "longitude": OUTSIDE[1], "accuracy_m": 10,
                                                "device_id": "phone-of-xxxxA", "assignment_id": rec["assignment_id"]}, {**wf.h["A"], **key()}, 403)
    assert out_far["error"]["code"] == "outside_factory_area"
    out = wf.post("/attendance/check-out", {"latitude": INSIDE[0], "longitude": INSIDE[1], "accuracy_m": 400,
                                            "device_id": "phone-of-xxxxA", "assignment_id": rec["assignment_id"]}, {**wf.h["A"], **key()})
    assert out["check_out_distance_m"] is not None and out["flags"] == ["weak_location_out"]


def test_check_in_flags_and_limits(wf: Factory, monkeypatch):
    g = Gate(wf, monkeypatch)
    g.area()
    # A weak location reading is accepted but flagged for the supervisor.
    ch = g.start("B", accuracy=350)
    assert ch["flags"] == ["weak_location"]
    assert g.verify("B", ch, g.code())["flags"] == ["weak_location"]
    # Two employees checking in from one phone on the same day: both get in, the second is flagged.
    ch = g.start("C", device="phone-of-xxxx")
    rec = wf.post("/attendance/check-in/verify", {"challenge_id": ch["challenge_id"], "code": g.code(), "device_id": "phone-of-xxxxC"},
                  wf.h["C"], 201)
    assert rec["flags"] == []
    sheet = {row["employee"]["employee_code"]: row for row in wf.get("/attendance/day-sheet", wf.mgr, day=g.shift["shift_date"])}
    assert sheet["EMP-B"]["record"]["flags"] == ["weak_location"]

    # Five wrong codes lock the code.
    wf.c.patch(f"{API}/employees/{wf.emps['A']['id']}", headers=wf.hr, json={"email": None})
    assert g.start("A", status=409)["error"]["code"] == "no_email"
    wf.c.patch(f"{API}/employees/{wf.emps['A']['id']}", headers=wf.hr, json={"email": "worker.a@yantirka.example.com"})
    ch = g.start("A")
    wrong = "000000" if g.code() != "000000" else "111111"
    for _ in range(5):
        g.verify("A", ch, wrong, status=422)
    locked = g.verify("A", ch, g.code(), status=409)
    assert locked["error"]["code"] == "code_locked"

    # Email switched off: the employee is told to ask the supervisor, and no code is created.
    from app.modules.workforce import gate
    monkeypatch.setattr(gate, "email_channel", lambda: "none")
    from app.core.rate_limit import limiter
    limiter.reset()
    with SessionLocal() as db:
        from app.models import AttendanceCheckCode
        db.query(AttendanceCheckCode).delete()
        db.commit()
    assert g.start("A", status=409)["error"]["code"] == "email_not_configured"

    # The check can be switched off again; then the normal check-in works.
    g.area(on=False)
    plain = wf.c.post(f"{API}/attendance/check-in", headers={**wf.h["A"], **key()}, json={})
    assert plain.status_code == 201, plain.text


def test_shared_phone_is_flagged(wf: Factory, monkeypatch):
    g = Gate(wf, monkeypatch)
    g.area()
    one_phone = "shared-phone-"
    a = g.start("A", device=one_phone)
    g.verify("A", a, g.code(), device=one_phone)
    # B uses the same physical phone (same device id).
    b = wf.post("/attendance/check-in/start", {"device_id": one_phone + "A", "latitude": INSIDE[0], "longitude": INSIDE[1],
                                               "accuracy_m": 10}, wf.h["B"], 201)
    rec = wf.post("/attendance/check-in/verify", {"challenge_id": b["challenge_id"], "code": g.code(), "device_id": one_phone + "A"},
                  wf.h["B"], 201)
    assert rec["flags"] == ["shared_device"]


# ------------------------------------------------------------------ the same check-in through a real SMTP conversation
class MailSink:
    """A tiny SMTP server on 127.0.0.1 that accepts one login and keeps every message it receives."""

    def __init__(self, password: str = "app-password"):
        import socketserver
        import threading
        sink = self
        self.messages: list[str] = []
        self.password = password

        class Handler(socketserver.StreamRequestHandler):
            def handle(self):
                import base64
                say = lambda line: self.wfile.write((line + "\r\n").encode())  # noqa: E731
                say("220 sink ready")
                while line := self.rfile.readline().decode().rstrip("\r\n"):
                    cmd = line.split(" ", 1)[0].upper()
                    if cmd in ("EHLO", "HELO"):
                        say("250-sink"), say("250 AUTH PLAIN")
                    elif cmd == "AUTH":
                        _, user, pw = base64.b64decode(line.split()[2]).decode().split("\0")
                        say("235 ok" if pw == sink.password else "535 5.7.8 bad credentials")
                    elif cmd in ("MAIL", "RCPT", "RSET", "NOOP"):
                        say("250 ok")
                    elif cmd == "DATA":
                        say("354 go")
                        data = []
                        while (row := self.rfile.readline().decode()) not in (".\r\n", ""):
                            data.append(row)
                        sink.messages.append("".join(data))
                        say("250 queued")
                    elif cmd == "QUIT":
                        say("221 bye")
                        return

        self.server = socketserver.ThreadingTCPServer(("127.0.0.1", 0), Handler)
        self.server.daemon_threads = True
        self.port = self.server.server_address[1]
        threading.Thread(target=self.server.serve_forever, daemon=True).start()

    def close(self):
        self.server.shutdown()
        self.server.server_close()


def test_check_in_code_goes_out_by_real_email(wf: Factory, monkeypatch):
    from app.core.config import get_settings
    from app.modules.workforce import gate
    real_send_code = gate.send_code
    g = Gate(wf, monkeypatch)
    monkeypatch.setattr(gate, "send_code", real_send_code)  # this test uses the real mail path
    g.area()

    # not connected yet: the test button says what to set
    r = wf.c.post(f"{API}/workforce/notification-channels/test-email", headers=wf.hr, json={})
    assert r.status_code == 409 and r.json()["error"]["code"] == "email_not_configured"

    sink = MailSink()
    try:
        cfg = get_settings()
        for k, v in {"mail_backend": "smtp", "smtp_host": "127.0.0.1", "smtp_port": sink.port, "smtp_username": "factory@yantirka.example.com",
                     "smtp_password": "app-password", "smtp_starttls": False, "smtp_ssl": False,
                     "mail_from": "Yantirka <factory@yantirka.example.com>"}.items():
            monkeypatch.setattr(cfg, k, v)
        chans = {c["channel"]: c for c in wf.get("/workforce/notification-channels", wf.hr)}
        assert chans["email"]["connected"] is True

        t = wf.post("/workforce/notification-channels/test-email", {"to": "owner@yantirka.example.com"}, wf.hr, 200)
        assert t["sent_to"] == "owner@yantirka.example.com"
        assert "To: owner@yantirka.example.com" in sink.messages[-1] and "Subject: Above: test email" in sink.messages[-1]

        st = wf.get("/attendance/check-in/status", wf.h["A"])
        assert st["email_channel"] == "smtp"
        ch = g.start("A")
        assert "dev_code" not in ch, "with real email the code is never shown on screen"
        mail = sink.messages[-1]
        assert "To: worker.a@yantirka.example.com" in mail and "From: Yantirka <factory@yantirka.example.com>" in mail
        code = mail.split("Your check-in code is ")[1][:6]
        assert code.isdigit()
        rec = g.verify("A", ch, code)
        assert rec["code_verified"] is True and rec["source"] == "self"

        # a wrong password gives the admin a plain reason, and the worker a clear message with nothing saved
        monkeypatch.setattr(cfg, "smtp_password", "normal-password")
        bad = wf.c.post(f"{API}/workforce/notification-channels/test-email", headers=wf.hr, json={})
        assert bad.status_code == 409 and "App Password" in bad.json()["error"]["message"]
        assert "normal-password" not in bad.text
        fail = g.start("B", status=409)
        assert fail["error"]["code"] == "email_failed"
        # only managers who configure Workforce may send test emails
        assert wf.c.post(f"{API}/workforce/notification-channels/test-email", headers=wf.h["A"], json={}).status_code == 403
    finally:
        sink.close()
