import { screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { toast } from "sonner";
import { GateCheckIn } from "@/features/jobwork/EmployeeWork";
import { DcBar, ProductDialog } from "@/features/jobwork/JobworkPages";
import type { JobProduct } from "@/types/jobwork";
import { ME, mockFetch, renderApp } from "./utils";

describe("DcBar", () => {
  it("describes the whole DC balance for screen readers", () => {
    renderApp(<DcBar legend t={{ jobs_expected: 100, finished: 62, scrapped: 2, dispatched: 40, returned: 0, to_make: 36, ready: 22 }} />);
    expect(screen.getByRole("img")).toHaveAccessibleName("40 dispatched, 22 ready, 2 scrap or returned, 36 still to make, of 100");
    expect(screen.getByText("Still to make").parentElement).toHaveTextContent("36");
  });
});

describe("GateCheckIn", () => {
  const STATUS = { location_check: true, location_name: "Yantirka factory", radius_m: 150, email: "wo••••@yantirka.example.com", email_channel: "smtp", self_check_in: true };
  afterEach(() => vi.unstubAllGlobals());

  it("checks the location first, then asks for the emailed code on the same phone", async () => {
    vi.stubGlobal("navigator", { ...navigator, geolocation: { getCurrentPosition: (ok: PositionCallback) =>
      ok({ coords: { latitude: 18.5209, longitude: 73.8567, accuracy: 12 } } as GeolocationPosition) } });
    const calls = mockFetch({
      "GET /auth/session": () => ({ authenticated: false, user: null }),
      "GET /attendance/check-in/status": () => STATUS,
      "POST /attendance/check-in/start": () => ({ challenge_id: "c1", sent_to: "wo••••@yantirka.example.com", expires_at: "2026-12-15T10:10:00Z",
        distance_m: 52, radius_m: 150, location_name: "Yantirka factory", flags: [], delivery: "smtp", resend_after_seconds: 60 }),
      "POST /attendance/check-in/verify": () => ({ check_in: "09:01", check_in_at: "2026-12-15T03:31:00Z" }),
    });
    const changed = vi.fn();
    renderApp(<GateCheckIn assignmentId="a1" rec={undefined} onChange={changed} />);
    await userEvent.click(await screen.findByRole("button", { name: "Check in" }));
    expect(await screen.findByText(/52 m from the gate/)).toBeInTheDocument();
    const start = calls.find((c) => c.url.includes("/check-in/start"))!;
    expect(start.body).toMatchObject({ latitude: 18.5209, longitude: 73.8567, accuracy_m: 12, assignment_id: "a1" });
    expect(String((start.body as { device_id: string }).device_id).length).toBeGreaterThanOrEqual(8);

    const confirm = screen.getByRole("button", { name: "Confirm" });
    expect(confirm).toBeDisabled();
    await userEvent.type(screen.getByLabelText("6-digit code"), "48a29173");
    expect(screen.getByLabelText("6-digit code")).toHaveValue("482917");
    await userEvent.click(confirm);
    await waitFor(() => expect(changed).toHaveBeenCalled());
    const verify = calls.find((c) => c.url.includes("/check-in/verify"))!;
    expect(verify.body).toMatchObject({ challenge_id: "c1", code: "482917", device_id: (start.body as { device_id: string }).device_id });
  });

  it("explains why it cannot check in when the phone is outside the factory", async () => {
    vi.stubGlobal("navigator", { ...navigator, geolocation: { getCurrentPosition: (ok: PositionCallback) =>
      ok({ coords: { latitude: 18.53, longitude: 73.8567, accuracy: 10 } } as GeolocationPosition) } });
    mockFetch({
      "GET /auth/session": () => ({ authenticated: false, user: null }),
      "GET /attendance/check-in/status": () => STATUS,
      "POST /attendance/check-in/start": () => new Response(JSON.stringify({ error: { code: "outside_factory_area",
        message: "You are about 1066 m from Yantirka factory. You can check in only within 150 m." } }), { status: 403, headers: { "content-type": "application/json" } }),
    });
    renderApp(<GateCheckIn assignmentId="a1" rec={undefined} onChange={() => {}} />);
    await userEvent.click(await screen.findByRole("button", { name: "Check in" }));
    expect(await screen.findByText(/about 1066 m from Yantirka factory/)).toBeInTheDocument();
    expect(screen.queryByLabelText("6-digit code")).not.toBeInTheDocument();
  });
});

describe("ProductDialog", () => {
  afterEach(() => vi.unstubAllGlobals());
  const PIN: JobProduct = { id: "p1", code: "PIN25", name: "Pivot pin 25 mm", customer_id: null, customer_name: null, raw_material: null,
    unit: "PCS", jobs_per_unit: "1.0000", drawing_no: null, is_active: true, target_jobs_per_hour: null };

  it("lets the owner set jobs per hour once on the product and fill open DCs", async () => {
    const ok = vi.spyOn(toast, "success");
    const calls = mockFetch({
      "GET /auth/session": () => ({ authenticated: true, user: { ...ME, permissions: ["jobwork.view", "jobwork.inward", "jobwork.targets"] } }),
      "GET /jobwork/customers": () => [],
      "PATCH /jobwork/products/p1": () => ({ ...PIN, target_jobs_per_hour: "12.00", target_applied_to_open_dc_lines: 3 }),
    });
    renderApp(<ProductDialog product={PIN} onClose={() => {}} />);
    const d = await screen.findByRole("dialog");
    await userEvent.type(await within(d).findByLabelText("Jobs per hour (target)"), "12");
    expect(within(d).getByText(/About 5 min a job/)).toBeInTheDocument();
    expect(within(d).getByRole("checkbox", { name: /Also put it on open DCs/ })).toBeChecked();
    await userEvent.click(within(d).getByRole("button", { name: "Save" }));
    await waitFor(() => expect(calls.some((c) => c.method === "PATCH")).toBe(true));
    expect(calls.find((c) => c.method === "PATCH")!.body).toMatchObject({ target_jobs_per_hour: "12", apply_target_to_open_dcs: true });
    await waitFor(() => expect(ok).toHaveBeenCalledWith("Product saved; target put on 3 open DC lines"));
  });

  it("does not send a target for people who cannot set one", async () => {
    const calls = mockFetch({
      "GET /auth/session": () => ({ authenticated: true, user: { ...ME, permissions: ["jobwork.view", "jobwork.inward"] } }),
      "GET /jobwork/customers": () => [],
      "PATCH /jobwork/products/p1": () => ({ ...PIN, target_jobs_per_hour: "12.00" }),
    });
    renderApp(<ProductDialog product={{ ...PIN, target_jobs_per_hour: "12.00" }} onClose={() => {}} />);
    const d = await screen.findByRole("dialog");
    expect(await within(d).findByText("Set by the owner")).toBeInTheDocument();
    expect(within(d).queryByRole("spinbutton", { name: /Jobs per hour/ })).toBeNull();
    await userEvent.click(within(d).getByRole("button", { name: "Save" }));
    await waitFor(() => expect(calls.some((c) => c.method === "PATCH")).toBe(true));
    expect(calls.find((c) => c.method === "PATCH")!.body).not.toHaveProperty("target_jobs_per_hour");
  });
});
