"""The roster: give a person a timing on a day without setting up templates first."""
from __future__ import annotations

from datetime import timedelta

import pytest
from fastapi.testclient import TestClient

from tests.test_workforce import API, Factory, today


@pytest.fixture
def wf(client: TestClient, admin_headers: dict) -> Factory:
    return Factory(client, admin_headers)


def monday_ahead(weeks: int = 2):
    t = today()
    return t - timedelta(days=t.weekday()) + timedelta(weeks=weeks)


def set_cells(wf: Factory, name: str, days, start: str, end: str, status: int = 200, **extra) -> dict:
    return wf.post("/workforce/roster/set", {"employee_id": wf.emps[name]["id"], "dates": [str(d) for d in days],
                                             "start_time": start, "end_time": end, **extra}, wf.mgr, status)


def roster(wf: Factory, monday) -> dict:
    return wf.get("/workforce/roster", wf.mgr, week_start=str(monday), department_id=wf.prod)


def person(r: dict, name: str) -> dict:
    return next(p for p in r["people"] if p["employee"]["employee_code"] == f"EMP-{name}")


def test_roster_creates_shifts_without_a_template_and_notifies(wf: Factory):
    mon = monday_ahead()
    week = [mon + timedelta(days=i) for i in range(5)]
    res = set_cells(wf, "A", week, "06:00", "14:00")
    assert res["saved"] == 5 and {r["status"] for r in res["results"]} == {"saved"}
    set_cells(wf, "B", [mon], "06:00", "14:00")

    shifts = wf.get("/shifts", wf.mgr, date_from=str(mon), date_to=str(mon), department_id=wf.prod)
    assert len(shifts) == 1, "both people share one dated shift"
    s = shifts[0]
    assert s["template_id"] is None and s["name"] == "Morning" and s["required_count"] == 2 and s["vacant"] == 0

    r = roster(wf, mon)
    a = person(r, "A")
    assert [bool(c["shifts"]) for c in a["cells"]] == [True] * 5 + [False, False]
    assert a["cells"][0]["shifts"][0]["start"] == "06:00" and a["week_minutes"] == 5 * 450
    assert a["cells"][6]["day_off"] == "weekly_off"  # Sunday is the default weekly off
    assert r["totals"][0]["people"] == 2 and r["totals"][0]["open"] == 0
    assert any(t["start"] == "06:00" and t["end"] == "14:00" for t in r["timings"])

    assert any("06:00–14:00" in n["body"] for n in wf.notes("A", "shift_changed"))
    again = set_cells(wf, "A", week, "06:00", "14:00")
    assert again["saved"] == 0 and {r["status"] for r in again["results"]} == {"unchanged"}


def test_roster_change_and_remove_tidy_up_the_shift(wf: Factory):
    mon = monday_ahead()
    set_cells(wf, "A", [mon], "06:00", "14:00")
    first = wf.get("/shifts", wf.mgr, date_from=str(mon), date_to=str(mon), department_id=wf.prod)[0]

    changed = set_cells(wf, "A", [mon], "22:00", "06:00")
    assert changed["results"][0]["message"] == "Replaces 06:00–14:00"
    shifts = wf.get("/shifts", wf.mgr, date_from=str(mon), date_to=str(mon), department_id=wf.prod)
    assert [x["name"] for x in shifts] == ["Night"] and shifts[0]["overnight"] is True
    assert wf.get(f"/shifts/{first['id']}", wf.mgr)["status"] == "cancelled", "the emptied roster shift goes away"
    cell = person(roster(wf, mon), "A")["cells"][0]["shifts"][0]
    assert (cell["start"], cell["end"], cell["overnight"]) == ("22:00", "06:00", True)
    assert any("(changed)" in n["body"] for n in wf.notes("A", "shift_changed"))

    wf.post("/workforce/roster/remove", {"employee_id": wf.emps["A"]["id"], "date": str(mon)}, wf.mgr, 200)
    assert person(roster(wf, mon), "A")["cells"][0]["shifts"] == []
    assert wf.get("/shifts", wf.mgr, date_from=str(mon), date_to=str(mon), department_id=wf.prod) == []
    wf.post("/workforce/roster/remove", {"employee_id": wf.emps["A"]["id"], "date": str(mon)}, wf.mgr, 404)


def test_roster_skips_leave_days_and_asks_to_confirm_rule_warnings(wf: Factory):
    mon = monday_ahead()
    tue, wed = mon + timedelta(days=1), mon + timedelta(days=2)
    wf.approve(wf.leave("A", wed))
    res = set_cells(wf, "A", [tue, wed], "06:00", "14:00")
    assert [(r["status"], r["message"]) for r in res["results"]] == [("saved", None), ("skipped", "On leave (Casual Leave)")]
    assert person(roster(wf, mon), "A")["cells"][2]["leave"]["type"] == "Casual Leave"

    set_cells(wf, "C", [mon], "22:00", "06:00")  # ends Tuesday 06:00
    body = {"employee_id": wf.emps["C"]["id"], "dates": [str(tue)], "start_time": "10:00", "end_time": "18:00"}
    check = wf.post("/workforce/roster/check", body, wf.mgr, 200)
    assert check["needs_confirmation"] is True and "rest" in check["results"][0]["warnings"][0]
    assert person(roster(wf, mon), "C")["cells"][1]["shifts"] == [], "checking saves nothing"

    r = wf.c.post(f"{API}/workforce/roster/set", headers=wf.mgr, json=body)
    assert r.status_code == 409 and r.json()["error"]["code"] == "rules_failed"
    assert person(roster(wf, mon), "C")["cells"][1]["shifts"] == []

    ok = wf.post("/workforce/roster/set", {**body, "confirm_warnings": True}, wf.mgr, 200)
    assert ok["saved"] == 1
    cell = person(roster(wf, mon), "C")["cells"][1]["shifts"][0]
    assert cell["flags"] == ["Not enough rest between shifts"], "the saved shift is flagged"


def test_roster_respects_scope(wf: Factory):
    mon = monday_ahead()
    wf.employee("Q", department=wf.qa)
    names = {p["employee"]["employee_code"] for p in roster(wf, mon)["people"]}
    assert "EMP-A" in names and "EMP-Q" not in names
    wf.post("/workforce/roster/set", {"employee_id": wf.emps["Q"]["id"], "dates": [str(mon)], "start_time": "06:00",
                                      "end_time": "14:00"}, wf.mgr, 404)
    assert wf.c.get(f"{API}/workforce/roster", headers=wf.h["A"]).status_code == 403
    assert wf.c.post(f"{API}/workforce/roster/set", headers=wf.h["A"], json={
        "employee_id": wf.emps["A"]["id"], "dates": [str(mon)], "start_time": "06:00", "end_time": "14:00"}).status_code == 403


def test_copy_last_week_carries_roster_shifts_once(wf: Factory):
    mon = monday_ahead()
    set_cells(wf, "A", [mon], "07:00", "15:00")
    set_cells(wf, "B", [mon], "07:00", "15:00")
    body = {"source_week_start": str(mon), "target_week_start": str(mon + timedelta(days=7))}
    res = wf.post("/shifts/copy-week", body, wf.mgr, 200)
    assert res["shifts_created"] == 1 and res["assignments_created"] == 2
    again = wf.post("/shifts/copy-week", body, wf.mgr, 200)
    assert again["shifts_created"] == 0 and again["assignments_created"] == 0
    nxt = wf.get("/shifts", wf.mgr, date_from=str(mon + timedelta(days=7)), date_to=str(mon + timedelta(days=7)), department_id=wf.prod)
    assert len(nxt) == 1 and nxt[0]["required_count"] == 2 and nxt[0]["vacant"] == 0
