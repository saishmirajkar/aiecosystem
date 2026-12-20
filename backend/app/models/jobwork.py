"""Job-work models (Yantirka Hydraulics): customer material in on the customer's DC, jobs out against the same DC.

Counting rule per DC line, in jobs:  expected = finished(not yet dispatched) + dispatched + scrapped + returned + to make.
The running counters live on the line row and are only changed under a row lock; CHECK constraints make it impossible
to log more work than was received or dispatch more than was finished, whatever the application does.
"""
from __future__ import annotations

import enum
import uuid
from datetime import date, datetime
from decimal import Decimal

from sqlalchemy import Boolean, CheckConstraint, Date, DateTime, ForeignKey, Integer, Numeric, String, Text, UniqueConstraint
from sqlalchemy.dialects.postgresql import UUID
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.core.database import Authored, Base, Qty, Timestamps, UUIDPk
from app.models.master import str_enum
from app.models.workforce import Employee


class DcStatus(str, enum.Enum):
    OPEN = "open"
    CLOSED = "closed"


class LogSource(str, enum.Enum):
    SELF = "self"
    SUPERVISOR = "supervisor"


class ChallanStatus(str, enum.Enum):
    ISSUED = "issued"
    CANCELLED = "cancelled"


class JobCustomer(UUIDPk, Timestamps, Authored, Base):
    __tablename__ = "jw_customers"
    code: Mapped[str] = mapped_column(String(30), unique=True)
    name: Mapped[str] = mapped_column(String(200))
    gstin: Mapped[str | None] = mapped_column(String(20))
    address: Mapped[str | None] = mapped_column(Text)
    contact_name: Mapped[str | None] = mapped_column(String(150))
    phone: Mapped[str | None] = mapped_column(String(50))
    is_active: Mapped[bool] = mapped_column(Boolean, default=True)


class JobProduct(UUIDPk, Timestamps, Authored, Base):
    """The final product made from the customer's raw material, e.g. "Hydraulic cylinder rod 40 mm"."""
    __tablename__ = "jw_products"
    __table_args__ = (CheckConstraint("jobs_per_unit > 0", name="jobs_per_unit_positive"),
                      CheckConstraint("target_jobs_per_hour IS NULL OR target_jobs_per_hour > 0", name="target_positive"))
    code: Mapped[str] = mapped_column(String(30), unique=True)
    name: Mapped[str] = mapped_column(String(200))
    customer_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), ForeignKey("jw_customers.id"))
    raw_material: Mapped[str | None] = mapped_column(String(200))
    unit: Mapped[str] = mapped_column(String(20), default="PCS")
    jobs_per_unit: Mapped[Decimal] = mapped_column(Numeric(12, 4), default=Decimal("1"))
    drawing_no: Mapped[str | None] = mapped_column(String(100))
    # default jobs per hour, copied onto new DC lines of this product; set by the super admin
    target_jobs_per_hour: Mapped[Decimal | None] = mapped_column(Numeric(10, 2))
    is_active: Mapped[bool] = mapped_column(Boolean, default=True)
    customer: Mapped[JobCustomer | None] = relationship(lazy="joined")


class InwardDC(UUIDPk, Timestamps, Authored, Base):
    """One customer delivery challan. The DC number is the customer's, typed exactly as printed."""
    __tablename__ = "jw_inward_dcs"
    __table_args__ = (UniqueConstraint("customer_id", "dc_number", name="uq_jw_inward_dcs_customer_dc"),)
    customer_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("jw_customers.id"), index=True)
    dc_number: Mapped[str] = mapped_column(String(50))
    dc_date: Mapped[date | None] = mapped_column(Date)
    received_on: Mapped[date] = mapped_column(Date, index=True)
    vehicle_no: Mapped[str | None] = mapped_column(String(30))
    notes: Mapped[str | None] = mapped_column(Text)
    status: Mapped[DcStatus] = mapped_column(str_enum(DcStatus, "jw_dc_status"), default=DcStatus.OPEN, index=True)
    closed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    customer: Mapped[JobCustomer] = relationship(lazy="joined")
    lines: Mapped[list["InwardDCLine"]] = relationship(lazy="selectin", back_populates="dc", order_by="InwardDCLine.line_no",
                                                        cascade="all, delete-orphan")


class InwardDCLine(UUIDPk, Timestamps, Base):
    __tablename__ = "jw_inward_dc_lines"
    __table_args__ = (
        UniqueConstraint("dc_id", "line_no", name="uq_jw_inward_dc_lines_dc_line"),
        CheckConstraint("qty_received > 0", name="qty_received_positive"),
        CheckConstraint("jobs_expected > 0", name="jobs_expected_positive"),
        CheckConstraint("finished >= 0 AND scrapped >= 0 AND dispatched >= 0 AND returned >= 0", name="counters_non_negative"),
        CheckConstraint("target_jobs_per_hour IS NULL OR target_jobs_per_hour > 0", name="target_positive"),
        CheckConstraint("finished + scrapped + returned <= jobs_expected", name="not_more_than_received"),
        CheckConstraint("dispatched <= finished", name="dispatch_not_more_than_finished"),
    )
    dc_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("jw_inward_dcs.id", ondelete="CASCADE"), index=True)
    line_no: Mapped[int] = mapped_column(Integer)
    product_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("jw_products.id"), index=True)
    raw_material: Mapped[str | None] = mapped_column(String(200))
    qty_received: Mapped[Decimal] = mapped_column(Qty)
    unit: Mapped[str] = mapped_column(String(20), default="PCS")
    jobs_expected: Mapped[int] = mapped_column(Integer)
    finished: Mapped[int] = mapped_column(Integer, default=0)     # jobs finished (OK), including those already dispatched
    scrapped: Mapped[int] = mapped_column(Integer, default=0)     # spoiled during work
    dispatched: Mapped[int] = mapped_column(Integer, default=0)   # finished jobs sent back on our challans
    returned: Mapped[int] = mapped_column(Integer, default=0)     # unworked / rejected pieces sent back
    target_jobs_per_hour: Mapped[Decimal | None] = mapped_column(Numeric(10, 2))  # set by the super admin; drives efficiency
    dc: Mapped[InwardDC] = relationship(back_populates="lines", lazy="joined")
    product: Mapped[JobProduct] = relationship(lazy="joined")

    @property
    def to_make(self) -> int:
        return self.jobs_expected - self.finished - self.scrapped - self.returned

    @property
    def ready(self) -> int:
        return self.finished - self.dispatched

    @property
    def is_balanced(self) -> bool:
        return self.to_make == 0 and self.ready == 0


class JobLog(UUIDPk, Timestamps, Base):
    """Jobs one worker finished (and spoiled) on one DC line on one day. Several entries per day are fine."""
    __tablename__ = "jw_job_logs"
    __table_args__ = (
        CheckConstraint("qty_done >= 0 AND qty_scrap >= 0 AND qty_done + qty_scrap > 0", name="quantities_valid"),
    )
    dc_line_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("jw_inward_dc_lines.id"), index=True)
    employee_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("employees.id"), index=True)
    work_date: Mapped[date] = mapped_column(Date, index=True)
    qty_done: Mapped[int] = mapped_column(Integer, default=0)
    qty_scrap: Mapped[int] = mapped_column(Integer, default=0)
    scrap_reason: Mapped[str | None] = mapped_column(String(300))
    notes: Mapped[str | None] = mapped_column(Text)
    source: Mapped[LogSource] = mapped_column(str_enum(LogSource, "jw_log_source"))
    logged_by: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), ForeignKey("users.id"))
    line: Mapped[InwardDCLine] = relationship(lazy="joined")
    employee: Mapped[Employee] = relationship(lazy="joined")


class OutwardChallan(UUIDPk, Timestamps, Authored, Base):
    """Our own delivery challan for finished jobs going back, quoting the customer's DC numbers."""
    __tablename__ = "jw_outward_challans"
    number: Mapped[str] = mapped_column(String(40), unique=True)
    customer_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("jw_customers.id"), index=True)
    challan_date: Mapped[date] = mapped_column(Date, index=True)
    vehicle_no: Mapped[str | None] = mapped_column(String(30))
    notes: Mapped[str | None] = mapped_column(Text)
    status: Mapped[ChallanStatus] = mapped_column(str_enum(ChallanStatus, "jw_challan_status"), default=ChallanStatus.ISSUED)
    cancelled_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    cancel_reason: Mapped[str | None] = mapped_column(Text)
    customer: Mapped[JobCustomer] = relationship(lazy="joined")
    lines: Mapped[list["OutwardLine"]] = relationship(lazy="selectin", back_populates="challan", cascade="all, delete-orphan")


class OutwardLine(UUIDPk, Base):
    __tablename__ = "jw_outward_lines"
    __table_args__ = (
        CheckConstraint("qty_ok >= 0 AND qty_returned >= 0 AND qty_ok + qty_returned > 0", name="quantities_valid"),
        UniqueConstraint("challan_id", "dc_line_id", name="uq_jw_outward_lines_challan_line"),
    )
    challan_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("jw_outward_challans.id", ondelete="CASCADE"), index=True)
    dc_line_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("jw_inward_dc_lines.id"), index=True)
    qty_ok: Mapped[int] = mapped_column(Integer, default=0)          # finished jobs
    qty_returned: Mapped[int] = mapped_column(Integer, default=0)    # unworked / rejected pieces sent back
    return_reason: Mapped[str | None] = mapped_column(String(300))
    challan: Mapped[OutwardChallan] = relationship(back_populates="lines", lazy="joined")
    line: Mapped[InwardDCLine] = relationship(lazy="joined")
