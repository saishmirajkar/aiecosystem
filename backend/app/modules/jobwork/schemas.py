"""Job-work request contracts (responses are plain dicts built by the service)."""
from __future__ import annotations

import uuid
from datetime import date
from decimal import Decimal

from pydantic import Field, model_validator

from app.core.common import InputSchema

Code = Field(min_length=1, max_length=30, pattern=r"^[A-Za-z0-9][A-Za-z0-9._/-]*$")
Count = Field(0, ge=0, le=1_000_000)


class CustomerIn(InputSchema):
    code: str = Code
    name: str = Field(min_length=1, max_length=200)
    gstin: str | None = Field(None, max_length=20)
    address: str | None = Field(None, max_length=1000)
    contact_name: str | None = Field(None, max_length=150)
    phone: str | None = Field(None, max_length=50)


class CustomerUpdate(InputSchema):
    name: str | None = Field(None, min_length=1, max_length=200)
    gstin: str | None = Field(None, max_length=20)
    address: str | None = Field(None, max_length=1000)
    contact_name: str | None = Field(None, max_length=150)
    phone: str | None = Field(None, max_length=50)
    is_active: bool | None = None


class JobProductIn(InputSchema):
    code: str = Code
    name: str = Field(min_length=1, max_length=200)
    customer_id: uuid.UUID | None = None
    raw_material: str | None = Field(None, max_length=200)
    unit: str = Field("PCS", min_length=1, max_length=20)
    jobs_per_unit: Decimal = Field(Decimal("1"), gt=0, le=100000, max_digits=12, decimal_places=4)
    drawing_no: str | None = Field(None, max_length=100)
    target_jobs_per_hour: Decimal | None = Field(None, gt=0, le=100_000, max_digits=10, decimal_places=2)  # needs jobwork.targets


class JobProductUpdate(InputSchema):
    name: str | None = Field(None, min_length=1, max_length=200)
    customer_id: uuid.UUID | None = None
    raw_material: str | None = Field(None, max_length=200)
    unit: str | None = Field(None, min_length=1, max_length=20)
    jobs_per_unit: Decimal | None = Field(None, gt=0, le=100000, max_digits=12, decimal_places=4)
    drawing_no: str | None = Field(None, max_length=100)
    is_active: bool | None = None
    target_jobs_per_hour: Decimal | None = Field(None, gt=0, le=100_000, max_digits=10, decimal_places=2)  # needs jobwork.targets
    # also put the new target on lines of open DCs of this product that have no target yet
    apply_target_to_open_dcs: bool = False


class DcLineIn(InputSchema):
    product_id: uuid.UUID
    qty_received: Decimal = Field(gt=0, le=10_000_000, max_digits=18, decimal_places=4)
    jobs_expected: int | None = Field(None, gt=0, le=10_000_000)  # default: qty × the product's jobs per unit
    raw_material: str | None = Field(None, max_length=200)
    target_jobs_per_hour: Decimal | None = Field(None, gt=0, le=100_000, max_digits=10, decimal_places=2)  # needs jobwork.targets


class DcIn(InputSchema):
    customer_id: uuid.UUID
    dc_number: str = Field(min_length=1, max_length=50)
    dc_date: date | None = None
    received_on: date | None = None
    vehicle_no: str | None = Field(None, max_length=30)
    notes: str | None = Field(None, max_length=2000)
    lines: list[DcLineIn] = Field(min_length=1, max_length=50)


class DcUpdate(InputSchema):
    dc_date: date | None = None
    vehicle_no: str | None = Field(None, max_length=30)
    notes: str | None = Field(None, max_length=2000)


class DcLineUpdate(InputSchema):
    """Correct a mistyped quantity. Cannot go below what has already been logged or sent back."""
    qty_received: Decimal = Field(gt=0, le=10_000_000, max_digits=18, decimal_places=4)
    jobs_expected: int | None = Field(None, gt=0, le=10_000_000)
    reason: str = Field(min_length=3, max_length=500)


class DcLineTargetIn(InputSchema):
    """How many jobs one worker should finish in an hour on this line. Empty clears it."""
    target_jobs_per_hour: Decimal | None = Field(None, gt=0, le=100_000, max_digits=10, decimal_places=2)


class LogIn(InputSchema):
    dc_line_id: uuid.UUID
    qty_done: int = Count
    qty_scrap: int = Count
    scrap_reason: str | None = Field(None, max_length=300)
    notes: str | None = Field(None, max_length=1000)
    employee_id: uuid.UUID | None = None  # supervisors log for someone else
    work_date: date | None = None         # supervisors may log for an earlier day

    @model_validator(mode="after")
    def _check(self) -> "LogIn":
        if self.qty_done + self.qty_scrap <= 0:
            raise ValueError("Enter the number of jobs finished (or spoiled)")
        if self.qty_scrap and not self.scrap_reason:
            raise ValueError("Give a reason for spoiled jobs")
        return self


class LogUpdate(InputSchema):
    qty_done: int = Count
    qty_scrap: int = Count
    scrap_reason: str | None = Field(None, max_length=300)
    reason: str = Field(min_length=3, max_length=500)

    @model_validator(mode="after")
    def _check(self) -> "LogUpdate":
        if self.qty_done + self.qty_scrap <= 0:
            raise ValueError("Use delete to remove an entry")
        if self.qty_scrap and not self.scrap_reason:
            raise ValueError("Give a reason for spoiled jobs")
        return self


class ChallanLineIn(InputSchema):
    dc_line_id: uuid.UUID
    qty_ok: int = Count
    qty_returned: int = Count
    return_reason: str | None = Field(None, max_length=300)

    @model_validator(mode="after")
    def _check(self) -> "ChallanLineIn":
        if self.qty_ok + self.qty_returned <= 0:
            raise ValueError("Each line needs finished jobs or returned pieces")
        if self.qty_returned and not self.return_reason:
            raise ValueError("Give a reason for pieces returned without work")
        return self


class ChallanIn(InputSchema):
    customer_id: uuid.UUID
    challan_date: date | None = None
    vehicle_no: str | None = Field(None, max_length=30)
    notes: str | None = Field(None, max_length=2000)
    lines: list[ChallanLineIn] = Field(min_length=1, max_length=100)

    @model_validator(mode="after")
    def _unique(self) -> "ChallanIn":
        ids = [ln.dc_line_id for ln in self.lines]
        if len(ids) != len(set(ids)):
            raise ValueError("A DC line appears twice on the challan")
        return self


class ReasonIn(InputSchema):
    reason: str = Field(min_length=3, max_length=500)
