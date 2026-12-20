"""Wages and efficiency per worker, from attendance and the job log.

Wages
    hourly rate = daily wage ÷ 8.
    Regular hours are paid at the hourly rate. Overtime hours are split off by the overtime policy (by default after
    9 h a day or 48 h a week, and all hours on a weekly off or holiday) and paid at the policy's multiplier (2× by
    default), plus any night allowance. This is the same calculation the Overtime records page uses, read live from
    attendance, so it changes as attendance is corrected.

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
from datetime import date, timedelta
from decimal import ROUND_HALF_UP, Decimal
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.errors import NotFound, ValidationFailed
from app.models import AttendanceRecord, AttendanceStatus, Employee, JobLog
from app.modules.workforce.core import Scope, company_tz, employee_brief, get_employee, hm, week_start
from app.modules.workforce.overtime import compute_week
from app.modules.workforce.people import HOURS_PER_DAY

CENT = Decimal("0.01")
MAX_DAYS = 62


def _money(x: Decimal) -> Decimal:
    return x.quantize(CENT, rounding=ROUND_HALF_UP)


def hourly_rate(emp: Employee) -> Decimal | None:
    if emp.daily_wage is not None:
        return Decimal(emp.daily_wage) / HOURS_PER_DAY
    return Decimal(emp.base_hourly_rate) if emp.base_hourly_rate is not None else None


def _days(db: Session, emp: Employee, d0: date, d1: date) -> list[dict[str, Any]]:
    """One row per date that has attendance or logged jobs."""
    tz = company_tz(db)
    rate = hourly_rate(emp)
    recs = db.execute(select(AttendanceRecord).where(AttendanceRecord.employee_id == emp.id, AttendanceRecord.work_date >= d0,
                                                     AttendanceRecord.work_date <= d1)).unique().scalars().all()
    att: dict[date, list[AttendanceRecord]] = defaultdict(list)
    for r in recs:
        att[r.work_date].append(r)
    split: dict[date, dict[str, Any]] = {}
    ws = week_start(d0)
    while ws <= d1:
        split.update({d: v for d, v in compute_week(db, emp, ws).items() if d0 <= d <= d1})
        ws += timedelta(days=7)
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
        sp = split.get(d)
        if sp:
            regular, ot = sp["regular_minutes"], sp["payable_minutes"]
            multiplier, night_pay = Decimal(sp["multiplier"] or 0), Decimal(sp["night_allowance"] or 0)
        else:  # no overtime policy applies: every hour is a regular hour
            regular, ot, multiplier, night_pay = worked, 0, Decimal("0"), Decimal("0")
        reg_pay = _money(rate / 60 * regular) if rate is not None else None
        ot_pay = _money(rate / 60 * ot * multiplier) if rate is not None else None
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
            "worked_minutes": worked, "regular_minutes": regular, "overtime_minutes": ot, "overtime_multiplier": multiplier,
            "regular_pay": reg_pay, "overtime_pay": ot_pay, "night_allowance": _money(night_pay),
            "total_pay": (reg_pay + ot_pay + _money(night_pay)) if rate is not None else None,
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
        "employee": employee_brief(emp), "daily_wage": emp.daily_wage,
        "hourly_rate": _money(rate) if rate is not None else None, "wage_missing": rate is None,
        "days_worked": sum(1 for d in days if d["worked_minutes"] > 0),
        "worked_minutes": sum(d["worked_minutes"] for d in days), "regular_minutes": sum(d["regular_minutes"] for d in days),
        "overtime_minutes": sum(d["overtime_minutes"] for d in days),
        "regular_pay": money("regular_pay"), "overtime_pay": money("overtime_pay"), "night_allowance": money("night_allowance"),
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
