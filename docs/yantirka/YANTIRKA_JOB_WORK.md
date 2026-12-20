# Yantirka Hydraulics — job work and factory check-in

Client branch: `client/yantirka-hydraulics` (branched from `feature/workforce`).
Design discussion: the "Yantirka plan" page agreed with the client before the build.

Yantirka machines parts from raw material that **customers send in**. They do not buy, stock or
value material. So for this client the Operations module is **job work**, not stores:

1. **Inward** — record the customer's delivery challan (DC): customer, **their DC number**, and per
   line the raw material and the **final product** to make.
2. **Work** — at the end of the day each worker logs how many jobs they finished on which DC
   (a supervisor can enter it for people without a phone).
3. **Dispatch** — our outward challan sends finished jobs back. It quotes the customer's DC
   number. Partial dispatches keep the same DC (10 of 100, then 40, then 50).
4. The DC **closes by itself** when every piece is accounted for.

Workforce is unchanged, plus **phone check-in that works only inside the factory area**:
the phone's location is checked first, and only then is a 6-digit code emailed.

Stores, purchasing, warehouses and stock valuation are **hidden, not deleted**
(setting `operations.show_inventory`, default off on this branch).

---

## 1. Rules

| Rule | Where it is enforced |
|---|---|
| A DC number is the customer's and unique **per customer** (case-insensitive: `dc-001` = `DC-001`) | unique index + service check → `409 dc_exists` |
| A different raw material comes on a different DC line; one final product per line; a DC can have several lines | schema |
| Jobs expected = quantity × product's `jobs_per_unit` (rounded down; 1 by default). Example: 40 bars of EN19 × 12 pins per bar = 480 jobs | `create_dc` |
| A product that belongs to another customer cannot be put on this customer's DC | `create_dc` |
| finished + scrapped + returned ≤ jobs expected | DB `CHECK` + `409 more_than_left` |
| dispatched ≤ finished | DB `CHECK` + `409 dispatch_exceeds_balance` |
| Scrap needs a reason; pieces returned unworked need a reason | schema validators |
| One outward challan = one customer, can carry several of that customer's DCs | `create_challan` |
| DC closes when, on every line, nothing is left to make and nothing finished is waiting to go. It reopens if a challan is cancelled or a line is corrected | `_refresh` |
| Workers log for **today only** and may change only today's entries; supervisors (`jobwork.log.manage`) can enter up to 31 days back for anyone | `create_log`, `update_log` |
| A log cannot be reduced below what has already been dispatched | `409 already_dispatched` |
| Logging work without checking in is allowed but **flagged** ("no check-in") on the overview and the output report | `output_report`, `dashboard` |
| Quantities only. No money, no rates (billing comes later) | — |

**Concurrency.** Every write that changes the counters locks the affected DC lines
(`SELECT … FOR UPDATE`, in id order to avoid deadlocks) and re-reads them before checking the
balance. The database constraints are the last line of defence. Tested with parallel loggers on
one line: the total never exceeds the DC.

**Idempotency.** Creating a DC, a log entry and a challan require an `Idempotency-Key`, so a
double tap on a phone or a retry after a timeout never doubles the count.

## 2. Data model (migration `yh01`)

```
jw_customers ─┬─< jw_products (customer optional; jobs_per_unit; drawing no.)
              ├─< jw_inward_dcs (customer + dc_number unique; status open/closed)
              │      └─< jw_inward_dc_lines (product, raw material, qty received, jobs_expected,
              │              finished, scrapped, dispatched, returned  — CHECK constraints)
              │                 ├─< jw_job_logs (employee, work_date, qty_done, qty_scrap + reason,
              │                 │                 source self|supervisor, logged_by)
              │                 └─< jw_outward_lines (qty_ok, qty_returned + reason)
              └─< jw_outward_challans (number YH/OUT-000001, status issued/cancelled)
```

Counters on the DC line are kept in step with logs and challans inside the same transaction.
Cancelling a challan reverses its counters and reopens the DC. Its number is never reused.

Migration `yh02` adds `jw_inward_dc_lines.target_jobs_per_hour` (optional, > 0) and
`employees.daily_wage` (optional, ≥ 0). Migration `yh03` adds `jw_products.target_jobs_per_hour`: the product's
default, copied onto each new DC line of that product unless a different number is typed for that DC.

Workforce additions:

- `workforce_locations`: `latitude`, `longitude`, `radius_m` (default 150), `location_check`.
- `attendance_records`: `check_in_distance_m`, `check_in_accuracy_m`, `check_out_distance_m`,
  `check_out_accuracy_m`, `code_verified`, `device_hash`, `flags`.
- `attendance_check_codes`: one row per emailed code (hash only, expiry, attempts, device hash).

## 3. Phone check-in inside the factory

```
Employee taps "Check in"
  → phone gives location (+ accuracy) and a device id kept on that phone
  → server: distance to the factory point
       outside the radius → 403 outside_factory_area ("You are about 1066 m from … only within 150 m")
                            no code is sent
       inside             → 6-digit code emailed (valid 10 min, once, only on that phone)
  → employee types the code → checked in (attendance record marked "code verified", with distance)
Check-out: location checked again (no code); distance stored.
```

- **Privacy**: only the distance in metres and the reported accuracy are stored. **Coordinates
  of employees are never stored.** The device id is stored only as a keyed hash.
- **Limits**: resend after 60 s, at most 5 codes an hour, 5 wrong tries lock the code.
  Codes are stored as HMAC hashes, never in clear.
- **Flags for the supervisor** (shown on the attendance day sheet next to the check-in):
  `weak_location` (accuracy worse than 100 m), `shared_device` (the same phone checked in another
  employee that day), and the `_out` variants at check-out. Flags never block; they ask for a look.
- No phone lock-in: an employee can change phones; a shared phone is flagged, not refused.
- When the location check is on, plain self check-in is refused (`location_check_required`).
  Supervisors can still mark people present as before.
- **Setup**: Workforce → Setup → *Phone check-in*: choose the location, set the factory point
  ("Use where I am now" while standing at the gate, or type latitude/longitude), the radius,
  and switch the check on. The self check-in policy must be on and **every employee needs an
  email address**.
- **Email**: set `MAIL_BACKEND=smtp` and the `SMTP_*` settings. On a test or demo system without
  email (`MAIL_BACKEND=console`, never in production) the code is written to the server log
  **and shown on screen** ("Test system without email: your code is …") so the flow can be tried.

## 4. Screens

| Who | Where | What |
|---|---|---|
| Owner / manager | **Overview** (home) | open DCs, jobs to make, ready to dispatch, oldest open DC; open DCs with progress bars; today's output by worker (with "no check-in" flags); attendance today; recent dispatches |
| Supervisor | **Inward DC** | customer, DC number, date, vehicle; one row per raw material / final product; jobs worked out from the product |
| | **DC tracker** · DC detail | search by DC number; progress bar (dispatched / ready / scrap+returned / to make); who worked on it; logs; challans; correct a line (with reason); delete an untouched DC |
| | **Work log** | enter jobs for a worker without a phone; edit with reason |
| | **Dispatch** · **New challan** | pick a customer, "All" fills what is ready; return unworked pieces with reason; printable challan quoting the customer's DC numbers |
| | **Output report** | jobs per worker per DC per day, days without check-in; CSV |
| | **Customers & products** | masters; jobs per unit |
| Owner (super admin) | Customers & products · product · **Jobs per hour (target)** | set once per product; new DCs get it. Saving a new number can also fill open DCs of that product that have no target yet (ticked by default); lines that already have a target are left alone |
| Owner (super admin) | DC detail · **Target / hour** | how many jobs an hour each DC line should take; drives efficiency on Workforce → Wages & efficiency. Can also be typed on Inward DC |
| Employee (phone) | **Home** | check in / out (location + emailed code) |
| | **Work** | tap a DC, type jobs (+5/+10/+20/+50), optional spoiled with reason; today's entries; this week's chart |

## 5. Permissions

| Permission | Shift manager / Operations manager | Employee | Read-only |
|---|---|---|---|
| `jobwork.view` | ✓ | | ✓ |
| `jobwork.inward` | ✓ | | |
| `jobwork.log` (own work, today) | ✓ | ✓ | |
| `jobwork.log.manage` (anyone, back-dated) | ✓ | | |
| `jobwork.dispatch` | ✓ | | |
| `jobwork.targets` (jobs per hour on DC lines) | | | |

The Owner / Super Administrator has everything. `jobwork.targets` is held only by the Super Administrator
(not even Company Administrator) unless it is added to a role by hand. Roles can be edited in Settings → Roles.

## 6. API

All under `/api/v1/jobwork` (see the catalogue in [`API_SPECIFICATION.md`](../api/API_SPECIFICATION.md)).
Targets: `PUT /jobwork/dc-lines/{line_id}/target` (`{"target_jobs_per_hour": "12" | null}`); product default:
`target_jobs_per_hour` and `apply_target_to_open_dcs` on `POST/PATCH /jobwork/products`.
Check-in: `GET /attendance/check-in/status`, `POST /attendance/check-in/start`,
`POST /attendance/check-in/verify`; factory area: `PUT /workforce/locations/{id}/factory-area`.

## 7. Demo data

`bootstrap --demo` loads three customers (Hydrotech Cylinders, Deccan Pumps & Valves,
Sahyadri Engineering Works), five products, nine DCs received over the last eight days,
daily work logs that follow the attendance records (plus some work logged without check-in),
eleven challans, and a factory area at the first work location (radius 250 m, check on).
Demo employees get `first.last@demo.example.com` addresses. The old inventory demo data still
loads but is hidden.

## 8. Not done yet

- The AI assistant does not know about job work yet (it still has its inventory and workforce tools).
- English only; Hindi and Marathi screens are planned.
- No billing rates or job-work invoices.
- Email must be configured (SMTP, see `docs/deployment/DEPLOYMENT.md` → "Email (SMTP)") before phone check-in can be used
  for real. Workforce setup → Phone check-in has a "Send a test email" button to confirm it.
