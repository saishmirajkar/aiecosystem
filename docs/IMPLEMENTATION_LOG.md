# Implementation Log

_Last updated: 2026-11-18 — initial release (Phase 1, steps 1–10)._

## Step 1 — Environment findings
* Repository was empty (no commits); built from scratch as a monorepo (`backend/`, `frontend/`, `docs/`).
* Available: Python 3.13, Node 22, PostgreSQL 16, Redis 7, Docker 29, package registries.
* No `ANTHROPIC_API_KEY` in the environment → Claude engine built and tested with a scripted
  client; the offline engine keeps the Command Center usable without a key.
* Outbound HTTPS from containers goes through an intercepting proxy in the build sandbox, so Docker
  image builds were verified from a scratch copy that adds the proxy CA (see Test results).

## Completed
### ERP foundation
- First-run setup (API wizard + CLI), single-company identity per deployment, company settings incl. logo, currency, timezone, fiscal year, formats.
- Users (create, edit, activate/deactivate, admin password set), profile, change password, password reset (single-use, 30-min tokens), lockout after 5 failures.
- Server-side sessions (hashed opaque tokens, TTL + idle timeout, revocation), HttpOnly SameSite=Strict cookie + CSRF header, Bearer support, non-erroring session probe.
- RBAC: 37 permissions, 8 seeded roles, editable roles/permissions, escalation guards, warehouse scoping.
- Departments, system settings with typed validation, audit log (UI + API), notifications & preferences, secure uploads.

### Master data
- Units, global/product-specific conversions, categories (cycle-safe), products (6 types, levels, costs, batch/expiry/serial flags, image), product suppliers, suppliers, warehouses, hierarchical locations (auto MAIN + TRANSIT).

### Inventory
- Single posting engine: deterministic row locks, append-only ledger (DB trigger), `balance_after` per line, weighted-average valuation, negative-stock policy (setting + permission), high-value control, idempotency keys.
- Opening balances, stock-in, issues (explicit location or FEFO auto-allocation), status changes (damaged/returned), reservations, transfers (draft → approval → dispatch/in-transit → receive), adjustments & cycle counts (approval before posting), batches, serials.
- 8 live alert types; dashboard overview (all figures from records); valuation by product/warehouse/category; 13 reports with filters, pagination and safe CSV.

### Purchasing foundation
- Requisitions (draft → approval → conversion to PO), purchase orders (draft → approval → sent → partially/fully received → closed; cancel rules), goods receipts (partial, damaged, rejected with reason, authorised over-receipt with reason, batches/serials, delivery documents). Only confirmed GRNs change stock.

### AI
- Tool framework (validation, server-side permission checks, savepoints, audit of every call); 15 Inventory Agent tools (12 read, 3 draft).
- Claude engine: Messages API manual tool loop, `claude-opus-5-5` default, adaptive thinking, configurable effort, prompt caching, server-side refusal fallbacks, iteration/tool budgets, typed error handling → automatic offline fallback.
- Offline engine: deterministic intents over the same tools.
- Main Agent: registry (synced to DB), rule-based intent router with unconnected-department detection and briefings, dispatcher, response consolidation with provenance, per-user persistent conversations.
- Approval manager: parameter-hash binding, TTL/expiry, single use, decision rules, execution through business services, status reflected live in chat.

### Frontend
- Shell with permission-aware navigation (no CRM), global AI drawer (⌘K), light/dark tokens, responsive layout, bundled fonts.
- Dashboard; products (list, form, detail with image, stock by location, history, suppliers); stock overview; warehouses & locations; movements with posting forms; transfers; adjustments & counts; goods receipts with documents; alerts; reports; suppliers; requisitions; purchase orders with documents; approvals; company, users, roles & permissions, departments, units/conversions/categories, system settings, audit log, profile & notification preferences; AI Command Center.

### Engineering
- Alembic migrations `0001` (schema + ledger trigger) and `0002` (deferred foreign keys), upgrade/downgrade verified, drift-tested, Docker images + compose (API, worker, beat, nginx, Postgres, Redis), CLI, OpenAPI export (`docs/api/openapi.json`, 102 paths), CI workflow, documentation set.

## Test results (executed 2026-11-18)
| Check | Result |
|---|---|
| Backend `pytest -q` (real PostgreSQL) | **93 passed** |
| Alembic `upgrade head` → `downgrade base` → `upgrade head` | passed |
| Model ↔ migration drift check (now a test) | passed after migration 0002 |
| Frontend `npm run typecheck` (strict) | passed |
| Frontend `npm test` (Vitest) | **11 passed** |
| Frontend production build | passed (largest chunk 340 kB, charts) |
| Playwright smoke vs Vite dev stack (22 pages, AI question, draft → approve, theme, mobile overflow, no console errors/5xx) | **all checks passed** |
| Playwright smoke vs **Docker Compose stack** (nginx + production build + API container) | **all checks passed** |
| Celery worker/beat in containers; alert digest task executed | passed (7 digests created) |
| Live Claude API call | **not executed** — no API key available in this environment |
| GitHub Actions CI | workflow added; **not yet observed running** |
| Docker build with the committed Dockerfiles on an unrestricted network | not executed here; verified with an added proxy-CA layer only |

Defects found and fixed during validation: three `use_alter` foreign keys missing from the initial migration (fixed by migration `0002`, guarded by a drift test); `CORS_ORIGINS` comma format crashed settings parsing in containers; Celery missing an undeclared `packaging` dependency; nginx location blocks dropped security headers; first-run setup race; reset tokens would have been logged in production; demo loader over-consumed stock (caught by the ledger's negative-stock guard).

## Architecture decisions (summary — details in docs/)
1. Own ERP core; one deployment and database per customer (single `companies` row as identity, not tenancy).
2. Sync SQLAlchemy + explicit row locking; services never commit, routers/idempotency wrapper do.
3. Header/line ledger (`inventory_transactions` / `stock_movements`) as the source of history; balances updated only by the posting engine.
4. Weighted-average valuation per product, company-wide; `valuation_method` column reserved for FIFO.
5. AI agent loop hosted in-backend (Messages API) so tool calls inherit RBAC, audit and approvals; draft tools create approvals, never records.
6. Rule-based routing for transparency while only one agent exists.
7. Decimal values serialised as strings across the API.
8. UI kit owned in-repo (shadcn model) on Radix primitives; native `<select>` for accessibility and fewer dependencies.

## Known limitations / pending
- **Email/SMTP** not integrated: password-reset links are logged only outside production; alert emails are logged, not sent.
- **MFA** not implemented.
- **FIFO** valuation not implemented (weighted average only).
- Transfers are received in full; partial receipt at destination with discrepancy capture is pending.
- Serial-tracked products cannot be adjusted through adjustments (use stock-in/issue with serials).
- A reservation is held against a single balance row (one location/batch).
- Report JSON pagination happens in memory (max 50 000 rows per report).
- No segregation-of-duties policy (approver ≠ requester) yet; permissions decide.
- AI responses are not streamed (single response per request); conversation history passes text only (cards are not replayed to the model).
- Rate limiting falls back to per-process counters if Redis is unavailable.
- Frontend tests cover core components and flows (11 tests); broader component coverage would be valuable.

## Next development tasks
1. Run a live Claude evaluation with a customer key: the TESTING.md checklist plus prompt-injection probes; tune `ANTHROPIC_EFFORT` per route.
2. SMTP integration + email alert digests; then MFA for administrators.
3. Watch the first GitHub Actions run; add the Playwright smoke as a CI job against `docker compose`.
4. Partial transfer receipt with discrepancy capture; segregation-of-duties setting.
5. FIFO cost layers behind `valuation_method`.
6. Streaming (SSE) responses in the Command Center.
7. Next department: Procurement (full) agent, using the extension path in SYSTEM_ARCHITECTURE §7.

---

## Workforce & Shift Management (foundation module, branch `feature/workforce`, 2026-11-24)
Design, decisions and data model: `docs/workforce/WORKFORCE_ARCHITECTURE.md`.

**Built**
- Backend module `app/modules/workforce`:
  - people, teams, skills
  - shift templates, rotations, dated shifts with positions, generation and copy-week
  - leave with balances and approval
  - vacancy → overtime opportunity
  - atomic first-come-first-served claim
  - withdrawals and conflicts, manual assignment with reason
  - attendance with corrections and CSV import
  - overtime calculation from attendance, approval, payroll export (CSV/XLSX)
  - notifications with dedupe and delivery log; email through SMTP when configured; push/WhatsApp report "not connected"
  - dashboards and reports
  - Celery jobs: expiry, absence marking, email delivery
- Migration `0004`, with tables, the `btree_gist` no-overlap constraint and a one-active-assignment-per-position index.
- Workforce Agent (15 tools, 2 approval-gated actions), registered with the Main Agent, plus `POST /ai/workforce/chat`.
- Frontend:
  - mobile-first employee app (bottom tabs, one-tap claim)
  - manager screens: dashboard, calendar (day/week/month), leave, overtime board with live claims log, attendance, overtime records
  - HR screens: employees, setup, payroll, reports
- Demo: 17 employees in 4 teams, staggered rotations, a week of attendance, leave in every state, open/filled/expired opportunities, an open conflict, a payroll batch.

**Foundation changes made here (go to `main` with the module)**
- Sign-in accepts an employee code.
- `/auth/me` returns `employee_id`.
- Push/WhatsApp preference flags and a notification dedupe key.
- SMTP settings.
- Seeding grants a newly added module's permissions to existing system roles.
- Idempotent replay of business-decided status codes.
- `time` values in audit JSON.
- Stricter rule for adding a secondary agent.
- Frontend login keeps the session query bound (fixes a race after sign-in).

**Test results (executed 2026-11-24)**
| Check | Result |
|---|---|
| Backend `pytest` (PostgreSQL 16, Redis), whole suite | 124 passed |
| Workforce: 10 scenarios from the brief + rules, privacy, permissions, idempotency | 25 passed |
| Concurrency: 9 threads claiming a 1-position offer through the API; 9 threads with separate DB sessions claiming a 3-position offer | exactly 1 and exactly 3 winners |
| Workforce Agent | 6 passed |
| Migration 0004 upgrade / downgrade / re-upgrade, model drift check | passed |
| Frontend typecheck, `vitest` (16 tests), production build | passed |
| Playwright smoke on a live API + Vite with fresh demo data | 64 checks passed, including: employee applies for leave on a phone (employee-code login) → manager approves → opportunity published → eligible colleague notified without the absent colleague's name → claims on a phone → shift in winner's schedule → later claim refused → manager sees claims log → overtime approved → HR payroll export |
| Docker image rebuild for this branch | not executed |

**Known limitations**
- Push and WhatsApp are interfaces only (report "not connected"); email sends only with SMTP configured.
- No biometric/RFID device API yet (CSV import covers terminal exports).
- No full payroll processing (export only), by design for this phase.
- Real-time updates poll every 5–30 s; server-sent events are not implemented.
- A leave spanning two calendar years counts against the start year's balance.
- Not merged: waiting for acceptance before `feature/workforce` → `main` → `client/company-x` (migration heads 0003/0004 will need a merge revision on the client branch).

## Yantirka Hydraulics (client branch `client/yantirka-hydraulics`, 2026-12-15)
Rules, data model and screens: `docs/yantirka/YANTIRKA_JOB_WORK.md`.

**Built**
- Job work module `app/modules/jobwork` (migration `yh01`):
  - customers and final products (jobs per unit)
  - inward DCs: customer's DC number unique per customer; one raw material and one final product per line
  - daily job log per worker per DC: self for today, supervisor back-dated; scrap with reason
  - outward challans `YH/OUT-…`: several DCs of one customer, partial dispatch, unworked returns with reason, cancel reverses
  - DC auto-closes when balanced and reopens if that changes
  - row locks plus DB `CHECK` constraints; idempotent creates
  - owner dashboard, employee "my work", output report (CSV)
- Factory-area phone check-in (`app/modules/workforce/gate.py`):
  - location checked first; outside the radius nothing is sent
  - inside, a 6-digit code is emailed (hashed, 10 min, one device, rate-limited)
  - check-out re-checks location
  - only distance and accuracy are stored, never coordinates
  - flags for weak location and shared phone
- Stores, purchasing, warehouses and valuation are hidden by the setting `operations.show_inventory` (`/auth/me` returns `features`).
- Frontend:
  - Overview, DC tracker, DC detail, Inward DC, Work log, Dispatch, New challan (printable), Output report, Customers & products
  - employee Work tab and the check-in card
  - Workforce setup → Phone check-in
  - check-in evidence on the attendance day sheet
- Demo data for job work (3 customers, 5 products, 9 DCs, logs following attendance, 11 challans, factory area).
- Fixed: the frontend `today()` used the UTC date, so in India forms defaulted to yesterday until 05:30. It now uses the device's date.

**Test results (executed 2026-12-15)**
| Check | Result |
|---|---|
| Backend `pytest` (PostgreSQL 16, Redis), whole suite | 135 passed |
| Job work + check-in tests (DC uniqueness, DC lifecycle with partial dispatch and cancel/reopen, multi-DC challan, log rules, corrections, permissions, dashboard flags, parallel logging, emailed-code check-in, flags and limits, shared phone) | 11 passed (re-run after the last schema rename) |
| Migration `yh01` upgrade / downgrade / re-upgrade, model drift check | passed |
| Frontend typecheck, `vitest` (19 tests), production build | passed |
| Playwright smoke on a live API + Vite with fresh demo data | 74 checks passed, including: supervisor records a DC → worker logs on a phone → over-logging refused → supervisor entry → dispatch "All" → challan quotes the DC number → DC closes; check-in from 2 km away refused with no code sent; inside the area the code is confirmed and the supervisor sees "phone · m · code"; plus the earlier workforce flow |
| Real email delivery through SMTP | not executed (no mail server here) |

**Known limitations**
- The AI assistant has no job-work tools yet.
- Real email needs SMTP (`MAIL_BACKEND=smtp`); every employee needs an email address for phone check-in.
- English only (Hindi/Marathi planned); no billing rates.
- The inventory demo data still loads but is hidden.

### Changes pulled from the Replit deployment (2026-12-20)
The Replit project (imported from this branch) had its own commits from 2026-12-16 to 2026-12-18. Brought back:
- **Administrator recovery**: `POST /auth/admin-recovery` and the `/admin-recovery` page (link on the sign-in page). It works only in production with `ADMIN_RECOVERY_TOKEN` set (32+ characters), once, under an advisory lock. Failures are counted and audited, and five in an hour block it for 15 minutes. It resets an active Super Administrator and revokes their sessions. Test added in `test_foundation.py`.
- Settings: `SESSION_SECRET` is accepted when `SECRET_KEY` is not set. `postgres://` and `postgresql://` database URLs are rewritten to the psycopg driver.
- New user dialog: trimmed inputs, field errors shown on the fields, and a summary at the top plus a toast. `ApiError.fieldErrors()` also reads `details.field`.
- Small typing changes (explicit `onRowClick` handlers, inferred `DataTable` row types) for the Replit TypeScript setup.
- `backend/run.py`: the Replit start command. It runs migrations under an advisory lock, seeds reference data and starts uvicorn on `$PORT`. It re-stamps a database left at the company-x merge revision `0005` to `0004`, so `yh01` applies.
- `src/test/auth-state.test.tsx`: sign-in, sign-out and sign-in-again state test (passes against this branch's auth hook).

Not brought over, because they are Replit workspace plumbing:
- pnpm workspace, `lib/*`, the Express/Drizzle starter
- Replit's `package.json`, `vite.config.ts` and `tsconfig.json`
- about 50 unused shadcn UI scaffold files, `pages/not-found.tsx`, `use-toast`, `use-mobile`, `error-boundary.tsx`
- Replit's older copy of `hooks/auth.tsx`; this branch's version is newer and fixes the same sign-in race

### Simpler shift schedule: the roster (2026-12-20)
The schedule now opens on a roster: people down the side, days across the top. Click a person's day, pick or type
the timing, tick the other days, save. No templates or patterns have to be set up first. Details in
`docs/workforce/WORKFORCE_ARCHITECTURE.md` ("The roster").
- Backend: `workforce/roster.py` and four routes (`GET /workforce/roster`, `POST /workforce/roster/check`,
  `/set`, `/remove`). No new tables: the roster finds or creates a dated shift with no template, adds a position
  per person and assigns through the existing rules and database guards. Leave days are skipped; soft rules need
  a confirmation and are recorded on the assignment. The employee is notified.
- `POST /shifts/copy-week`: department is optional (all departments in scope), and roster shifts are matched
  on department, name and times, so copying twice adds nothing.
- Frontend: `features/workforce/Roster.tsx` (grid, side panel, live warnings). Views are People (roster), Shifts,
  Day and Month. "From patterns" is gone from the schedule (the endpoint stays). "Copy week" is "Copy last week".
  "New shift" is "Open shift" and asks for times and a department instead of a template.
- Tests: `tests/test_roster.py` (5), `src/test/roster.test.tsx` (4), e2e smoke checks the roster opens.

### Users go straight into Workforce; wages and efficiency (2026-12-20)
- **New user → employee.** Settings → Users → New user has *Works in the factory (add to Workforce)*, ticked by
  default, with a required daily wage and an optional employee code. One save creates the user, the linked
  employee (primary department, next `EMP-` code) and gives the Employee role. Editing a user can add them later or
  change the wage. Needs `workforce.employees.manage` + `workforce.payroll`; otherwise refused with nothing saved.
- **Daily wage.** `employees.daily_wage` (migration `yh02`). Hourly rate = daily wage ÷ 8, also written to
  `base_hourly_rate` so overtime records and payroll export agree. The employee form asks for the daily wage.
- **Jobs per hour on DC lines.** `jw_inward_dc_lines.target_jobs_per_hour` (migration `yh02`), set on the DC
  detail ("Target / hour") or on Inward DC. New permission `jobwork.targets`, held only by the Super Administrator.
- **Workforce → Wages & efficiency** (`workforce.payroll`): `GET /workforce/wages` and
  `/workforce/wages/{employee_id}`. Pay from attendance: regular hours × hourly rate, overtime hours (from the
  overtime policy: default after 9 h a day / 48 h a week, weekly off and holidays) × the policy multiplier (default
  2×), plus night allowance. Efficiency = (Σ jobs ÷ target) ÷ hours worked, only on days where every logged line has
  a target; other days are shown with the reason. Day-by-day view per worker.
- Tests: `tests/test_wages.py` (2), `src/test/wages.test.tsx` (2). Full backend suite 143 passed; frontend 27 passed;
  `tsc` and `vite build` clean. Checked in the browser against the demo data (create user → in Workforce; set a DC
  target; wages page and day view).
- Not done: existing employees have no daily wage until someone sets it (the page warns and uses their hourly rate if
  they have one). The wages page is an estimate from attendance; payroll export still pays approved overtime records only.

### Jobs-per-hour default on products (2026-12-21)
- `jw_products.target_jobs_per_hour` (migration `yh03`). The super admin sets it once in Customers & products;
  every new DC line of that product copies it (also when a supervisor enters the DC). A different number on one DC
  still needs `jobwork.targets`.
- Saving a new default can also fill open DC lines of that product that have no target yet (checkbox, ticked by
  default). Lines that already have a target are not changed. The count is shown after saving and audited.
- Products list shows a "Jobs / hour" column; Inward DC fills the box from the product.
- Tests: `test_product_default_target_goes_onto_new_dcs`, two `ProductDialog` tests. Backend wages/jobwork/migrations
  16 passed; frontend 29 passed; `tsc` clean. Checked in the browser on the demo data, then reset the demo targets.

### Emailed check-in codes ready for a real mail account (2026-12-21)
- The code path already sent by SMTP; added what is needed to switch it on safely: SSL on port 465 (`SMTP_SSL`, automatic
  for 465), plain-language SMTP errors (wrong password / App Password hint, server not reachable, sender refused; the
  password is never included), and `POST /workforce/notification-channels/test-email` with a **Send a test email** box on
  Workforce setup → Phone check-in.
- Test `test_check_in_code_goes_out_by_real_email` runs a small SMTP server inside the test: the test email and the
  check-in code travel over SMTP, the code is read back from the email and accepted, no code is shown on screen, a wrong
  password gives a readable reason. Checked in the browser against a local mail server.
- To go live: set `MAIL_BACKEND=smtp` and the `SMTP_*` / `MAIL_FROM` secrets where the backend runs, restart, send a test
  email, and make sure each employee has a real email address.

### Shift pay: 8-hour and 12-hour rates per worker (2026-12-21)
- `employees.shift_pay_12h` (migration `yh04`); `daily_wage` is now the 8-hour shift pay. New permission
  `workforce.wage_rates`, held only by the Super Administrator (not Company Admin or HR Admin); HR still sees the pay.
- Wages page: pay = hours worked × (shift pay ÷ scheduled hours), choosing the 8-hour or 12-hour pay from the scheduled
  shift (10 h or more of work = 12-hour). Leaving early is paid by the hour; time past the shift at the same rate. No
  2× on this page any more (the overtime-records / payroll-export screens are unchanged).
- New user form, employee form and employee detail show both pays; others see "only the owner can change it".
- Tests: `test_wages.py` covers ₹500 / ₹700 (full 12 h = ₹700, 8 h + 2 h = ₹625, 4.5 h = ₹281.25) and that HR cannot
  set pay; three frontend tests in `wages.test.tsx`. Checked in the browser, then reset the demo worker's pay.
