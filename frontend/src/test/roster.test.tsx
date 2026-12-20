import { screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { lengthText, RosterView } from "@/features/workforce/Roster";
import type { Roster, RosterCell } from "@/types/workforce";
import { ME, mockFetch, renderApp } from "./utils";

const DAYS = ["2026-12-21", "2026-12-22", "2026-12-23", "2026-12-24", "2026-12-25", "2026-12-26", "2026-12-27"];
const emp = (code: string, name: string) => ({ id: code, employee_code: code, full_name: name, department_id: "d1", department_name: "Production", designation: null });
const empty = (date: string): RosterCell => ({ date, shifts: [], past: false, day_off: date === "2026-12-27" ? "weekly_off" : null, leave: null });

const ROSTER: Roster = {
  week_start: DAYS[0]!, days: DAYS, today: "2026-12-20",
  timings: [
    { name: "Day", start: "06:00", end: "18:00", break_minutes: 30, overnight: false, color: null, from: "template" },
    { name: "Night", start: "18:00", end: "06:00", break_minutes: 30, overnight: true, color: null, from: "used" },
  ],
  totals: DAYS.map((date, i) => ({ date, people: i === 0 ? 1 : 0, open: i === 1 ? 2 : 0, by_timing: (i === 0 ? { Night: 1 } : {}) as Record<string, number> })),
  people: [
    { employee: emp("YH-101", "Ravi Patil"), week_minutes: 690, limit_hours: 48, cells: DAYS.map((d, i) => i === 0 ? {
      ...empty(d), shifts: [{ assignment_id: "a1", shift_id: "s1", name: "Night", start: "18:00", end: "06:00", overnight: true, break_minutes: 30,
        source: "schedule", started: false, department_name: "Production", flags: [], timing: "Night" }] }
      : i === 3 ? { ...empty(d), leave: { id: "l1", type: "Casual Leave", half_day: "none" } } : empty(d)) },
    { employee: emp("YH-102", "Sunita More"), week_minutes: 3600, limit_hours: 48, cells: DAYS.map(empty) },
  ],
};

function routes(extra: Record<string, (init?: RequestInit) => unknown> = {}) {
  return mockFetch({
    "GET /auth/session": () => ({ authenticated: true, user: { ...ME, permissions: ["workforce.view", "workforce.schedule"] } }),
    "GET /workforce/roster": () => ROSTER,
    "POST /workforce/roster/check": () => ({ employee: emp("YH-101", "Ravi Patil"), saved: 0, needs_confirmation: true, results: [
      { date: "2026-12-22", status: "needs_confirmation", message: null, warnings: ["Only 0 h rest next to Night on 21 Dec; minimum is 11 h"] }] }),
    "POST /workforce/roster/set": () => ({ employee: emp("YH-101", "Ravi Patil"), saved: 5, needs_confirmation: false, results: [] }),
    ...extra,
  });
}

describe("lengthText", () => {
  it("says how long a shift is and when it ends the next morning", () => {
    expect(lengthText("06:00", "18:00")).toBe("12 h");
    expect(lengthText("18:00", "06:00")).toBe("12 h, ends next morning");
    expect(lengthText("20:00", "09:30")).toBe("13.5 h, ends next morning · longer than 12 h");
    expect(lengthText("06:00", "06:00")).toBe("Start and end must differ");
  });
});

describe("RosterView", () => {
  afterEach(() => vi.unstubAllGlobals());

  it("shows people by day with shifts, leave, week offs, hours and day totals", async () => {
    routes();
    renderApp(<RosterView weekStart={DAYS[0]!} dept="" />);
    const night = await screen.findByRole("button", { name: /Ravi Patil, Mon, 21 Dec: Night 18:00 to 06:00, ends next day/ });
    expect(night).toHaveTextContent("18:00–06:00");
    expect(screen.getByRole("button", { name: /Ravi Patil, Thu, 24 Dec: on leave/ })).toHaveTextContent("Casual Leave");
    expect(screen.getAllByText("Week off")).toHaveLength(2);
    expect(screen.getByText("60 h")).toHaveClass("text-warn"); // over the 48 h limit
    expect(screen.getByText("2 open")).toBeInTheDocument();
    expect(screen.getByText(/nobody gets a shift on a leave day/)).toBeInTheDocument();
  });

  it("adds the same shift on several days, shows rule warnings and confirms them on save", async () => {
    const calls = routes();
    renderApp(<RosterView weekStart={DAYS[0]!} dept="" />);
    await userEvent.click(await screen.findByRole("button", { name: "Ravi Patil, Tue, 22 Dec: add shift" }));
    const panel = screen.getByRole("complementary", { name: "Shift editor" });
    expect(within(panel).getByText("Add shift")).toBeInTheDocument();
    await userEvent.click(within(panel).getByRole("button", { name: /Night/ }));
    expect(within(panel).getByText("12 h, ends next morning")).toBeInTheDocument();

    await userEvent.click(within(panel).getByRole("button", { name: "Mon–Sat" }));
    expect(within(panel).getByRole("button", { name: "Thu (on leave)" })).toBeDisabled();
    expect(await within(panel).findByText(/minimum is 11 h\. You can still save; it will be flagged\./)).toBeInTheDocument();

    await userEvent.click(within(panel).getByRole("button", { name: "Save anyway" }));
    await waitFor(() => expect(calls.some((c) => c.url.includes("/roster/set"))).toBe(true));
    const set = calls.find((c) => c.url.includes("/roster/set"))!;
    expect(set.body).toMatchObject({ employee_id: "YH-101", start_time: "18:00", end_time: "06:00", name: "Night", confirm_warnings: true,
      dates: ["2026-12-21", "2026-12-22", "2026-12-23", "2026-12-25", "2026-12-26"] });
    expect(await within(panel).findByRole("status")).toHaveTextContent("Saved for 5 days. Ravi gets a notification.");
  });

  it("explains that a leave day cannot get a shift", async () => {
    routes();
    renderApp(<RosterView weekStart={DAYS[0]!} dept="" />);
    await userEvent.click(await screen.findByRole("button", { name: /Ravi Patil, Thu, 24 Dec: on leave/ }));
    expect(screen.getByText("On leave (Casual Leave). A shift can’t be added on a leave day.")).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: /Save/ })).not.toBeInTheDocument();
  });
});
