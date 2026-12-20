"""The roster: people down the side, days across the top.

A manager clicks a person's day and types the timing. There is nothing to set up first: behind the scenes the roster
finds (or creates) a dated shift with that timing in the person's department, adds a position for them, and assigns
them through the same rules as any other assignment. Leave days are skipped; soft rules (rest, weekly hours) give a
warning that the manager confirms, and the assignment is then saved with the overridden rules recorded on it.
"""
from __future__ import annotations

import uuid
from datetime import date, time, timedelta
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.common import audit
from app.core.database import utcnow
from app.core.deps import Actor
from app.core.errors import BusinessRuleViolation, InvalidState, NotFound, ValidationFailed
from app.models import (
    AssignmentSource, AssignmentStatus, Employee, LeaveRequest, LeaveStatus, OpportunityPosition, OvertimeOpportunity,
    PositionKind, Shift, ShiftAssignment, ShiftStatus, ShiftTemplate,
)
from app.modules.workforce import schemas as s
from app.modules.workforce.core import (
    Scope, company_tz, employee_brief, get_employee, hm, shift_window, workforce_policy,
)
from app.modules.workforce.eligibility import RULE_LABELS, _paid, evaluate, window_for_shift
from app.modules.workforce.leave import is_day_off
from app.modules.workforce.notify import notify
from app.modules.workforce.shifts import ACTIVE_OPP, _sync_positions, create_shift, free_position, insert_assignment, occupant

DEFAULT_WEEK_LIMIT_HOURS = 48
# Names given to common timings when a manager types them; anything else is named by its times.
COMMON_NAMES = {(time(6), time(18)): "Day", (time(18), time(6)): "Night", (time(9), time(17, 30)): "General",
                (time(6), time(14)): "Morning", (time(14), time(22)): "Evening", (time(22), time(6)): "Night"}


def timing_name(start: time, end: time) -> str:
    return COMMON_NAMES.get((start, end)) or f"{start:%H:%M}–{end:%H:%M}"


def _days(week_start: date) -> list[date]:
    return [week_start + timedelta(days=i) for i in range(7)]


def _active(db: Session, emp_ids: list[uuid.UUID], d0: date, d1: date) -> list[ShiftAssignment]:
    A = ShiftAssignment
    if not emp_ids:
        return []
    return list(db.execute(select(A).join(Shift, Shift.id == A.shift_id).where(
        A.employee_id.in_(emp_ids), A.status == AssignmentStatus.ASSIGNED, Shift.shift_date >= d0, Shift.shift_date <= d1)
        .order_by(A.start_at)).unique().scalars())


def _leave_on(db: Session, emp_id: uuid.UUID, d: date) -> LeaveRequest | None:
    return db.execute(select(LeaveRequest).where(
        LeaveRequest.employee_id == emp_id, LeaveRequest.status == LeaveStatus.APPROVED,
        LeaveRequest.start_date <= d, LeaveRequest.end_date >= d)).unique().scalars().first()


# ------------------------------------------------------------------ read
def roster(db: Session, scope: Scope, week_start: date, department_id: uuid.UUID | None = None) -> dict[str, Any]:
    if week_start.weekday() != 0:
        raise ValidationFailed("Weeks start on Monday", details={"field": "week_start"})
    tz = company_tz(db)
    days = _days(week_start)
    today = utcnow().astimezone(tz).date()
    stmt = scope.employee_filter(select(Employee).where(Employee.status == "active"))
    if department_id:
        stmt = stmt.where(Employee.department_id == department_id)
    emps = [e for e in db.execute(stmt.order_by(Employee.first_name, Employee.last_name)).unique().scalars()
            if scope.manages(e)]
    ids = [e.id for e in emps]

    by_cell: dict[tuple[uuid.UUID, date], list[ShiftAssignment]] = {}
    for a in _active(db, ids, days[0], days[-1]):
        by_cell.setdefault((a.employee_id, a.shift.shift_date), []).append(a)
    leave_rows = db.execute(select(LeaveRequest).where(
        LeaveRequest.employee_id.in_(ids), LeaveRequest.status == LeaveStatus.APPROVED,
        LeaveRequest.start_date <= days[-1], LeaveRequest.end_date >= days[0])).unique().scalars().all() if ids else []

    people, day_totals = [], {d: {"date": d, "people": 0, "by_timing": {}} for d in days}
    for e in emps:
        policy = workforce_policy(db, e.department_id)
        limit = e.weekly_hour_limit if e.weekly_hour_limit is not None else policy.weekly_hour_cap
        cells, week_minutes = [], 0
        for d in days:
            lv = next((r for r in leave_rows if r.employee_id == e.id and r.start_date <= d <= r.end_date), None)
            shifts = []
            for a in by_cell.get((e.id, d), []):
                week_minutes += _paid(a)
                start, end = a.start_at.astimezone(tz).time(), a.end_at.astimezone(tz).time()
                shifts.append({"assignment_id": a.id, "shift_id": a.shift_id, "name": a.shift.name,
                               "start": hm(a.start_at, tz), "end": hm(a.end_at, tz),
                               "overnight": a.end_at.astimezone(tz).date() != a.start_at.astimezone(tz).date(),
                               "break_minutes": a.shift.break_minutes, "source": a.source.value,
                               "started": a.start_at <= utcnow(), "department_name": a.shift.department.name,
                               "flags": [RULE_LABELS.get(c, c) for c in (a.rule_overrides or [])],
                               "timing": timing_name(start, end)})
                tot = day_totals[d]
                tot["people"] += 1
                tot["by_timing"][a.shift.name] = tot["by_timing"].get(a.shift.name, 0) + 1
            cells.append({"date": d, "shifts": shifts, "past": d < today,
                          "leave": {"id": lv.id, "type": lv.leave_type.name, "half_day": lv.half_day.value} if lv else None,
                          "day_off": is_day_off(db, e, d)})
        people.append({"employee": employee_brief(e), "cells": cells, "week_minutes": week_minutes,
                       "limit_hours": float(limit) if limit is not None else DEFAULT_WEEK_LIMIT_HOURS})

    # Vacant positions on shifts in this week (from templates, overtime or "New shift"), so nothing is hidden.
    shift_stmt = scope.department_filter(select(Shift).where(Shift.shift_date >= days[0], Shift.shift_date <= days[-1],
                                                              Shift.status == ShiftStatus.SCHEDULED), Shift.department_id)
    if department_id:
        shift_stmt = shift_stmt.where(Shift.department_id == department_id)
    open_by_day: dict[date, int] = {d: 0 for d in days}
    for sh in db.execute(shift_stmt).unique().scalars():
        open_by_day[sh.shift_date] += sum(1 for p in sh.positions if p.is_active and occupant(db, p.id) is None)

    return {"week_start": week_start, "days": days, "today": today, "people": people,
            "totals": [{**day_totals[d], "open": open_by_day[d]} for d in days],
            "timings": quick_picks(db, scope, department_id)}


def quick_picks(db: Session, scope: Scope, department_id: uuid.UUID | None = None) -> list[dict[str, Any]]:
    """Timings to offer as one-click choices: active templates, then timings typed on the roster in the last 8 weeks."""
    tz = company_tz(db)
    seen: dict[tuple[str, str], dict[str, Any]] = {}
    tq = select(ShiftTemplate).where(ShiftTemplate.is_active.is_(True)).order_by(ShiftTemplate.start_time)
    if department_id:
        tq = tq.where(ShiftTemplate.department_id == department_id)
    for t in db.execute(tq).unique().scalars():
        if not scope.manages_department(t.department_id):
            continue
        k = (t.start_time.strftime("%H:%M"), t.end_time.strftime("%H:%M"))
        seen.setdefault(k, {"name": t.name, "start": k[0], "end": k[1], "break_minutes": t.break_minutes,
                            "overnight": t.end_time <= t.start_time, "color": t.color, "from": "template"})
    since = utcnow().astimezone(tz).date() - timedelta(weeks=8)
    sq = scope.department_filter(select(Shift).where(Shift.template_id.is_(None), Shift.shift_date >= since,
                                                      Shift.status == ShiftStatus.SCHEDULED), Shift.department_id)
    if department_id:
        sq = sq.where(Shift.department_id == department_id)
    for sh in db.execute(sq.order_by(Shift.shift_date.desc()).limit(500)).unique().scalars():
        k = (hm(sh.start_at, tz), hm(sh.end_at, tz))
        seen.setdefault(k, {"name": sh.name, "start": k[0], "end": k[1], "break_minutes": sh.break_minutes,
                            "overnight": sh.end_at.astimezone(tz).date() != sh.start_at.astimezone(tz).date(),
                            "color": None, "from": "used"})
    return sorted(seen.values(), key=lambda x: x["start"])[:12]


# ------------------------------------------------------------------ write
def _shrink(db: Session, shift: Shift) -> None:
    """After someone leaves a roster shift, drop the empty position; cancel the shift once nobody is on it."""
    if shift.status != ShiftStatus.SCHEDULED:
        return
    free = [p for p in shift.positions if p.is_active and p.kind == PositionKind.REGULAR and occupant(db, p.id) is None
            and not db.execute(select(OpportunityPosition.position_id)
                               .join(OvertimeOpportunity, OvertimeOpportunity.id == OpportunityPosition.opportunity_id)
                               .where(OpportunityPosition.position_id == p.id, OpportunityPosition.is_active.is_(True),
                                      OvertimeOpportunity.status.in_(ACTIVE_OPP))).first()]
    if not free:
        return
    if shift.template_id is None:  # roster-made shift: it only exists for the people on it
        _sync_positions(db, shift, shift.required_count - 1)
        if shift.required_count == 0 and not any(p.is_active for p in shift.positions):
            shift.status = ShiftStatus.CANCELLED
            db.flush()


def _end(db: Session, actor: Actor, a: ShiftAssignment, reason: str) -> None:
    a.status, a.ended_at, a.end_reason, a.ended_by = AssignmentStatus.RELEASED, utcnow(), reason, actor.user_id
    db.flush()
    _shrink(db, a.shift)


def _find_or_create(db: Session, actor: Actor, scope: Scope, emp: Employee, d: date, start: time, end: time,
                    break_minutes: int | None, name: str | None) -> Shift:
    tz = company_tz(db)
    sa, ea = shift_window(d, start, end, tz)
    q = select(Shift).where(Shift.department_id == emp.department_id, Shift.shift_date == d, Shift.status == ShiftStatus.SCHEDULED,
                            Shift.start_at == sa, Shift.end_at == ea)
    if break_minutes is not None:
        q = q.where(Shift.break_minutes == break_minutes)
    if name:
        q = q.where(Shift.name == name)
    shift = db.execute(q.order_by(Shift.template_id.is_(None), Shift.created_at)).unique().scalars().first()
    if shift:
        return shift
    shift = create_shift(db, actor, scope, s.ShiftCreate(shift_date=d, name=name or timing_name(start, end), start_time=start,
                                                         end_time=end, break_minutes=break_minutes, department_id=emp.department_id,
                                                         required_count=0))
    return shift


def set_cells(db: Session, actor: Actor, scope: Scope, data: s.RosterSetIn, *, dry_run: bool = False) -> dict[str, Any]:
    """Give one person the same timing on one or more days.

    Each day is saved inside its own savepoint, so a day that cannot be saved leaves that day as it was. If any day
    breaks a soft rule and the manager has not confirmed, nothing is saved (the error lists every day's warnings).
    With dry_run the caller rolls the whole transaction back; it is used to show warnings before saving.
    """
    emp = get_employee(db, data.employee_id)
    if not scope.manages(emp):
        raise NotFound("Employee not found")
    scope.require_department(emp.department_id, "workforce.schedule")
    if data.start_time == data.end_time:
        raise ValidationFailed("Start and end time must differ", details={"field": "end_time"})
    tz = company_tz(db)
    policy = workforce_policy(db, emp.department_id)
    now = utcnow()
    results: list[dict[str, Any]] = []
    saved: list[tuple[date, ShiftAssignment, bool]] = []
    needs_confirmation = False
    for d in sorted(set(data.dates)):
        row: dict[str, Any] = {"date": d, "status": "saved", "message": None, "warnings": []}
        results.append(row)
        lv = _leave_on(db, emp.id, d)
        if lv:
            row.update(status="skipped", message=f"On leave ({lv.leave_type.name})")
            continue
        sa, ea = shift_window(d, data.start_time, data.end_time, tz)
        if sa <= now:
            row.update(status="skipped", message="This day has already started")
            continue
        current = _active(db, [emp.id], d, d)
        if len(current) == 1 and current[0].start_at == sa and current[0].end_at == ea and \
                (data.break_minutes is None or current[0].shift.break_minutes == data.break_minutes):
            row.update(status="unchanged")
            continue
        if any(a.start_at <= now for a in current):
            row.update(status="skipped", message="Their shift on this day has already started")
            continue
        if any(a.source != AssignmentSource.SCHEDULE for a in current):
            row.update(status="skipped", message="They are covering an overtime shift that day; change it from Overtime")
            continue
        if current:
            row["message"] = "Replaces " + ", ".join(f"{hm(a.start_at, tz)}–{hm(a.end_at, tz)}" for a in current)
        sp = db.begin_nested()
        for a in current:
            _end(db, actor, a, "Changed on the roster")
        shift = _find_or_create(db, actor, scope, emp, d, data.start_time, data.end_time, data.break_minutes, data.name)
        failures = evaluate(db, emp, window_for_shift(shift), policy, context="schedule")
        hard = [f for f in failures if f.hard]
        if hard:
            sp.rollback()
            row.update(status="skipped", message=hard[0].message)
            continue
        row["warnings"] = [f.message for f in failures]
        if failures and not data.confirm_warnings:
            needs_confirmation = True
            row["status"] = "needs_confirmation"
        try:
            pos = free_position(db, shift)
        except BusinessRuleViolation:
            _sync_positions(db, shift, shift.required_count + 1)
            pos = free_position(db, shift)
        reason = None
        if failures:
            reason = data.reason or "Confirmed on the roster: " + "; ".join(f.message for f in failures)
        a = insert_assignment(db, position=pos, shift=shift, employee=emp, source=AssignmentSource.SCHEDULE, actor=actor,
                              reason=reason, overrides=[f.code for f in failures])
        sp.commit()
        saved.append((d, a, bool(current)))

    if dry_run:
        return {"employee": employee_brief(emp), "results": results, "saved": 0, "needs_confirmation": needs_confirmation}
    if needs_confirmation:
        raise BusinessRuleViolation("Some days break a scheduling rule. Check the warnings and save again to confirm.",
                                    code="rules_failed", details={"results": [{**r, "date": r["date"].isoformat()} for r in results]})
    if saved:
        lines = "; ".join(f"{d:%a %d %b} {hm(a.start_at, tz)}–{hm(a.end_at, tz)}" + (" (changed)" if changed else "")
                          for d, a, changed in saved)
        if emp.user_id:
            notify(db, [emp.user_id], "shift_changed", f"New shift{'s' if len(saved) > 1 else ''} on the roster",
                   f"You are rostered for: {lines}.", {"assignment_ids": [str(a.id) for _, a, _ in saved]})
        audit(db, actor, "workforce.roster.set", "employee", emp.id,
              {"dates": [d for d, *_ in saved], "start": data.start_time, "end": data.end_time,
               "overrides": sorted({c for _, a, _ in saved for c in (a.rule_overrides or [])})})
    return {"employee": employee_brief(emp), "results": results, "saved": len(saved), "needs_confirmation": False}


def remove_cell(db: Session, actor: Actor, scope: Scope, data: s.RosterRemoveIn) -> dict[str, Any]:
    emp = get_employee(db, data.employee_id)
    if not scope.manages(emp):
        raise NotFound("Employee not found")
    scope.require_department(emp.department_id, "workforce.schedule")
    current = [a for a in _active(db, [emp.id], data.date, data.date) if a.source == AssignmentSource.SCHEDULE]
    if not current:
        raise NotFound("No rostered shift on this day")
    if any(a.start_at <= utcnow() for a in current):
        raise InvalidState("This shift has started; record attendance instead")
    tz = company_tz(db)
    reason = data.reason or "Removed from the roster"
    for a in current:
        _end(db, actor, a, reason)
    if emp.user_id:
        a = current[0]
        notify(db, [emp.user_id], "shift_changed", f"Shift removed: {data.date:%a %d %b}",
               f"You are no longer rostered on {data.date:%a %d %b} ({hm(a.start_at, tz)}–{hm(a.end_at, tz)}). Reason: {reason}",
               {"assignment_id": str(a.id)})
    audit(db, actor, "workforce.roster.remove", "employee", emp.id, {"date": data.date, "reason": reason})
    return {"employee": employee_brief(emp), "date": data.date, "removed": len(current)}
