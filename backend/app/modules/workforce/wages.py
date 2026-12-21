"""Wages and efficiency per worker, from attendance and the job log.

Wages (pay by shift length, set per worker by the super admin)
    Each worker has an 8-hour shift pay (`daily_wage`) and, optionally, a 12-hour shift pay (`shift_pay_12h`).
    For each attendance record the scheduled shift decides which applies: 10 hours or more of scheduled work (after
    the break) is a 12-hour shift, anything shorter an 8-hour shift. The hourly rate is that pay ÷ the scheduled hours,
    so a full shift pays exactly the set amount (when the shift is within an hour of 8 or 12 hours; otherwise the rate
    is pay ÷ 8 or ÷ 12), a short day is paid by the hour, and hours past the shift end are paid
    at the same hourly rate (no overtime premium). Without a schedule the rate is 8-hour pay ÷ 8 (or 12-hour pay ÷ 12
    when 10 hours or more were worked). Without a 12-hour pay, 12-hour shifts use the 8-hour pay ÷ 8.
    Read live from attendance, so it changes as attendance is corrected.

Efficiency
    Each DC line can carry a target: jobs one worker should finish in an hour (set by the super admin).
    Standard hours earned = Σ jobs finished ÷ target. Efficiency = standard hours earned ÷ hours worked.
    100% means exactly on target. A day counts only when the worker has attendance hours and every job they logged
    that day is on a line with a target; other days are listed but not counted, so a missing target never makes a
    worker look slow.
"""
from __future__ import annotations

import uuid
from collections import defaultdict
from datetime import date
from decimal import ROUND_HALF_UP, Decimal
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.errors import NotFound, ValidationFailed
from app.models import AttendanceRecord, AttendanceStatus, Employee, JobLog
from app.modules.workforce.core import Scope, company_tz, employee_brief, get_employee, hm
from app.modules.workforce.people import HOURS_PER_DAY

CENT = Decimal("0.01")
MAX_DAYS = 62


def _money(x: Decimal) -> Decimal:
    return x.quantize(CENT, rounding=ROUND_HALF_UP)


LONG_SHIFT_MINUTES = 600  # 10 h or more of scheduled work counts as a 12-hour shift
H12 = Decimal("12")


def hourly_rate(emp: Employee) -> Decimal | None:
    """The 8-hour shift's hourly rate (shown as the worker's basic rate)."""
    if emp.daily_wage is not None:
        return Decimal(emp.daily_wage) / HOURS_PER_DAY
    return Decimal(emp.base_hourly_rate) if emp.base_hourly_rate is not None else None


def shift_rate(emp: Employee, r: AttendanceRecord) -> tuple[str | None, Decimal | None, int | None]:
    """(shift label, hourly rate, scheduled minutes after the break) for one attendance record."""
    sched = None
    if r.scheduled_start and r.scheduled_end:
        sched = max(0, int((r.scheduled_end - r.scheduled_start).total_seconds() // 60) - (r.break_minutes or 0))
    long_ = (sched if sched else r.worked_minutes) >= LONG_SHIFT_MINUTES
    if emp.daily_wage is None:
        base = hourly_rate(emp)
        return ("12 h" if long_ else "8 h"), base, sched
    if long_ and emp.shift_pay_12h is not None:
        pay, nominal, label = Decimal(emp.shift_pay_12h), H12, "12 h"
    else:
        pay, nominal, label = Decimal(emp.daily_wage), HOURS_PER_DAY, "12 h" if long_ else "8 h"
        if long_:  # no 12-hour pay set: the 8-hour rate per hour
            return label, pay / nominal, sched
    # The pay covers the scheduled shift when it is within an hour of the nominal length (e.g. 9:00–17:30 with a
    # 30-minute break = 8 h); otherwise (a 4-hour shift, say) it is paid per hour at pay ÷ nominal hours.
    if sched and abs(sched - int(nominal * 60)) <= 60:
        return label, pay * 60 / sched, sched
    return label, pay / nominal, sched


def _days(db: Session, emp: Employee, d0: date, d1: date) -> list[dict[str, Any]]:
    """One row per date that has attendance or logged jobs."""
    tz = company_tz(db)
    rate = hourly_rate(emp)
    recs = db.execute(select(AttendanceRecord).where(AttendanceRecord.employee_id == emp.id, AttendanceRecord.work_date >= d0,
                                                     AttendanceRecord.work_date <= d1)).unique().scalars().all()
    att: dict[date, list[AttendanceRecord]] = defaultdict(list)
    for r in recs:
        att[r.work_date].append(r)
    logs = db.execute(select(JobLog).where(JobLog.employee_id == emp.id, JobLog.work_date >= d0, JobLog.work_date <= d1)
                      .order_by(JobLog.work_date, JobLog.created_at)).unique().scalars().all()
    jobs: dict[date, dict[uuid.UUID, dict[str, Any]]] = defaultdict(dict)
    for lg in logs:
        ln = lg.line
        j = jobs[lg.work_date].setdefault(ln.id, {
            "dc_line_id": ln.id, "dc_id": ln.dc_id, "dc_number": ln.dc.dc_number, "customer_name": ln.dc.customer.name,
            "product_name": ln.product.name, "done": 0, "scrap": 0,
            "target_jobs_per_hour": ln.target_jobs_per_hour, "standard_minutes": None})
        j["done"] += lg.qty_done
        j["scrap"] += lg.qty_scrap

    out = []
    for d in sorted(set(att) | set(jobs)):
        worked_recs = [r for r in att.get(d, []) if r.status not in (AttendanceStatus.ABSENT, AttendanceStatus.ON_LEAVE)]
        worked = sum(r.worked_minutes for r in worked_recs)
        regular = extra = 0
        reg_pay = ext_pay = Decimal("0")
        shifts = []
        for r in worked_recs:
            label, r_rate, sched = shift_rate(emp, r)
            in_shift = min(r.worked_minutes, sched) if sched else r.worked_minutes
            regular += in_shift
            extra += r.worked_minutes - in_shift
            if r_rate is not None:
                reg_pay += r_rate * in_shift / 60
                ext_pay += r_rate * (r.worked_minutes - in_shift) / 60
            shifts.append({"label": label, "scheduled_minutes": sched,
                           "hourly_rate": _money(r_rate) if r_rate is not None else None})
        reg_pay = _money(reg_pay) if rate is not None else None
        ext_pay = _money(ext_pay) if rate is not None else None
        lines = list(jobs.get(d, {}).values())
        for j in lines:
            if j["target_jobs_per_hour"]:
                j["standard_minutes"] = round(j["done"] * 60 / float(j["target_jobs_per_hour"]), 1)
        std = sum(j["standard_minutes"] or 0 for j in lines)
        measured = worked > 0 and bool(lines) and all(j["target_jobs_per_hour"] for j in lines)
        why = None
        if lines and not measured:
            why = "No hours recorded this day" if worked == 0 else "Some jobs have no target"
        first_in = min((r.check_in_at for r in worked_recs if r.check_in_at), default=None)
        last_out = max((r.check_out_at for r in worked_recs if r.check_out_at), default=None)
        out.append({
            "date": d, "status": att[d][0].status.value if att.get(d) else None,
            "check_in": hm(first_in, tz) if first_in else None, "check_out": hm(last_out, tz) if last_out else None,
            "worked_minutes": worked, "regular_minutes": regular, "overtime_minutes": extra, "shifts": shifts,
            "regular_pay": reg_pay, "overtime_pay": ext_pay,
            "total_pay": (reg_pay + ext_pay) if rate is not None else None,
            "jobs": lines, "jobs_done": sum(j["done"] for j in lines), "jobs_scrap": sum(j["scrap"] for j in lines),
            "standard_minutes": round(std, 1), "measured": measured, "not_measured_reason": why,
            "efficiency_pct": round(100 * std / worked) if measured else None,
        })
    return out


def _summary(emp: Employee, days: list[dict[str, Any]]) -> dict[str, Any]:
    rate = hourly_rate(emp)
    measured = [d for d in days if d["measured"]]
    m_worked = sum(d["worked_minutes"] for d in measured)
    m_std = sum(d["standard_minutes"] for d in measured)
    money = (lambda k: sum((d[k] for d in days), Decimal("0"))) if rate is not None else (lambda k: None)
    return {
        "employee": employee_brief(emp), "daily_wage": emp.daily_wage, "shift_pay_12h": emp.shift_pay_12h,
        "hourly_rate": _money(rate) if rate is not None else None, "wage_missing": rate is None,
        "days_worked": sum(1 for d in days if d["worked_minutes"] > 0),
        "worked_minutes": sum(d["worked_minutes"] for d in days), "regular_minutes": sum(d["regular_minutes"] for d in days),
        "overtime_minutes": sum(d["overtime_minutes"] for d in days),
        "regular_pay": money("regular_pay"), "overtime_pay": money("overtime_pay"),
        "total_pay": money("total_pay"),
        "jobs_done": sum(d["jobs_done"] for d in days), "jobs_scrap": sum(d["jobs_scrap"] for d in days),
        "measured_days": len(measured), "measured_minutes": m_worked, "standard_minutes": round(m_std, 1),
        "unmeasured_job_days": sum(1 for d in days if d["jobs"] and not d["measured"]),
        "efficiency_pct": round(100 * m_std / m_worked) if m_worked else None,
    }


def _check_range(d0: date, d1: date) -> None:
    if d1 < d0 or (d1 - d0).days >= MAX_DAYS:
        raise ValidationFailed(f"Choose a range of at most {MAX_DAYS} days")


def wages(db: Session, scope: Scope, date_from: date, date_to: date, department_id: uuid.UUID | None = None) -> dict[str, Any]:
    _check_range(date_from, date_to)
    stmt = scope.employee_filter(select(Employee).where(Employee.status == "active"))
    if department_id:
        stmt = stmt.where(Employee.department_id == department_id)
    emps = [e for e in db.execute(stmt.order_by(Employee.first_name, Employee.last_name)).unique().scalars() if scope.manages(e)]
    rows = [_summary(e, _days(db, e, date_from, date_to)) for e in emps]
    paid = [r for r in rows if r["total_pay"] is not None]
    m_worked = sum(r["measured_minutes"] for r in rows)
    totals = {
        "worked_minutes": sum(r["worked_minutes"] for r in rows), "overtime_minutes": sum(r["overtime_minutes"] for r in rows),
        "total_pay": sum((r["total_pay"] for r in paid), Decimal("0")), "overtime_pay": sum((r["overtime_pay"] for r in paid), Decimal("0")),
        "jobs_done": sum(r["jobs_done"] for r in rows), "wage_missing": sum(1 for r in rows if r["wage_missing"]),
        "efficiency_pct": round(100 * sum(r["standard_minutes"] for r in rows) / m_worked) if m_worked else None,
    }
    return {"date_from": date_from, "date_to": date_to, "hours_per_day": HOURS_PER_DAY, "rows": rows, "totals": totals}


def wage_detail(db: Session, scope: Scope, employee_id: uuid.UUID, date_from: date, date_to: date) -> dict[str, Any]:
    _check_range(date_from, date_to)
    emp = get_employee(db, employee_id)
    if not scope.manages(emp):
        raise NotFound("Employee not found")
    days = _days(db, emp, date_from, date_to)
    return {"date_from": date_from, "date_to": date_to, "summary": _summary(emp, days), "days": days}
