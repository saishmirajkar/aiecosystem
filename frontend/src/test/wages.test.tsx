import { screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { UsersPage } from "@/features/settings/SettingsPages";
import { WagesPage, type WageReport, type WageSummary } from "@/features/workforce/Wages";
import { ME, mockFetch, renderApp } from "./utils";

const PERMS = ["users.view", "users.manage", "workforce.view", "workforce.employees.manage", "workforce.payroll", "workforce.wage_rates"];
const session = (perms = PERMS) => () => ({ authenticated: true, user: { ...ME, permissions: perms } });

describe("New user", () => {
  afterEach(() => vi.unstubAllGlobals());

  it("adds the person to Workforce with a daily wage in the same step", async () => {
    const calls = mockFetch({
      "GET /auth/session": session(),
      "GET /users": () => ({ items: [], total: 0, page: 1, page_size: 100 }),
      "GET /roles": () => [{ id: "r-emp", code: "employee", name: "Employee", description: null, is_system: true, permissions: [] }],
      "GET /departments": () => [{ id: "d-prod", code: "PROD", name: "Production", is_active: true }],
      "GET /warehouses": () => [],
      "POST /users": () => ({ id: "u9", email: "kiran@yantirka.example.com", full_name: "Kiran Jadhav", phone: null, job_title: null, is_active: true,
        last_login_at: null, created_at: "2026-12-20T00:00:00Z", roles: [], departments: [], primary_department_id: "d-prod", warehouse_ids: [],
        employee: { id: "e9", employee_code: "EMP-124", department_id: "d-prod", daily_wage: "500.00", shift_pay_12h: "700.00" } }),
    });
    renderApp(<UsersPage />);
    await userEvent.click(await screen.findByRole("button", { name: /New user/ }));
    const dialog = await screen.findByRole("dialog");
    const tick = within(dialog).getByRole("checkbox", { name: "Works in the factory (add to Workforce)" });
    expect(tick).toBeChecked();
    await userEvent.type(within(dialog).getByLabelText(/Full name/), "Kiran Jadhav");
    await userEvent.type(within(dialog).getByLabelText(/Email/), "kiran@yantirka.example.com");
    await userEvent.type(within(dialog).getByLabelText(/Initial password/), "Str0ng-Passw0rd!");
    await userEvent.type(within(dialog).getByLabelText(/8-hour shift pay/), "500");
    expect(within(dialog).getByText("₹62.5 an hour")).toBeInTheDocument();
    await userEvent.type(within(dialog).getByLabelText(/12-hour shift pay/), "700");
    expect(within(dialog).getByText("₹58.33 an hour")).toBeInTheDocument();
    const save = within(dialog).getByRole("button", { name: "Save" });
    expect(save).toBeDisabled(); // no department yet
    expect(within(dialog).getByText("Tick the department they work in below.")).toBeInTheDocument();
    await userEvent.click(await within(dialog).findByRole("checkbox", { name: "Production" }));
    await userEvent.click(save);
    await waitFor(() => expect(calls.some((c) => c.method === "POST" && c.url.includes("/users"))).toBe(true));
    const post = calls.find((c) => c.method === "POST" && c.url.includes("/users"))!;
    expect(post.body).toMatchObject({ department_ids: ["d-prod"], primary_department_id: "d-prod", workforce: { daily_wage: "500", shift_pay_12h: "700", employee_code: null } });
  });
});

describe("New user without the owner's pay permission", () => {
  afterEach(() => vi.unstubAllGlobals());
  it("adds them to Workforce but leaves the shift pay to the owner", async () => {
    const calls = mockFetch({
      "GET /auth/session": session(PERMS.filter((p) => p !== "workforce.wage_rates")),
      "GET /users": () => ({ items: [], total: 0, page: 1, page_size: 100 }),
      "GET /roles": () => [], "GET /departments": () => [{ id: "d-prod", code: "PROD", name: "Production", is_active: true }], "GET /warehouses": () => [],
      "POST /users": () => ({ id: "u8", email: "a@b.example.com", full_name: "A B", phone: null, job_title: null, is_active: true, last_login_at: null,
        created_at: "2026-12-21T00:00:00Z", roles: [], departments: [], primary_department_id: "d-prod", warehouse_ids: [],
        employee: { id: "e8", employee_code: "EMP-125", department_id: "d-prod", daily_wage: null, shift_pay_12h: null } }),
    });
    renderApp(<UsersPage />);
    await userEvent.click(await screen.findByRole("button", { name: /New user/ }));
    const dialog = await screen.findByRole("dialog");
    expect(within(dialog).queryByLabelText(/8-hour shift pay/)).toBeNull();
    expect(within(dialog).getByText(/The owner \(super admin\) sets their 8-hour and 12-hour shift pay/)).toBeInTheDocument();
    await userEvent.type(within(dialog).getByLabelText(/Full name/), "A B");
    await userEvent.type(within(dialog).getByLabelText(/Email/), "a@b.example.com");
    await userEvent.type(within(dialog).getByLabelText(/Initial password/), "Str0ng-Passw0rd!");
    await userEvent.click(await within(dialog).findByRole("checkbox", { name: "Production" }));
    await userEvent.click(within(dialog).getByRole("button", { name: "Save" }));
    await waitFor(() => expect(calls.some((c) => c.method === "POST" && c.url.includes("/users"))).toBe(true));
    const body = calls.find((c) => c.method === "POST" && c.url.includes("/users"))!.body as { workforce: Record<string, unknown> };
    expect(body.workforce).toEqual({ employee_code: null });
  });
});

const emp = (code: string, name: string) => ({ id: code, employee_code: code, full_name: name, department_id: "d1", department_name: "Production", designation: null });
const row = (over: Partial<WageSummary>): WageSummary => ({
  employee: emp("EMP-101", "Ravi Kumar"), daily_wage: "500.00", shift_pay_12h: "700.00", hourly_rate: "62.50", wage_missing: false, days_worked: 2, worked_minutes: 1200,
  regular_minutes: 1080, overtime_minutes: 120, regular_pay: "1200.00", overtime_pay: "125.00", total_pay: "1325.00",
  jobs_done: 100, jobs_scrap: 0, measured_days: 1, measured_minutes: 600, standard_minutes: 480, unmeasured_job_days: 1, efficiency_pct: 80, ...over,
});

describe("WagesPage", () => {
  afterEach(() => vi.unstubAllGlobals());

  it("shows pay from hours and efficiency from jobs, with a day-by-day breakdown", async () => {
    const report: WageReport = { date_from: "2026-12-01", date_to: "2026-12-20", rows: [
      row({}),
      row({ employee: emp("EMP-102", "Sneha Patil"), daily_wage: null, hourly_rate: null, wage_missing: true, total_pay: null, regular_pay: null,
        overtime_pay: null, worked_minutes: 480, overtime_minutes: 0, jobs_done: 0, efficiency_pct: null, unmeasured_job_days: 0 }),
    ], totals: { worked_minutes: 1680, overtime_minutes: 120, total_pay: "2200.00", overtime_pay: "400.00", jobs_done: 100, wage_missing: 1, efficiency_pct: 80 } };
    mockFetch({
      "GET /auth/session": session(),
      "GET /departments": () => [],
      "GET /workforce/wages/EMP-101": () => ({ summary: row({}), days: [
        { date: "2026-12-16", status: "present", check_in: "08:00", check_out: "18:30", worked_minutes: 600, regular_minutes: 540, overtime_minutes: 60,
          shifts: [{ label: "8 h", scheduled_minutes: 480, hourly_rate: "62.50" }], regular_pay: "500.00", overtime_pay: "62.50", total_pay: "562.50", jobs_done: 80, jobs_scrap: 0,
          jobs: [{ dc_line_id: "l1", dc_id: "dc1", dc_number: "W-1", customer_name: "Acme", product_name: "Cylinder rod", done: 80, scrap: 0, target_jobs_per_hour: "10.00", standard_minutes: 480 }],
          standard_minutes: 480, measured: true, not_measured_reason: null, efficiency_pct: 80 },
        { date: "2026-12-15", status: "present", check_in: "08:00", check_out: "18:30", worked_minutes: 600, regular_minutes: 540, overtime_minutes: 60,
          shifts: [{ label: "12 h", scheduled_minutes: 690, hourly_rate: "60.87" }], regular_pay: "700.00", overtime_pay: "62.50", total_pay: "762.50", jobs_done: 20, jobs_scrap: 0,
          jobs: [{ dc_line_id: "l2", dc_id: "dc2", dc_number: "W-2", customer_name: "Acme", product_name: "Cylinder rod", done: 20, scrap: 0, target_jobs_per_hour: null, standard_minutes: null }],
          standard_minutes: 0, measured: false, not_measured_reason: "Some jobs have no target", efficiency_pct: null },
      ] }),
      "GET /workforce/wages": () => report,
    });
    renderApp(<WagesPage />);
    const ravi = (await screen.findByText("Ravi Kumar")).closest("tr")!;
    expect(ravi).toHaveTextContent("20 h");
    expect(ravi).toHaveTextContent("2 h past shift");
    expect(ravi).toHaveTextContent("1 day not counted");
    expect(within(ravi).getByText("80%")).toHaveClass("text-warn");
    expect(within(screen.getByText("Sneha Patil").closest("tr")!).getByText("Not set")).toBeInTheDocument();
    expect(screen.getByText(/1 worker has no shift pay yet/)).toBeInTheDocument();
    expect(ravi).toHaveTextContent("₹700.00");

    await userEvent.click(ravi);
    const dialog = await screen.findByRole("dialog");
    expect(await within(dialog).findByText("Some jobs have no target")).toBeInTheDocument();
    expect(within(dialog).getByText(/target 10\/h/)).toBeInTheDocument();
    expect(within(dialog).getByText("12 h shift · ₹60.87/h")).toBeInTheDocument();
    expect(within(dialog).getByText(/Earned 8 h of target time in 10 h worked on 1 measured day/)).toBeInTheDocument();
  });
});
