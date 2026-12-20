"""Job-work service: customers, products, inward DCs, daily job logs, outward challans and the DC tracker.

Every quantity change goes through `_lock_lines`, which takes row locks on the DC lines in a fixed (id) order, then
re-checks the balance. The CHECK constraints on `jw_inward_dc_lines` are the last line of defence.
"""
from __future__ import annotations

import uuid
from collections import defaultdict
from datetime import date, timedelta
from decimal import ROUND_FLOOR, Decimal
from typing import Any, Iterable

from sqlalchemy import func, or_, select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.core.common import audit, diff, next_number
from app.core.database import utcnow
from app.core.deps import Actor
from app.core.errors import BusinessRuleViolation, Conflict, InvalidState, NotFound, PermissionDenied, ValidationFailed
from app.models import (
    AssignmentStatus, AttendanceRecord, ChallanStatus, DcStatus, Employee, EmployeeStatus, InwardDC, InwardDCLine, JobCustomer,
    JobLog, JobProduct, LogSource, OutwardChallan, OutwardLine, Shift, ShiftAssignment, ShiftStatus,
)
from app.modules.jobwork import schemas as s
from app.modules.workforce.core import company_tz, get_scope, require_me


def today(db: Session) -> date:
    return utcnow().astimezone(company_tz(db)).date()


# ------------------------------------------------------------------ outputs
def customer_out(c: JobCustomer) -> dict[str, Any]:
    return {"id": c.id, "code": c.code, "name": c.name, "gstin": c.gstin, "address": c.address, "contact_name": c.contact_name,
            "phone": c.phone, "is_active": c.is_active}


def product_out(p: JobProduct) -> dict[str, Any]:
    return {"id": p.id, "code": p.code, "name": p.name, "customer_id": p.customer_id,
            "customer_name": p.customer.name if p.customer else None, "raw_material": p.raw_material, "unit": p.unit,
            "jobs_per_unit": p.jobs_per_unit, "drawing_no": p.drawing_no, "target_jobs_per_hour": p.target_jobs_per_hour,
            "is_active": p.is_active}


def line_out(ln: InwardDCLine) -> dict[str, Any]:
    pct = round(100 * (ln.dispatched + ln.scrapped + ln.returned) / ln.jobs_expected) if ln.jobs_expected else 0
    return {"id": ln.id, "line_no": ln.line_no, "product": {"id": ln.product.id, "code": ln.product.code, "name": ln.product.name},
            "raw_material": ln.raw_material, "qty_received": ln.qty_received, "unit": ln.unit, "jobs_expected": ln.jobs_expected,
            "finished": ln.finished, "scrapped": ln.scrapped, "dispatched": ln.dispatched, "returned": ln.returned,
            "to_make": ln.to_make, "ready": ln.ready, "balanced": ln.is_balanced, "closed_pct": pct,
            "target_jobs_per_hour": ln.target_jobs_per_hour}


def _totals(lines: Iterable[InwardDCLine]) -> dict[str, int]:
    t = {k: 0 for k in ("jobs_expected", "finished", "scrapped", "dispatched", "returned", "to_make", "ready")}
    for ln in lines:
        for k in t:
            t[k] += getattr(ln, k)
    return t


def dc_out(db: Session, dc: InwardDC) -> dict[str, Any]:
    end = dc.closed_at.astimezone(company_tz(db)).date() if dc.closed_at else today(db)
    return {"id": dc.id, "customer": {"id": dc.customer.id, "code": dc.customer.code, "name": dc.customer.name},
            "dc_number": dc.dc_number, "dc_date": dc.dc_date, "received_on": dc.received_on, "vehicle_no": dc.vehicle_no,
            "notes": dc.notes, "status": dc.status.value, "closed_at": dc.closed_at, "age_days": (end - dc.received_on).days,
            "totals": _totals(dc.lines), "lines": [line_out(ln) for ln in dc.lines]}


def log_out(lg: JobLog, checked_in: bool | None = None) -> dict[str, Any]:
    ln = lg.line
    return {"id": lg.id, "work_date": lg.work_date, "qty_done": lg.qty_done, "qty_scrap": lg.qty_scrap, "scrap_reason": lg.scrap_reason,
            "notes": lg.notes, "source": lg.source.value, "created_at": lg.created_at,
            "employee": {"id": lg.employee.id, "employee_code": lg.employee.employee_code, "full_name": lg.employee.full_name},
            "dc_line_id": ln.id, "dc_id": ln.dc_id, "dc_number": ln.dc.dc_number, "customer_name": ln.dc.customer.name,
            "product_name": ln.product.name, "checked_in": checked_in}


def challan_out(ch: OutwardChallan) -> dict[str, Any]:
    lines = [{"id": ol.id, "dc_line_id": ol.dc_line_id, "dc_id": ol.line.dc_id, "dc_number": ol.line.dc.dc_number,
              "dc_date": ol.line.dc.dc_date, "product_name": ol.line.product.name, "product_code": ol.line.product.code,
              "raw_material": ol.line.raw_material, "qty_ok": ol.qty_ok, "qty_returned": ol.qty_returned,
              "return_reason": ol.return_reason} for ol in sorted(ch.lines, key=lambda x: (x.line.dc.dc_number, x.line.line_no))]
    c = ch.customer
    return {"id": ch.id, "number": ch.number, "challan_date": ch.challan_date, "vehicle_no": ch.vehicle_no, "notes": ch.notes,
            "status": ch.status.value, "cancelled_at": ch.cancelled_at, "cancel_reason": ch.cancel_reason, "created_at": ch.created_at,
            "customer": {"id": c.id, "code": c.code, "name": c.name, "gstin": c.gstin, "address": c.address},
            "lines": lines, "total_ok": sum(x["qty_ok"] for x in lines), "total_returned": sum(x["qty_returned"] for x in lines),
            "dc_numbers": sorted({x["dc_number"] for x in lines})}


# ------------------------------------------------------------------ customers & products
def _unique(db: Session, model, code: str, label: str) -> None:
    if db.execute(select(model.id).where(func.lower(model.code) == code.lower())).first():
        raise Conflict(f"{label} code '{code}' already exists")


def create_customer(db: Session, actor: Actor, data: s.CustomerIn) -> JobCustomer:
    _unique(db, JobCustomer, data.code, "Customer")
    c = JobCustomer(**data.model_dump(), created_by=actor.user_id)
    db.add(c)
    db.flush()
    audit(db, actor, "jobwork.customer.create", "jw_customer", c.id, data.model_dump())
    return c


def update_customer(db: Session, actor: Actor, cid: uuid.UUID, data: s.CustomerUpdate) -> JobCustomer:
    c = get(db, JobCustomer, cid, "Customer")
    changes = diff(c, data.model_dump(exclude_unset=True))
    c.updated_by = actor.user_id
    audit(db, actor, "jobwork.customer.update", "jw_customer", c.id, changes)
    return c


def create_product(db: Session, actor: Actor, data: s.JobProductIn) -> JobProduct:
    _unique(db, JobProduct, data.code, "Product")
    if data.customer_id:
        get(db, JobCustomer, data.customer_id, "Customer")
    if data.target_jobs_per_hour is not None:
        actor.require("jobwork.targets")
    p = JobProduct(**data.model_dump(), created_by=actor.user_id)
    db.add(p)
    db.flush()
    audit(db, actor, "jobwork.product.create", "jw_product", p.id, data.model_dump())
    return p


def update_product(db: Session, actor: Actor, pid: uuid.UUID, data: s.JobProductUpdate) -> tuple[JobProduct, int]:
    """Returns the product and how many open DC lines got its new target (0 unless asked)."""
    p = get(db, JobProduct, pid, "Product")
    fields = data.model_dump(exclude_unset=True, exclude={"apply_target_to_open_dcs"})
    if "target_jobs_per_hour" in fields and fields["target_jobs_per_hour"] != p.target_jobs_per_hour:
        actor.require("jobwork.targets")
    if data.apply_target_to_open_dcs:
        actor.require("jobwork.targets")
    changes = diff(p, fields)
    p.updated_by = actor.user_id
    db.flush()
    applied = 0
    if data.apply_target_to_open_dcs and p.target_jobs_per_hour is not None:
        open_dcs = select(InwardDC.id).where(InwardDC.status == DcStatus.OPEN)
        applied = db.execute(update(InwardDCLine)
                             .where(InwardDCLine.product_id == p.id, InwardDCLine.target_jobs_per_hour.is_(None),
                                    InwardDCLine.dc_id.in_(open_dcs))
                             .values(target_jobs_per_hour=p.target_jobs_per_hour)
                             .execution_options(synchronize_session="fetch")).rowcount or 0
        changes["applied_to_open_dc_lines"] = applied
    db.refresh(p)
    audit(db, actor, "jobwork.product.update", "jw_product", p.id, changes)
    return p, applied


def get(db: Session, model, obj_id: uuid.UUID, label: str):
    obj = db.get(model, obj_id)
    if obj is None:
        raise NotFound(f"{label} not found")
    return obj


# ------------------------------------------------------------------ inward DCs
def _jobs_for(product: JobProduct, qty: Decimal) -> int:
    jobs = int((qty * product.jobs_per_unit).to_integral_value(rounding=ROUND_FLOOR))
    if jobs <= 0:
        raise ValidationFailed(f"{qty} {product.unit} of {product.name} makes no whole job; enter the number of jobs")
    return jobs


def create_dc(db: Session, actor: Actor, data: s.DcIn) -> InwardDC:
    customer = get(db, JobCustomer, data.customer_id, "Customer")
    if not customer.is_active:
        raise InvalidState("This customer is inactive")
    number = data.dc_number.strip()
    dup = db.execute(select(InwardDC).where(InwardDC.customer_id == customer.id,
                                            func.lower(InwardDC.dc_number) == number.lower())).unique().scalar_one_or_none()
    if dup is not None:
        raise Conflict(f"DC {number} from {customer.name} is already recorded (received {dup.received_on:%d %b %Y})",
                       code="dc_exists", details={"dc_id": str(dup.id)})
    dc = InwardDC(customer_id=customer.id, customer=customer, dc_number=number, dc_date=data.dc_date,
                  received_on=data.received_on or today(db), vehicle_no=data.vehicle_no, notes=data.notes, created_by=actor.user_id)
    if dc.received_on > today(db):
        raise ValidationFailed("Received date cannot be in the future")
    for i, ln in enumerate(data.lines, start=1):
        product = get(db, JobProduct, ln.product_id, "Product")
        # a line without a target takes the product's default; typing a different one needs jobwork.targets
        target = ln.target_jobs_per_hour if ln.target_jobs_per_hour is not None else product.target_jobs_per_hour
        if ln.target_jobs_per_hour is not None and ln.target_jobs_per_hour != product.target_jobs_per_hour:
            actor.require("jobwork.targets")
        if not product.is_active:
            raise InvalidState(f"Product {product.name} is inactive")
        if product.customer_id and product.customer_id != customer.id:
            raise ValidationFailed(f"{product.name} belongs to another customer")
        jobs = ln.jobs_expected or _jobs_for(product, ln.qty_received)
        dc.lines.append(InwardDCLine(line_no=i, product_id=product.id, product=product, qty_received=ln.qty_received, unit=product.unit,
                                     raw_material=ln.raw_material or product.raw_material, jobs_expected=jobs,
                                     target_jobs_per_hour=target))
    db.add(dc)
    try:
        with db.begin_nested():
            db.flush()
    except IntegrityError:
        raise Conflict(f"DC {number} from {customer.name} is already recorded", code="dc_exists") from None
    audit(db, actor, "jobwork.dc.create", "jw_inward_dc", dc.id, data.model_dump())
    return dc


def get_dc(db: Session, dc_id: uuid.UUID) -> InwardDC:
    return get(db, InwardDC, dc_id, "DC")


def update_dc(db: Session, actor: Actor, dc_id: uuid.UUID, data: s.DcUpdate) -> InwardDC:
    dc = get_dc(db, dc_id)
    changes = diff(dc, data.model_dump(exclude_unset=True))
    dc.updated_by = actor.user_id
    audit(db, actor, "jobwork.dc.update", "jw_inward_dc", dc.id, changes)
    return dc


def update_dc_line(db: Session, actor: Actor, line_id: uuid.UUID, data: s.DcLineUpdate) -> InwardDC:
    (ln,) = _lock_lines(db, [line_id])
    jobs = data.jobs_expected or _jobs_for(ln.product, data.qty_received)
    used = ln.finished + ln.scrapped + ln.returned
    if jobs < used:
        raise BusinessRuleViolation(f"{used} jobs are already logged or sent back on this line; the total cannot be less")
    before = {"qty_received": ln.qty_received, "jobs_expected": ln.jobs_expected}
    ln.qty_received, ln.jobs_expected = data.qty_received, jobs
    db.flush()
    _refresh(db, [ln.dc])
    audit(db, actor, "jobwork.dc.line_correct", "jw_inward_dc_line", ln.id,
          {"before": before, "after": {"qty_received": data.qty_received, "jobs_expected": jobs}, "reason": data.reason})
    return ln.dc


def set_line_target(db: Session, actor: Actor, line_id: uuid.UUID, data: s.DcLineTargetIn) -> InwardDC:
    actor.require("jobwork.targets")
    ln = get(db, InwardDCLine, line_id, "DC line")
    before = ln.target_jobs_per_hour
    ln.target_jobs_per_hour = data.target_jobs_per_hour
    db.flush()
    audit(db, actor, "jobwork.dc.line_target", "jw_inward_dc_line", ln.id,
          {"from": before, "to": data.target_jobs_per_hour, "dc_number": ln.dc.dc_number})
    return ln.dc


def delete_dc(db: Session, actor: Actor, dc_id: uuid.UUID) -> None:
    dc = get_dc(db, dc_id)
    _lock_lines(db, [ln.id for ln in dc.lines])
    if any(ln.finished or ln.scrapped or ln.dispatched or ln.returned for ln in dc.lines) or db.execute(
            select(JobLog.id).join(InwardDCLine).where(InwardDCLine.dc_id == dc.id).limit(1)).first():
        raise InvalidState("Work has been logged or dispatched on this DC; it can no longer be deleted")
    audit(db, actor, "jobwork.dc.delete", "jw_inward_dc", dc.id, {"dc_number": dc.dc_number, "customer": dc.customer.name})
    db.delete(dc)
    db.flush()


def list_dcs(db: Session, *, status: str | None = None, customer_id: uuid.UUID | None = None, q: str | None = None,
             page: int = 1, page_size: int = 50) -> dict[str, Any]:
    stmt = select(InwardDC)
    if status in ("open", "closed"):
        stmt = stmt.where(InwardDC.status == DcStatus(status))
    if customer_id:
        stmt = stmt.where(InwardDC.customer_id == customer_id)
    if q:
        like = f"%{q.strip().lower()}%"
        stmt = stmt.where(or_(func.lower(InwardDC.dc_number).like(like), InwardDC.id.in_(
            select(InwardDCLine.dc_id).join(JobProduct).where(func.lower(JobProduct.name).like(like))),
            InwardDC.customer_id.in_(select(JobCustomer.id).where(func.lower(JobCustomer.name).like(like)))))
    total = db.execute(select(func.count()).select_from(stmt.subquery())).scalar_one()
    rows = db.execute(stmt.order_by(InwardDC.status, InwardDC.received_on, InwardDC.dc_number)
                      .limit(page_size).offset((page - 1) * page_size)).unique().scalars().all()
    return {"items": [dc_out(db, d) for d in rows], "total": total, "page": page, "page_size": page_size}


def dc_detail(db: Session, dc_id: uuid.UUID) -> dict[str, Any]:
    dc = get_dc(db, dc_id)
    out = dc_out(db, dc)
    line_ids = [ln.id for ln in dc.lines]
    logs = db.execute(select(JobLog).where(JobLog.dc_line_id.in_(line_ids))
                      .order_by(JobLog.work_date.desc(), JobLog.created_at.desc())).unique().scalars().all() if line_ids else []
    workers: dict[uuid.UUID, dict[str, Any]] = {}
    for lg in logs:
        w = workers.setdefault(lg.employee_id, {"employee": {"id": lg.employee.id, "employee_code": lg.employee.employee_code,
                                                             "full_name": lg.employee.full_name},
                                                "done": 0, "scrap": 0, "days": set(), "last_date": lg.work_date})
        w["done"] += lg.qty_done
        w["scrap"] += lg.qty_scrap
        w["days"].add(lg.work_date)
    out["workers"] = sorted(({**w, "days": len(w["days"])} for w in workers.values()), key=lambda w: -w["done"])
    out["logs"] = [log_out(lg) for lg in logs[:200]]
    chs = db.execute(select(OutwardChallan).where(OutwardChallan.id.in_(
        select(OutwardLine.challan_id).where(OutwardLine.dc_line_id.in_(line_ids)))).order_by(OutwardChallan.challan_date.desc(),
                                                                                              OutwardChallan.number.desc())
                     ).unique().scalars().all() if line_ids else []
    out["challans"] = []
    for ch in chs:
        mine = [ol for ol in ch.lines if ol.dc_line_id in line_ids]
        out["challans"].append({"id": ch.id, "number": ch.number, "challan_date": ch.challan_date, "status": ch.status.value,
                                "qty_ok": sum(o.qty_ok for o in mine), "qty_returned": sum(o.qty_returned for o in mine)})
    return out


def open_lines(db: Session, customer_id: uuid.UUID | None = None, *, for_dispatch: bool = False) -> list[dict[str, Any]]:
    """DC lines a worker can log on (something left to make) or a dispatcher can send (something ready or left)."""
    stmt = select(InwardDCLine).join(InwardDC).where(InwardDC.status == DcStatus.OPEN)
    if customer_id:
        stmt = stmt.where(InwardDC.customer_id == customer_id)
    rows = db.execute(stmt.order_by(InwardDC.received_on, InwardDC.dc_number, InwardDCLine.line_no)).unique().scalars().all()
    out = []
    for ln in rows:
        if (ln.ready > 0 or ln.to_make > 0) if for_dispatch else ln.to_make > 0:
            out.append({**line_out(ln), "dc_id": ln.dc_id, "dc_number": ln.dc.dc_number, "received_on": ln.dc.received_on,
                        "customer": {"id": ln.dc.customer.id, "name": ln.dc.customer.name}})
    return out


# ------------------------------------------------------------------ locking & balance
def _lock_lines(db: Session, line_ids: Iterable[uuid.UUID]) -> list[InwardDCLine]:
    """Lock DC lines (in id order, so concurrent writers never deadlock) and return them in the order asked."""
    order = list(dict.fromkeys(line_ids))
    if not order:
        return []
    rows = db.execute(select(InwardDCLine).where(InwardDCLine.id.in_(order)).order_by(InwardDCLine.id)
                      .with_for_update(of=InwardDCLine).execution_options(populate_existing=True)).unique().scalars().all()
    by_id = {r.id: r for r in rows}
    if len(by_id) != len(order):
        raise NotFound("DC line not found")
    return [by_id[i] for i in order]


def _refresh(db: Session, dcs: Iterable[InwardDC]) -> None:
    """Close a DC when every line balances; reopen it when a change un-balances it."""
    for dc in {d.id: d for d in dcs}.values():
        balanced = all(ln.is_balanced for ln in dc.lines)
        if balanced and dc.status == DcStatus.OPEN:
            dc.status, dc.closed_at = DcStatus.CLOSED, utcnow()
        elif not balanced and dc.status == DcStatus.CLOSED:
            dc.status, dc.closed_at = DcStatus.OPEN, None
    db.flush()


def _label(ln: InwardDCLine) -> str:
    return f"DC {ln.dc.dc_number} ({ln.product.name})"


# ------------------------------------------------------------------ daily job log
def _checked_in(db: Session, employee_ids: Iterable[uuid.UUID], d0: date, d1: date) -> set[tuple[uuid.UUID, date]]:
    """(employee, local date) pairs with a check-in, matched on the shift date or the local check-in date."""
    ids = list(set(employee_ids))
    if not ids:
        return set()
    tz = company_tz(db)
    rows = db.execute(select(AttendanceRecord.employee_id, AttendanceRecord.work_date, AttendanceRecord.check_in_at).where(
        AttendanceRecord.employee_id.in_(ids), AttendanceRecord.check_in_at.is_not(None),
        AttendanceRecord.work_date.between(d0 - timedelta(days=1), d1 + timedelta(days=1)))).all()
    out: set[tuple[uuid.UUID, date]] = set()
    for emp, wd, ci in rows:
        out.add((emp, wd))
        out.add((emp, ci.astimezone(tz).date()))
    return out


def _resolve_worker(db: Session, actor: Actor, employee_id: uuid.UUID | None) -> tuple[Employee, LogSource]:
    scope = get_scope(db, actor)
    if employee_id and not scope.is_self(employee_id):
        actor.require("jobwork.log.manage")
        emp = get(db, Employee, employee_id, "Employee")
        return emp, LogSource.SUPERVISOR
    actor.require("jobwork.log")
    return require_me(scope), LogSource.SELF


def create_log(db: Session, actor: Actor, data: s.LogIn) -> JobLog:
    emp, source = _resolve_worker(db, actor, data.employee_id)
    if emp.status not in (EmployeeStatus.ACTIVE, EmployeeStatus.ON_LEAVE):
        raise InvalidState(f"{emp.full_name} is not an active employee")
    t = today(db)
    work_date = data.work_date or t
    if work_date > t:
        raise ValidationFailed("Work cannot be logged for a future date")
    if work_date != t and not actor.has("jobwork.log.manage"):
        raise PermissionDenied("You can only log today's work. Ask your supervisor to add an earlier day.", code="only_today")
    if work_date < t - timedelta(days=31):
        raise ValidationFailed("Work older than 31 days cannot be logged")
    (ln,) = _lock_lines(db, [data.dc_line_id])
    if ln.dc.status != DcStatus.OPEN:
        raise InvalidState(f"DC {ln.dc.dc_number} is closed")
    asked = data.qty_done + data.qty_scrap
    if asked > ln.to_make:
        raise BusinessRuleViolation(
            f"Only {ln.to_make} jobs are left to make on {_label(ln)}" if ln.to_make else f"Nothing is left to make on {_label(ln)}",
            code="more_than_left", details={"to_make": ln.to_make})
    ln.finished += data.qty_done
    ln.scrapped += data.qty_scrap
    lg = JobLog(dc_line_id=ln.id, line=ln, employee_id=emp.id, employee=emp, work_date=work_date, qty_done=data.qty_done,
                qty_scrap=data.qty_scrap, scrap_reason=data.scrap_reason, notes=data.notes, source=source, logged_by=actor.user_id)
    db.add(lg)
    db.flush()
    _refresh(db, [ln.dc])
    audit(db, actor, "jobwork.log.create", "jw_job_log", lg.id,
          {"dc": ln.dc.dc_number, "line": ln.line_no, "employee": emp.employee_code, "work_date": work_date,
           "qty_done": data.qty_done, "qty_scrap": data.qty_scrap, "source": source.value})
    return lg


def _editable_log(db: Session, actor: Actor, log_id: uuid.UUID) -> JobLog:
    lg = get(db, JobLog, log_id, "Entry")
    if actor.has("jobwork.log.manage"):
        return lg
    scope = get_scope(db, actor)
    if not scope.is_self(lg.employee_id):
        raise NotFound("Entry not found")
    if lg.work_date != today(db):
        raise PermissionDenied("Only today's entries can be changed. Ask your supervisor.", code="only_today")
    return lg


def update_log(db: Session, actor: Actor, log_id: uuid.UUID, data: s.LogUpdate) -> JobLog:
    lg = _editable_log(db, actor, log_id)
    (ln,) = _lock_lines(db, [lg.dc_line_id])
    d_done, d_scrap = data.qty_done - lg.qty_done, data.qty_scrap - lg.qty_scrap
    if d_done + d_scrap > ln.to_make:
        raise BusinessRuleViolation(f"Only {ln.to_make} more jobs are left to make on {_label(ln)}", code="more_than_left")
    if ln.finished + d_done < ln.dispatched:
        raise BusinessRuleViolation(f"{ln.dispatched} jobs from {_label(ln)} are already dispatched; "
                                    "cancel or correct the challan first", code="already_dispatched")
    before = {"qty_done": lg.qty_done, "qty_scrap": lg.qty_scrap, "scrap_reason": lg.scrap_reason}
    ln.finished += d_done
    ln.scrapped += d_scrap
    lg.qty_done, lg.qty_scrap, lg.scrap_reason = data.qty_done, data.qty_scrap, data.scrap_reason if data.qty_scrap else None
    db.flush()
    _refresh(db, [ln.dc])
    audit(db, actor, "jobwork.log.update", "jw_job_log", lg.id,
          {"before": before, "after": data.model_dump(exclude={"reason"}), "reason": data.reason})
    return lg


def delete_log(db: Session, actor: Actor, log_id: uuid.UUID, reason: str) -> None:
    lg = _editable_log(db, actor, log_id)
    (ln,) = _lock_lines(db, [lg.dc_line_id])
    if ln.finished - lg.qty_done < ln.dispatched:
        raise BusinessRuleViolation(f"{ln.dispatched} jobs from {_label(ln)} are already dispatched; "
                                    "cancel or correct the challan first", code="already_dispatched")
    ln.finished -= lg.qty_done
    ln.scrapped -= lg.qty_scrap
    audit(db, actor, "jobwork.log.delete", "jw_job_log", lg.id,
          {"employee": lg.employee.employee_code, "dc": ln.dc.dc_number, "work_date": lg.work_date, "qty_done": lg.qty_done,
           "qty_scrap": lg.qty_scrap, "reason": reason})
    db.delete(lg)
    db.flush()
    _refresh(db, [ln.dc])


def list_logs(db: Session, actor: Actor, *, date_from: date, date_to: date, employee_id: uuid.UUID | None = None,
              dc_id: uuid.UUID | None = None, mine: bool = False) -> list[dict[str, Any]]:
    stmt = select(JobLog).where(JobLog.work_date.between(date_from, date_to))
    if mine or not actor.has("jobwork.view"):
        stmt = stmt.where(JobLog.employee_id == require_me(get_scope(db, actor)).id)
    elif employee_id:
        stmt = stmt.where(JobLog.employee_id == employee_id)
    if dc_id:
        stmt = stmt.where(JobLog.dc_line_id.in_(select(InwardDCLine.id).where(InwardDCLine.dc_id == dc_id)))
    rows = db.execute(stmt.order_by(JobLog.work_date.desc(), JobLog.created_at.desc()).limit(2000)).unique().scalars().all()
    ins = _checked_in(db, [r.employee_id for r in rows], date_from, date_to)
    return [log_out(r, (r.employee_id, r.work_date) in ins) for r in rows]


def output_report(db: Session, *, date_from: date, date_to: date) -> dict[str, Any]:
    """Jobs finished per worker per DC per day, with a flag where the worker had no check-in that day."""
    rows = db.execute(select(JobLog).where(JobLog.work_date.between(date_from, date_to))).unique().scalars().all()
    ins = _checked_in(db, [r.employee_id for r in rows], date_from, date_to)
    workers: dict[uuid.UUID, dict[str, Any]] = {}
    grid: dict[tuple, dict[str, Any]] = {}
    for r in rows:
        w = workers.setdefault(r.employee_id, {"employee": {"id": r.employee.id, "employee_code": r.employee.employee_code,
                                                            "full_name": r.employee.full_name},
                                               "done": 0, "scrap": 0, "days": set(), "unchecked_days": set()})
        w["done"] += r.qty_done
        w["scrap"] += r.qty_scrap
        w["days"].add(r.work_date)
        if (r.employee_id, r.work_date) not in ins:
            w["unchecked_days"].add(r.work_date)
        key = (r.work_date, r.employee_id, r.dc_line_id)
        g = grid.setdefault(key, {"work_date": r.work_date, "employee": w["employee"], "dc_id": r.line.dc_id,
                                  "dc_number": r.line.dc.dc_number, "customer_name": r.line.dc.customer.name,
                                  "product_name": r.line.product.name, "done": 0, "scrap": 0,
                                  "checked_in": (r.employee_id, r.work_date) in ins})
        g["done"] += r.qty_done
        g["scrap"] += r.qty_scrap
    by_worker = sorted(({**w, "days": len(w["days"]), "unchecked_days": sorted(w["unchecked_days"])} for w in workers.values()),
                       key=lambda w: -w["done"])
    detail = sorted(grid.values(), key=lambda g: (g["work_date"], g["employee"]["full_name"], g["dc_number"]), reverse=True)
    return {"date_from": date_from, "date_to": date_to, "total_done": sum(w["done"] for w in by_worker),
            "total_scrap": sum(w["scrap"] for w in by_worker), "by_worker": by_worker, "rows": detail}


# ------------------------------------------------------------------ dispatch
def create_challan(db: Session, actor: Actor, data: s.ChallanIn) -> OutwardChallan:
    customer = get(db, JobCustomer, data.customer_id, "Customer")
    lines = _lock_lines(db, [x.dc_line_id for x in data.lines])
    by_id = {ln.id: ln for ln in lines}
    ch_date = data.challan_date or today(db)
    if ch_date > today(db):
        raise ValidationFailed("Challan date cannot be in the future")
    problems: list[str] = []
    for x in data.lines:
        ln = by_id[x.dc_line_id]
        if ln.dc.customer_id != customer.id:
            problems.append(f"{_label(ln)} belongs to {ln.dc.customer.name}")
            continue
        if x.qty_ok > ln.ready:
            problems.append(f"{_label(ln)}: only {ln.ready} finished jobs are ready to dispatch (asked {x.qty_ok})")
        if x.qty_returned > ln.to_make:
            problems.append(f"{_label(ln)}: only {ln.to_make} pieces are still unworked (asked to return {x.qty_returned})")
    if problems:
        raise BusinessRuleViolation("; ".join(problems), code="dispatch_exceeds_balance", details={"problems": problems})
    ch = OutwardChallan(number=next_number(db, "outward_challan"), customer_id=customer.id, customer=customer, challan_date=ch_date,
                        vehicle_no=data.vehicle_no, notes=data.notes, created_by=actor.user_id)
    for x in data.lines:
        ln = by_id[x.dc_line_id]
        ln.dispatched += x.qty_ok
        ln.returned += x.qty_returned
        ch.lines.append(OutwardLine(dc_line_id=ln.id, line=ln, qty_ok=x.qty_ok, qty_returned=x.qty_returned,
                                    return_reason=x.return_reason if x.qty_returned else None))
    db.add(ch)
    db.flush()
    _refresh(db, [ln.dc for ln in lines])
    audit(db, actor, "jobwork.challan.create", "jw_outward_challan", ch.id, {"number": ch.number, **data.model_dump()})
    return ch


def cancel_challan(db: Session, actor: Actor, challan_id: uuid.UUID, reason: str) -> OutwardChallan:
    ch = db.execute(select(OutwardChallan).where(OutwardChallan.id == challan_id).with_for_update(of=OutwardChallan)
                    ).unique().scalar_one_or_none()
    if ch is None:
        raise NotFound("Challan not found")
    if ch.status == ChallanStatus.CANCELLED:
        raise InvalidState("This challan is already cancelled")
    lines = {ln.id: ln for ln in _lock_lines(db, [ol.dc_line_id for ol in ch.lines])}
    for ol in ch.lines:
        ln = lines[ol.dc_line_id]
        ln.dispatched -= ol.qty_ok
        ln.returned -= ol.qty_returned
    ch.status, ch.cancelled_at, ch.cancel_reason = ChallanStatus.CANCELLED, utcnow(), reason
    db.flush()
    _refresh(db, [ln.dc for ln in lines.values()])
    audit(db, actor, "jobwork.challan.cancel", "jw_outward_challan", ch.id, {"number": ch.number, "reason": reason})
    return ch


def list_challans(db: Session, *, customer_id: uuid.UUID | None = None, dc_id: uuid.UUID | None = None, q: str | None = None,
                  page: int = 1, page_size: int = 50) -> dict[str, Any]:
    stmt = select(OutwardChallan)
    if customer_id:
        stmt = stmt.where(OutwardChallan.customer_id == customer_id)
    if dc_id:
        stmt = stmt.where(OutwardChallan.id.in_(select(OutwardLine.challan_id).join(InwardDCLine).where(InwardDCLine.dc_id == dc_id)))
    if q:
        like = f"%{q.strip().lower()}%"
        stmt = stmt.where(or_(func.lower(OutwardChallan.number).like(like), OutwardChallan.id.in_(
            select(OutwardLine.challan_id).join(InwardDCLine).join(InwardDC).where(func.lower(InwardDC.dc_number).like(like)))))
    total = db.execute(select(func.count()).select_from(stmt.subquery())).scalar_one()
    rows = db.execute(stmt.order_by(OutwardChallan.challan_date.desc(), OutwardChallan.number.desc())
                      .limit(page_size).offset((page - 1) * page_size)).unique().scalars().all()
    return {"items": [challan_out(c) for c in rows], "total": total, "page": page, "page_size": page_size}


# ------------------------------------------------------------------ owner dashboard & employee home
def dashboard(db: Session) -> dict[str, Any]:
    t = today(db)
    open_dcs = db.execute(select(InwardDC).where(InwardDC.status == DcStatus.OPEN)
                          .order_by(InwardDC.received_on, InwardDC.dc_number)).unique().scalars().all()
    lines = [ln for d in open_dcs for ln in d.lines]
    oldest = open_dcs[0] if open_dcs else None
    logs = db.execute(select(JobLog).where(JobLog.work_date == t)).unique().scalars().all()
    ins = _checked_in(db, [lg.employee_id for lg in logs], t, t)
    by_worker: dict[uuid.UUID, dict[str, Any]] = {}
    for lg in logs:
        w = by_worker.setdefault(lg.employee_id, {"employee": {"id": lg.employee.id, "employee_code": lg.employee.employee_code,
                                                               "full_name": lg.employee.full_name},
                                                  "done": 0, "scrap": 0, "dcs": set(), "checked_in": (lg.employee_id, t) in ins})
        w["done"] += lg.qty_done
        w["scrap"] += lg.qty_scrap
        w["dcs"].add(lg.line.dc.dc_number)
    A = ShiftAssignment
    scheduled = db.execute(select(func.count(func.distinct(A.employee_id))).join(Shift, Shift.id == A.shift_id).where(
        Shift.shift_date == t, Shift.status == ShiftStatus.SCHEDULED, A.status == AssignmentStatus.ASSIGNED)).scalar_one()
    recs = db.execute(select(AttendanceRecord).where(AttendanceRecord.work_date == t)).unique().scalars().all()
    checked = {r.employee_id for r in recs if r.check_in_at}
    flagged = sum(1 for r in recs if r.flags)
    recent = db.execute(select(OutwardChallan).where(OutwardChallan.status == ChallanStatus.ISSUED)
                        .order_by(OutwardChallan.created_at.desc()).limit(5)).unique().scalars().all()
    return {
        "date": t,
        "open_dcs": len(open_dcs),
        "jobs_to_make": sum(ln.to_make for ln in lines),
        "ready_to_dispatch": sum(ln.ready for ln in lines),
        "oldest_open": ({"id": oldest.id, "dc_number": oldest.dc_number, "customer_name": oldest.customer.name,
                         "days": (t - oldest.received_on).days} if oldest else None),
        "today": {"done": sum(lg.qty_done for lg in logs), "scrap": sum(lg.qty_scrap for lg in logs),
                  "by_worker": sorted(({**w, "dcs": sorted(w["dcs"])} for w in by_worker.values()), key=lambda w: -w["done"]),
                  "logged_without_check_in": sum(1 for w in by_worker.values() if not w["checked_in"])},
        "attendance": {"scheduled": scheduled, "checked_in": len(checked), "flagged": flagged},
        "dcs": [dc_out(db, d) for d in open_dcs[:12]],
        "recent_challans": [{"id": c.id, "number": c.number, "challan_date": c.challan_date, "customer_name": c.customer.name,
                             "total_ok": sum(ol.qty_ok for ol in c.lines), "dc_numbers": sorted({ol.line.dc.dc_number for ol in c.lines})}
                            for c in recent],
    }


def my_work(db: Session, actor: Actor) -> dict[str, Any]:
    me = require_me(get_scope(db, actor))
    t = today(db)
    week0 = t - timedelta(days=6)
    rows = db.execute(select(JobLog).where(JobLog.employee_id == me.id, JobLog.work_date.between(week0, t))
                      .order_by(JobLog.created_at.desc())).unique().scalars().all()
    per_day: dict[date, int] = defaultdict(int)
    for r in rows:
        per_day[r.work_date] += r.qty_done
    ins = _checked_in(db, [me.id], t, t)
    return {"date": t, "employee": {"id": me.id, "employee_code": me.employee_code, "full_name": me.full_name},
            "checked_in_today": (me.id, t) in ins,
            "today": [log_out(r) for r in rows if r.work_date == t],
            "today_done": per_day.get(t, 0),
            "week": [{"date": week0 + timedelta(days=i), "done": per_day.get(week0 + timedelta(days=i), 0)} for i in range(7)],
            "week_done": sum(per_day.values()),
            "open_lines": open_lines(db)}
