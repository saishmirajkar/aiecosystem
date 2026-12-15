"""Synthetic job-work demo: customers, products, a week of inward DCs, daily job entries that follow the recorded attendance,
dispatches against the DCs, and the factory area for phone check-in. Everything goes through the services, so every
quantity obeys the same balance rules as real use."""
from __future__ import annotations

import random
from datetime import date, timedelta
from decimal import Decimal

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.database import utcnow
from app.core.deps import build_actor
from app.models import (
    AssignmentStatus, AttendanceRecord, DcStatus, Employee, InwardDCLine, InwardDC, Shift, ShiftAssignment, User, WorkLocation,
)
from app.modules.jobwork import schemas as s
from app.modules.jobwork import service as svc
from app.modules.workforce.core import company_tz, workforce_policy

CUSTOMERS = [
    ("HTC", "Hydrotech Cylinders Pvt Ltd", "27AABCH1234F1Z5", "Plot 14, Bhosari MIDC, Pune 411026", "Prakash Mane"),
    ("DPV", "Deccan Pumps & Valves", "27AADFD5678K1Z2", "Gat 221, Chakan Industrial Area, Pune 410501", "Meera Iyer"),
    ("SEW", "Sahyadri Engineering Works", "27AAKFS9012L1Z9", "Sector 7, PCNTDA, Pimpri 411018", "Vikas Patil"),
]

# code, name, customer, raw material, unit, jobs per unit, drawing
PRODUCTS = [
    ("ROD40", "Cylinder rod 40 mm, ground and chromed", "HTC", "EN8 bar 40 mm, cut to 620 mm", "PCS", "1", "HTC-R-40-620"),
    ("PST63", "Piston 63 mm bore", "HTC", "CI casting, piston 63", "PCS", "1", "HTC-P-63"),
    ("GLB50", "Gland bush 50 mm", "DPV", "Bronze casting, gland 50", "PCS", "1", "DPV-G-50"),
    ("ECP80", "End cap 80 mm", "DPV", "MS forging, end cap 80", "PCS", "1", "DPV-E-80"),
    ("PIN25", "Pivot pin 25 mm", "SEW", "EN19 bar 25 mm x 3 m", "BAR", "12", "SEW-PP-25"),
]

# customer DC no., customer, received (days ago), [(product, qty)]
DCS = [
    ("1041", "HTC", 8, [("ROD40", 100)]),
    ("1042", "HTC", 8, [("PST63", 150)]),
    ("DPV/2627/311", "DPV", 7, [("GLB50", 300), ("ECP80", 200)]),
    ("077", "SEW", 6, [("PIN25", 40)]),
    ("1047", "HTC", 4, [("ROD40", 400)]),
    ("DPV/2627/318", "DPV", 3, [("ECP80", 250)]),
    ("081", "SEW", 2, [("PIN25", 30)]),
    ("1052", "HTC", 1, [("PST63", 220)]),
    ("DPV/2627/322", "DPV", 0, [("GLB50", 150)]),
]

FACTORY = (Decimal("18.760412"), Decimal("73.835291"))  # synthetic point in an industrial area; change in setup


def load_jobwork_demo(db: Session) -> None:
    rnd = random.Random(11)
    tz = company_tz(db)
    today = utcnow().astimezone(tz).date()
    mgr_user = db.execute(select(User).where(User.email == "shift.manager@demo.example.com")).scalar_one()
    mgr = build_actor(db, mgr_user)

    customers = {code: svc.create_customer(db, mgr, s.CustomerIn(code=code, name=name, gstin=gst, address=addr, contact_name=contact))
                 for code, name, gst, addr, contact in CUSTOMERS}
    products = {code: svc.create_product(db, mgr, s.JobProductIn(code=code, name=name, customer_id=customers[c].id, raw_material=raw, unit=unit,
                                                              jobs_per_unit=Decimal(jpu), drawing_no=drg))
                for code, name, c, raw, unit, jpu, drg in PRODUCTS}

    # Phone check-in: factory area on the plant location, self check-in on, an email on every shop-floor employee.
    loc = db.execute(select(WorkLocation).order_by(WorkLocation.code)).scalars().first()
    if loc is not None:
        loc.latitude, loc.longitude, loc.radius_m, loc.location_check = FACTORY[0], FACTORY[1], 250, True
    workforce_policy(db, None).allow_self_check_in = True
    for e in db.execute(select(Employee)).unique().scalars():
        if not e.email:
            e.email = f"{e.first_name}.{e.last_name or 'x'}@demo.example.com".lower()

    dcs: list[InwardDC] = []
    for number, cust, ago, lines in DCS:
        received = today - timedelta(days=ago)
        dcs.append(svc.create_dc(db, mgr, s.DcIn(customer_id=customers[cust].id, dc_number=number, dc_date=received - timedelta(days=1),
                                                 received_on=received, vehicle_no=f"MH14 {rnd.choice('ABCDEFGH')}{rnd.choice('JKLMNP')} {rnd.randint(1000, 9999)}",
                                                 lines=[s.DcLineIn(product_id=products[p].id, qty_received=Decimal(q)) for p, q in lines])))
    db.flush()

    shop = ("ASM", "MCH")
    workers = [e for e in db.execute(select(Employee).where(Employee.employee_code.like("EMP-1%"))).unique().scalars()
               if any(t.code in shop for t in e.teams)]
    worker_ids = {e.id for e in workers}
    start = min(dc.received_on for dc in dcs)
    for day in (start + timedelta(days=i) for i in range((today - start).days + 1)):
        if day == today:
            _today_attendance(db, mgr, today, worker_ids, rnd)
        present = sorted({r.employee_id for r in db.execute(select(AttendanceRecord).where(
            AttendanceRecord.work_date == day, AttendanceRecord.check_in_at.is_not(None),
            AttendanceRecord.employee_id.in_(worker_ids))).scalars()}, key=str)
        if day < today and rnd.random() < 0.6 and workers:
            # Someone who forgot to check in still did a few jobs: the owner's report flags it.
            present.append(rnd.choice(workers).id)
        for emp_id in present:
            _work_one_day(db, mgr, emp_id, day, today, rnd)
        _dispatch_ready(db, mgr, day, customers.values(), rnd, today)
    db.flush()


def _open_lines(db: Session, day: date) -> list[InwardDCLine]:
    rows = db.execute(select(InwardDCLine).join(InwardDC).where(InwardDC.status == DcStatus.OPEN, InwardDC.received_on <= day)
                      .order_by(InwardDC.received_on, InwardDC.dc_number, InwardDCLine.line_no)).unique().scalars().all()
    return [ln for ln in rows if ln.to_make > 0]


def _work_one_day(db: Session, mgr, emp_id, day: date, today: date, rnd: random.Random) -> None:
    lines = _open_lines(db, day)
    if not lines:
        return
    for ln in rnd.sample(lines[:3], k=min(len(lines[:3]), rnd.choice([1, 1, 2]))):
        done = min(ln.to_make, rnd.randint(9, 24))
        scrap = 1 if rnd.random() < 0.08 and ln.to_make > done else 0
        if done + scrap <= 0:
            continue
        data = s.LogIn(dc_line_id=ln.id, qty_done=done, qty_scrap=scrap, scrap_reason="Undersize after grinding" if scrap else None,
                       employee_id=emp_id, work_date=day)
        if day == today:  # today's entries are the workers' own, from their phones
            emp = db.get(Employee, emp_id)
            if emp is not None and emp.user_id:
                svc.create_log(db, build_actor(db, db.get(User, emp.user_id)), data.model_copy(update={"employee_id": None, "work_date": None}))
                continue
        svc.create_log(db, mgr, data)


def _dispatch_ready(db: Session, mgr, day: date, customers, rnd: random.Random, today: date) -> None:
    for c in customers:
        ready = [ln for ln in db.execute(select(InwardDCLine).join(InwardDC).where(InwardDC.customer_id == c.id, InwardDC.status == DcStatus.OPEN))
                 .unique().scalars() if ln.ready > 0]
        if sum(ln.ready for ln in ready) < 40 or rnd.random() < 0.35 or (day == today and rnd.random() < 0.7):
            continue
        svc.create_challan(db, mgr, s.ChallanIn(customer_id=c.id, challan_date=day, vehicle_no=f"MH12 {rnd.choice('QRSTUV')}{rnd.choice('WXYZ')} {rnd.randint(1000, 9999)}",
                                                lines=[s.ChallanLineIn(dc_line_id=ln.id, qty_ok=ln.ready) for ln in ready]))


def _today_attendance(db: Session, mgr, today: date, worker_ids, rnd: random.Random) -> None:
    """Morning-shift workers who have checked in on their phones today (if the shift has started)."""
    from app.modules.workforce import attendance as att
    from app.modules.workforce import schemas as ws
    from app.modules.workforce.core import get_scope
    now = utcnow()
    rows = db.execute(select(ShiftAssignment).join(Shift, Shift.id == ShiftAssignment.shift_id).where(
        Shift.shift_date == today, ShiftAssignment.status == AssignmentStatus.ASSIGNED, ShiftAssignment.start_at <= now,
        ShiftAssignment.employee_id.in_(worker_ids)).order_by(ShiftAssignment.start_at)).unique().scalars().all()
    scope = get_scope(db, mgr)
    for i, a in enumerate(rows):
        if i == len(rows) - 1 and len(rows) > 2:
            continue  # one worker has not checked in yet
        r = att.record(db, mgr, scope, ws.RecordIn(assignment_id=a.id, check_in_at=a.start_at - timedelta(minutes=rnd.randint(2, 14))))
        r.source = att.AttendanceSource.SELF
        r.code_verified, r.check_in_distance_m, r.check_in_accuracy_m = True, rnd.randint(15, 120), rnd.randint(6, 40)
        r.flags = ["weak_location"] if i == 1 else []
        if i == 1:
            r.check_in_accuracy_m = 180
    db.flush()
