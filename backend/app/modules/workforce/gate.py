"""Phone check-in inside the factory area, confirmed with a one-time code sent by email.

Flow: the employee taps Check in → the phone's location is checked once against the factory point and radius →
only if inside, a 6-digit code is emailed → the employee types it on the same phone → attendance is saved.

What is stored: the distance from the factory point, the accuracy the phone reported, a hash of the browser's device id,
and flags for the supervisor. Coordinates are never stored. Only a keyed hash of each code is kept.
"""
from __future__ import annotations

import hashlib
import hmac
import logging
import math
import secrets
import uuid
from datetime import timedelta
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.common import audit
from app.core.config import get_settings
from app.core.database import utcnow
from app.core.deps import Actor
from app.core.errors import InvalidState, NotFound, PermissionDenied, RateLimited, ValidationFailed
from app.models import AttendanceCheckCode, AttendanceRecord, AttendanceSource, Employee, WorkLocation
from app.modules.workforce import schemas as s
from app.modules.workforce.core import Scope, company_tz, hm, require_me, workforce_policy
from app.modules.workforce.notify import EMAIL, explain_smtp_error

log = logging.getLogger("above.attendance")

CODE_TTL = timedelta(minutes=10)
RESEND_AFTER = timedelta(seconds=60)
MAX_CODES_PER_HOUR = 5
MAX_ATTEMPTS = 5
WEAK_ACCURACY_M = 100  # a reading less precise than this is accepted but flagged


# ------------------------------------------------------------------ helpers
def factory_area(db: Session, emp: Employee) -> WorkLocation | None:
    """The area this employee checks in at: their own work location if it has the check on, else the only one that does."""
    def usable(loc: WorkLocation | None) -> bool:
        return bool(loc and loc.is_active and loc.location_check and loc.latitude is not None and loc.longitude is not None)
    if usable(emp.location):
        return emp.location
    rows = db.execute(select(WorkLocation).where(WorkLocation.is_active.is_(True), WorkLocation.location_check.is_(True),
                                                 WorkLocation.latitude.is_not(None), WorkLocation.longitude.is_not(None))
                      .order_by(WorkLocation.code)).scalars().all()
    return rows[0] if rows else None


def distance_m(lat1: float, lng1: float, lat2: float, lng2: float) -> int:
    r = 6_371_000
    p1, p2 = math.radians(lat1), math.radians(lat2)
    dp, dl = p2 - p1, math.radians(lng2 - lng1)
    a = math.sin(dp / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dl / 2) ** 2
    return round(2 * r * math.asin(math.sqrt(a)))


def _keyed(value: str) -> str:
    return hmac.new(get_settings().secret_key.encode(), value.encode(), hashlib.sha256).hexdigest()


def device_hash(device_id: str) -> str:
    return _keyed(f"device:{device_id}")


def _code_hash(challenge_id: uuid.UUID, code: str) -> str:
    return _keyed(f"code:{challenge_id}:{code}")


def mask_email(addr: str) -> str:
    name, _, domain = addr.partition("@")
    shown = name[:2] if len(name) > 2 else name[:1]
    return f"{shown}{'•' * max(2, len(name) - len(shown))}@{domain}"


def _email_for(emp: Employee) -> str | None:
    for addr in (emp.email, emp.user.email if emp.user else None):
        if addr and "@" in addr and not addr.lower().endswith(".invalid"):
            return addr
    return None


def email_channel() -> str:
    s_ = get_settings()
    if s_.mail_backend == "smtp" and s_.smtp_host:
        return "smtp"
    if s_.mail_backend == "console" and s_.environment != "production":
        return "console"
    return "none"


def check_location(db: Session, emp: Employee, data: s.PhoneLocation, *, action: str) -> tuple[WorkLocation, int, list[str]] | None:
    """None when this employee has no factory-area check. Raises when the phone is outside the area."""
    area = factory_area(db, emp)
    if area is None:
        return None
    if data.latitude is None or data.longitude is None:
        raise ValidationFailed(f"Turn on location to {action}. It is checked once, only now.", code="location_required")
    if not data.device_id:
        raise ValidationFailed("This phone did not send its device id; reload the page and try again", code="device_required")
    d = distance_m(float(area.latitude), float(area.longitude), data.latitude, data.longitude)
    if d > area.radius_m:
        raise PermissionDenied(f"You are about {d} m from {area.name}. You can {action} only within {area.radius_m} m.",
                               code="outside_factory_area", details={"distance_m": d, "radius_m": area.radius_m})
    flags = [] if data.accuracy_m is not None and data.accuracy_m <= WEAK_ACCURACY_M else ["weak_location"]
    return area, d, flags


def _shared_device_flag(db: Session, emp: Employee, dev: str, work_date) -> list[str]:
    other = db.execute(select(AttendanceRecord.id).where(AttendanceRecord.device_hash == dev, AttendanceRecord.work_date == work_date,
                                                         AttendanceRecord.employee_id != emp.id).limit(1)).first()
    return ["shared_device"] if other else []


# ------------------------------------------------------------------ status for the phone screen
def status(db: Session, scope: Scope) -> dict[str, Any]:
    emp = require_me(scope)
    area = factory_area(db, emp)
    addr = _email_for(emp)
    return {"location_check": area is not None, "location_name": area.name if area else None,
            "radius_m": area.radius_m if area else None, "email": mask_email(addr) if addr else None,
            "email_channel": email_channel(), "self_check_in": workforce_policy(db, emp.department_id).allow_self_check_in}


# ------------------------------------------------------------------ step 1: location → emailed code
def start(db: Session, actor: Actor, scope: Scope, data: s.CheckIn) -> dict[str, Any]:
    from app.modules.workforce.attendance import check_in_target
    if data.employee_id and not scope.is_self(data.employee_id):
        raise ValidationFailed("Supervisors record attendance for others with the normal check-in")
    emp = require_me(scope)
    actor.require("workforce.self")
    if not workforce_policy(db, emp.department_id).allow_self_check_in:
        raise PermissionDenied("Self check-in is switched off for your department; your supervisor records attendance",
                               code="self_check_in_disabled")
    now = utcnow()
    a = check_in_target(db, emp, data.assignment_id, now)
    verdict = check_location(db, emp, data, action="check in")
    if verdict is None:
        raise InvalidState("The factory-area check is not set up; use the normal check-in", code="location_check_off")
    area, dist, flags = verdict
    addr = _email_for(emp)
    if addr is None:
        raise InvalidState("There is no email address on your record. Ask your supervisor to mark you present.", code="no_email")
    channel = email_channel()
    if channel == "none":
        raise InvalidState("Email is not set up for this factory yet. Ask your supervisor to mark you present.",
                           code="email_not_configured")
    # One at a time per employee, so the rate limits below cannot be raced.
    db.execute(select(Employee.id).where(Employee.id == emp.id).with_for_update())
    recent = db.execute(select(AttendanceCheckCode).where(AttendanceCheckCode.employee_id == emp.id,
                                                          AttendanceCheckCode.created_at > now - timedelta(hours=1))
                        .order_by(AttendanceCheckCode.created_at.desc())).scalars().all()
    if len(recent) >= MAX_CODES_PER_HOUR:
        raise RateLimited("Too many codes asked for in the last hour. Ask your supervisor to mark you present.")
    if recent and recent[0].consumed_at is None and now - recent[0].created_at < RESEND_AFTER:
        wait = int((RESEND_AFTER - (now - recent[0].created_at)).total_seconds()) + 1
        raise RateLimited(f"A code was just sent. Wait {wait} seconds before asking for a new one.", details={"retry_after": wait})
    for old in recent:  # only the newest code works
        if old.consumed_at is None and old.expires_at > now:
            old.expires_at = now
    code = f"{secrets.randbelow(1_000_000):06d}"
    row = AttendanceCheckCode(id=uuid.uuid4(), employee_id=emp.id, assignment_id=a.id, device_hash=device_hash(data.device_id),
                              distance_m=dist, accuracy_m=round(data.accuracy_m) if data.accuracy_m is not None else None,
                              flags=flags, sent_to=addr, delivery=channel, expires_at=now + CODE_TTL, created_at=now)
    row.code_hash = _code_hash(row.id, code)
    db.add(row)
    db.flush()
    tz = company_tz(db)
    subject = f"Your check-in code: {code}"
    body = (f"Hello {emp.first_name},\n\nYour check-in code is {code}.\n\nIt works once, until {hm(row.expires_at, tz)}, "
            f"on the phone that asked for it.\nIf you did not ask for this code, tell your supervisor.\n")
    send_code(channel, addr, subject, body)
    audit(db, actor, "workforce.attendance.code_sent", "attendance_check_code", row.id,
          {"distance_m": dist, "flags": flags, "assignment_id": a.id, "delivery": channel})
    out = {"challenge_id": row.id, "sent_to": mask_email(addr), "expires_at": row.expires_at, "distance_m": dist,
           "radius_m": area.radius_m, "location_name": area.name, "flags": flags, "delivery": channel,
           "resend_after_seconds": int(RESEND_AFTER.total_seconds())}
    if channel == "console":
        # Test and demo systems without email: show the code so the flow can be tried. email_channel() never
        # returns "console" in production, so a real installation never reveals a code here.
        out["dev_code"] = code
    return out


def send_code(channel: str, to: str, subject: str, body: str) -> None:
    """Sent straight away (not through the retrying queue): a code that arrives in ten minutes is useless."""
    if channel == "smtp":
        try:
            EMAIL.send(to, subject, body)
        except Exception as exc:  # SMTP / network failure: tell the employee now, nothing is saved
            log.warning("check-in code email failed: %s", explain_smtp_error(exc))
            raise InvalidState("The code email could not be sent. Try again, or ask your supervisor to mark you present.",
                               code="email_failed") from None
    else:  # development console backend: the code is written to the server log only
        log.info("CHECK-IN CODE (console email, not sent) to=%s subject=%s", to, subject)


# ------------------------------------------------------------------ step 2: code → attendance
def verify(db: Session, actor: Actor, scope: Scope, data: s.CodeVerify) -> tuple[AttendanceRecord | None, str | None]:
    """Returns (record, None) on success, or (None, error message) after recording a wrong attempt.

    A wrong attempt must be saved even though the request fails, so the caller commits before raising.
    """
    from app.modules.workforce.attendance import save_check_in
    emp = require_me(scope)
    actor.require("workforce.self")
    row = db.execute(select(AttendanceCheckCode).where(AttendanceCheckCode.id == data.challenge_id).with_for_update()).scalar_one_or_none()
    if row is None or row.employee_id != emp.id:
        raise NotFound("Code request not found. Ask for a new code.")
    now = utcnow()
    if row.consumed_at is not None:
        raise InvalidState("This code was already used", code="code_used")
    if row.expires_at <= now:
        raise InvalidState("This code has expired. Ask for a new one.", code="code_expired")
    if row.attempts >= MAX_ATTEMPTS:
        raise InvalidState("Too many wrong tries. Ask for a new code.", code="code_locked")
    if not hmac.compare_digest(row.device_hash, device_hash(data.device_id)):
        raise PermissionDenied("Enter the code on the same phone that asked for it", code="other_device")
    if not hmac.compare_digest(row.code_hash, _code_hash(row.id, data.code)):
        row.attempts += 1
        left = MAX_ATTEMPTS - row.attempts
        return None, ("Wrong code. " + (f"{left} tries left." if left else "No tries left; ask for a new code."))
    row.consumed_at = now
    flags = list(row.flags) + _shared_device_flag(db, emp, row.device_hash, _assignment_date(db, row.assignment_id))
    r = save_check_in(db, actor, emp, row.assignment_id, AttendanceSource.SELF)
    r.check_in_distance_m, r.check_in_accuracy_m, r.device_hash, r.code_verified = row.distance_m, row.accuracy_m, row.device_hash, True
    r.flags = sorted(set(r.flags or []) | set(flags))
    db.flush()
    audit(db, actor, "workforce.attendance.check_in", "attendance_record", r.id,
          {"source": "self", "verified": "location+email_code", "distance_m": row.distance_m, "flags": r.flags})
    return r, None


def _assignment_date(db: Session, assignment_id: uuid.UUID):
    from app.models import ShiftAssignment
    a = db.get(ShiftAssignment, assignment_id)
    return a.shift.shift_date if a else None
