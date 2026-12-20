"""Job-work REST API (under /api/v1/jobwork)."""
from __future__ import annotations

import uuid
from datetime import date, timedelta

from fastapi import APIRouter, Depends, Request
from fastapi.responses import JSONResponse, Response
from sqlalchemy import select

from app.core.common import jsonable
from app.core.deps import DB, Actor, require_any_permission, require_permission
from app.core.errors import ValidationFailed
from app.core.idempotency import run_idempotent
from app.models import JobCustomer, JobProduct
from app.modules.jobwork import schemas as s
from app.modules.jobwork import service as svc

router = APIRouter(prefix="/jobwork", tags=["jobwork"])
VIEW = require_permission("jobwork.view")
INWARD = require_permission("jobwork.inward")
DISPATCH = require_permission("jobwork.dispatch")
LOGGER = require_any_permission("jobwork.log", "jobwork.log.manage")
ANY = require_any_permission("jobwork.view", "jobwork.log", "jobwork.log.manage")


def ok(db, payload):
    db.commit()
    return jsonable(payload)


def _range(db, date_from: date | None, date_to: date | None, default_days: int = 0) -> tuple[date, date]:
    d1 = date_to or svc.today(db)
    d0 = date_from or d1 - timedelta(days=default_days)
    if d0 > d1:
        raise ValidationFailed("date_from must be on or before date_to")
    if (d1 - d0).days > 366:
        raise ValidationFailed("Choose a range of at most one year")
    return d0, d1


# ------------------------------------------------------------------ dashboard & employee home
@router.get("/dashboard")
def dashboard(db: DB, actor: Actor = Depends(VIEW)) -> dict:
    return jsonable(svc.dashboard(db))


@router.get("/me")
def my_work(db: DB, actor: Actor = Depends(LOGGER)) -> dict:
    return jsonable(svc.my_work(db, actor))


# ------------------------------------------------------------------ customers & products
@router.get("/customers")
def customers(db: DB, actor: Actor = Depends(ANY), include_inactive: bool = False) -> list:
    stmt = select(JobCustomer).order_by(JobCustomer.name)
    if not include_inactive:
        stmt = stmt.where(JobCustomer.is_active.is_(True))
    return jsonable([svc.customer_out(c) for c in db.execute(stmt).scalars()])


@router.post("/customers", status_code=201)
def create_customer(data: s.CustomerIn, db: DB, actor: Actor = Depends(INWARD)) -> dict:
    return ok(db, svc.customer_out(svc.create_customer(db, actor, data)))


@router.patch("/customers/{customer_id}")
def update_customer(customer_id: uuid.UUID, data: s.CustomerUpdate, db: DB, actor: Actor = Depends(INWARD)) -> dict:
    return ok(db, svc.customer_out(svc.update_customer(db, actor, customer_id, data)))


@router.get("/products")
def products(db: DB, actor: Actor = Depends(ANY), customer_id: uuid.UUID | None = None, include_inactive: bool = False) -> list:
    stmt = select(JobProduct).order_by(JobProduct.name)
    if not include_inactive:
        stmt = stmt.where(JobProduct.is_active.is_(True))
    if customer_id:
        stmt = stmt.where((JobProduct.customer_id == customer_id) | JobProduct.customer_id.is_(None))
    return jsonable([svc.product_out(p) for p in db.execute(stmt).unique().scalars()])


@router.post("/products", status_code=201)
def create_product(data: s.JobProductIn, db: DB, actor: Actor = Depends(INWARD)) -> dict:
    return ok(db, svc.product_out(svc.create_product(db, actor, data)))


@router.patch("/products/{product_id}")
def update_product(product_id: uuid.UUID, data: s.JobProductUpdate, db: DB, actor: Actor = Depends(INWARD)) -> dict:
    p, applied = svc.update_product(db, actor, product_id, data)
    return ok(db, {**svc.product_out(p), "target_applied_to_open_dc_lines": applied})


# ------------------------------------------------------------------ inward DCs
@router.get("/dcs")
def list_dcs(db: DB, actor: Actor = Depends(VIEW), status: str | None = None, customer_id: uuid.UUID | None = None,
             q: str | None = None, page: int = 1, page_size: int = 50) -> dict:
    return jsonable(svc.list_dcs(db, status=status, customer_id=customer_id, q=q, page=max(page, 1),
                                 page_size=min(max(page_size, 1), 200)))


@router.post("/dcs", status_code=201)
def create_dc(request: Request, data: s.DcIn, db: DB, actor: Actor = Depends(INWARD)) -> JSONResponse:
    return run_idempotent(db, actor, request, data.model_dump(), lambda: svc.dc_out(db, svc.create_dc(db, actor, data)))


@router.get("/dcs/{dc_id}")
def get_dc(dc_id: uuid.UUID, db: DB, actor: Actor = Depends(VIEW)) -> dict:
    return jsonable(svc.dc_detail(db, dc_id))


@router.patch("/dcs/{dc_id}")
def update_dc(dc_id: uuid.UUID, data: s.DcUpdate, db: DB, actor: Actor = Depends(INWARD)) -> dict:
    dc = svc.update_dc(db, actor, dc_id, data)
    db.commit()
    return jsonable(svc.dc_detail(db, dc.id))


@router.delete("/dcs/{dc_id}", status_code=204, response_class=Response)
def delete_dc(dc_id: uuid.UUID, db: DB, actor: Actor = Depends(INWARD)) -> Response:
    svc.delete_dc(db, actor, dc_id)
    db.commit()
    return Response(status_code=204)


@router.patch("/dc-lines/{line_id}")
def correct_dc_line(line_id: uuid.UUID, data: s.DcLineUpdate, db: DB, actor: Actor = Depends(INWARD)) -> dict:
    dc = svc.update_dc_line(db, actor, line_id, data)
    db.commit()
    return jsonable(svc.dc_detail(db, dc.id))


@router.put("/dc-lines/{line_id}/target")
def set_line_target(line_id: uuid.UUID, data: s.DcLineTargetIn, db: DB, actor: Actor = Depends(require_permission("jobwork.targets"))) -> dict:
    dc = svc.set_line_target(db, actor, line_id, data)
    db.commit()
    return jsonable(svc.dc_detail(db, dc.id))


@router.get("/open-lines")
def open_lines(db: DB, actor: Actor = Depends(ANY), customer_id: uuid.UUID | None = None, for_dispatch: bool = False) -> list:
    return jsonable(svc.open_lines(db, customer_id, for_dispatch=for_dispatch))


# ------------------------------------------------------------------ daily job log
@router.get("/logs")
def list_logs(db: DB, actor: Actor = Depends(ANY), date_from: date | None = None, date_to: date | None = None,
              employee_id: uuid.UUID | None = None, dc_id: uuid.UUID | None = None, mine: bool = False) -> list:
    d0, d1 = _range(db, date_from, date_to)
    return jsonable(svc.list_logs(db, actor, date_from=d0, date_to=d1, employee_id=employee_id, dc_id=dc_id, mine=mine))


@router.post("/logs", status_code=201)
def create_log(request: Request, data: s.LogIn, db: DB, actor: Actor = Depends(LOGGER)) -> JSONResponse:
    return run_idempotent(db, actor, request, data.model_dump(), lambda: svc.log_out(svc.create_log(db, actor, data)))


@router.patch("/logs/{log_id}")
def update_log(log_id: uuid.UUID, data: s.LogUpdate, db: DB, actor: Actor = Depends(LOGGER)) -> dict:
    return ok(db, svc.log_out(svc.update_log(db, actor, log_id, data)))


@router.post("/logs/{log_id}/delete")
def delete_log(log_id: uuid.UUID, data: s.ReasonIn, db: DB, actor: Actor = Depends(LOGGER)) -> dict:
    svc.delete_log(db, actor, log_id, data.reason)
    return ok(db, {"deleted": True})


@router.get("/reports/output")
def output_report(db: DB, actor: Actor = Depends(VIEW), date_from: date | None = None, date_to: date | None = None) -> dict:
    d0, d1 = _range(db, date_from, date_to, default_days=6)
    return jsonable(svc.output_report(db, date_from=d0, date_to=d1))


# ------------------------------------------------------------------ dispatch
@router.get("/challans")
def list_challans(db: DB, actor: Actor = Depends(VIEW), customer_id: uuid.UUID | None = None, dc_id: uuid.UUID | None = None,
                  q: str | None = None, page: int = 1, page_size: int = 50) -> dict:
    return jsonable(svc.list_challans(db, customer_id=customer_id, dc_id=dc_id, q=q, page=max(page, 1),
                                      page_size=min(max(page_size, 1), 200)))


@router.post("/challans", status_code=201)
def create_challan(request: Request, data: s.ChallanIn, db: DB, actor: Actor = Depends(DISPATCH)) -> JSONResponse:
    return run_idempotent(db, actor, request, data.model_dump(), lambda: svc.challan_out(svc.create_challan(db, actor, data)))


@router.get("/challans/{challan_id}")
def get_challan(challan_id: uuid.UUID, db: DB, actor: Actor = Depends(VIEW)) -> dict:
    from app.models import OutwardChallan
    return jsonable(svc.challan_out(svc.get(db, OutwardChallan, challan_id, "Challan")))


@router.post("/challans/{challan_id}/cancel")
def cancel_challan(challan_id: uuid.UUID, data: s.ReasonIn, db: DB, actor: Actor = Depends(DISPATCH)) -> dict:
    return ok(db, svc.challan_out(svc.cancel_challan(db, actor, challan_id, data.reason)))
