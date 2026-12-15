import { useQuery } from "@tanstack/react-query";
import { CheckCircle2, MapPin, Mail, Pencil } from "lucide-react";
import { useEffect, useState } from "react";
import { ErrorState } from "@/components/ui/page";
import { Badge, Button, Card, Field, Input, Skeleton } from "@/components/ui/primitives";
import { useAction } from "@/hooks/mutation";
import { api, ApiError, errorMessage } from "@/lib/api";
import { dateTime } from "@/lib/format";
import { cn, newIdempotencyKey } from "@/lib/utils";
import type { CheckInStatus, CodeChallenge, JobLogRow, MyWork, OpenLine } from "@/types/jobwork";
import type { AttendanceRecord } from "@/types/workforce";
import { EditLogDialog } from "./JobworkPages";

// ------------------------------------------------------------------ today's work (employee phone)
export function MyWorkPage() {
  const q = useQuery({ queryKey: ["jw-me"], queryFn: () => api.get<MyWork>("/jobwork/me") });
  const [pick, setPick] = useState<OpenLine | null>(null);
  const [edit, setEdit] = useState<JobLogRow | null>(null);
  if (q.error) return <ErrorState error={q.error} onRetry={q.refetch} />;
  if (!q.data) return <Skeleton className="h-96" />;
  const d = q.data;
  const max = Math.max(1, ...d.week.map((w) => w.done));
  return (
    <div className="space-y-5">
      <section>
        <p className="text-xs uppercase tracking-[0.12em] text-muted">Today's work</p>
        <Card className="mt-2 p-4">
          <div className="flex items-baseline justify-between"><span className="text-sm text-fg-2">Jobs finished today</span><span className="num text-3xl font-semibold">{d.today_done}</span></div>
          {!d.checked_in_today && <p className="mt-2 text-xs text-warn">You have not checked in today. Work you log will show as “no check-in”.</p>}
          {d.today.length > 0 && (
            <ul className="mt-3 divide-y divide-line border-t border-line">
              {d.today.map((r) => (
                <li key={r.id}><button className="flex w-full items-center justify-between gap-3 py-2.5 text-left" onClick={() => setEdit(r)}>
                  <span className="min-w-0"><span className="block text-sm font-medium">DC {r.dc_number} · {r.product_name}</span>
                    <span className="block text-xs text-muted">{r.customer_name}{r.qty_scrap ? ` · ${r.qty_scrap} spoiled` : ""}{r.source === "supervisor" ? " · by supervisor" : ""}</span></span>
                  <span className="flex items-center gap-2"><b className="num text-lg">{r.qty_done}</b><Pencil className="size-3.5 text-muted" /></span>
                </button></li>
              ))}
            </ul>
          )}
        </Card>
      </section>

      <section>
        <p className="text-xs uppercase tracking-[0.12em] text-muted">Log finished jobs · tap the DC</p>
        <div className="mt-2 space-y-2">
          {d.open_lines.length === 0 && <Card className="p-4 text-sm text-muted">No open DCs right now.</Card>}
          {d.open_lines.map((l) => (
            <button key={l.id} onClick={() => setPick(l)} className="block w-full text-left">
              <Card className="flex items-center justify-between gap-3 p-4 transition-colors hover:border-fg-2/40">
                <div className="min-w-0"><div className="text-base font-semibold">DC {l.dc_number}</div>
                  <div className="truncate text-sm text-fg-2">{l.product.name}</div><div className="text-xs text-muted">{l.customer.name}</div></div>
                <div className="text-right"><div className="num text-lg font-semibold">{l.to_make}</div><div className="text-[11px] text-muted">left</div></div>
              </Card>
            </button>
          ))}
        </div>
      </section>

      <section>
        <p className="text-xs uppercase tracking-[0.12em] text-muted">This week · {d.week_done} jobs</p>
        <Card className="mt-2 p-4">
          <div className="flex h-28 items-end gap-2">
            {d.week.map((w) => (
              <div key={w.date} className="flex flex-1 flex-col items-center gap-1">
                <span className="num text-[11px] text-fg-2">{w.done || ""}</span>
                <div className={cn("w-full rounded-t", w.date === d.date ? "bg-accent" : "bg-fg-2/30")} style={{ height: `${Math.max(2, (70 * w.done) / max)}px` }} />
                <span className="text-[11px] text-muted">{new Date(`${w.date}T00:00:00`).toLocaleDateString(undefined, { weekday: "narrow" })}</span>
              </div>
            ))}
          </div>
        </Card>
      </section>
      {pick && <LogSheet line={pick} onClose={() => setPick(null)} />}
      {edit && <EditLogDialog row={edit} onClose={() => setEdit(null)} />}
    </div>
  );
}

function LogSheet({ line, onClose }: { line: OpenLine; onClose: () => void }) {
  const [key] = useState(newIdempotencyKey);
  const [done, setDone] = useState("");
  const [scrap, setScrap] = useState("");
  const [reason, setReason] = useState("");
  const save = useAction(() => api.post<JobLogRow>("/jobwork/logs", { dc_line_id: line.id, qty_done: Number(done) || 0, qty_scrap: Number(scrap) || 0,
    scrap_reason: reason || null }, key), { success: (r) => `${r.qty_done} jobs saved on DC ${r.dc_number}`, invalidate: [["jw-me"]], onSuccess: onClose });
  const total = (Number(done) || 0) + (Number(scrap) || 0);
  const over = total > line.to_make;
  return (
    <div className="fixed inset-0 z-40 flex items-end bg-black/40 sm:items-center sm:justify-center" onClick={onClose}>
      <div role="dialog" aria-modal aria-label={`Log jobs on DC ${line.dc_number}`} className="w-full rounded-t-2xl bg-surface p-5 pb-[calc(1.25rem+env(safe-area-inset-bottom))] sm:max-w-md sm:rounded-2xl"
        onClick={(e) => e.stopPropagation()}>
        <div className="text-lg font-semibold">DC {line.dc_number}</div>
        <div className="text-sm text-fg-2">{line.product.name} · {line.customer.name}</div>
        <div className="mt-1 text-xs text-muted">{line.to_make} left to make on this DC</div>
        <Field label="Jobs finished" htmlFor="my-done" className="mt-4">
          <Input id="my-done" inputMode="numeric" autoFocus className="h-14 text-center text-3xl font-semibold" value={done} onChange={(e) => setDone(e.target.value.replace(/\D/g, "").slice(0, 6))} />
        </Field>
        <div className="mt-2 flex flex-wrap gap-2">{[5, 10, 20, 50].map((n) => <Button key={n} size="sm" onClick={() => setDone(String((Number(done) || 0) + n))}>+{n}</Button>)}</div>
        <details className="mt-4 text-sm"><summary className="cursor-pointer text-fg-2">Some were spoiled?</summary>
          <div className="mt-2 grid grid-cols-[6rem_1fr] gap-2">
            <Input aria-label="Spoiled" inputMode="numeric" placeholder="0" value={scrap} onChange={(e) => setScrap(e.target.value.replace(/\D/g, ""))} />
            <Input aria-label="Why spoiled" placeholder="Why?" value={reason} onChange={(e) => setReason(e.target.value)} />
          </div>
        </details>
        {over && <p className="mt-3 text-sm text-bad">Only {line.to_make} left on this DC.</p>}
        <div className="mt-5 grid grid-cols-2 gap-2">
          <Button size="lg" onClick={onClose}>Cancel</Button>
          <Button size="lg" variant="primary" loading={save.isPending} disabled={total === 0 || over || (Number(scrap) > 0 && !reason.trim())} onClick={() => save.mutate(undefined)}>Save</Button>
        </div>
      </div>
    </div>
  );
}

// ------------------------------------------------------------------ check-in: location first, then a code by email
const DEVICE_KEY = "above.device";
export function deviceId(): string {
  try {
    let id = localStorage.getItem(DEVICE_KEY);
    if (!id) { id = `dev-${crypto.randomUUID()}`; localStorage.setItem(DEVICE_KEY, id); }
    return id;
  } catch {
    const w = window as unknown as { __aboveDevice?: string };
    w.__aboveDevice ??= `dev-${Math.random().toString(36).slice(2)}${Date.now().toString(36)}`;
    return w.__aboveDevice;
  }
}

interface Where { latitude: number; longitude: number; accuracy_m: number }

export function locate(): Promise<Where> {
  return new Promise((resolve, reject) => {
    if (!("geolocation" in navigator)) { reject(new Error("This phone or browser cannot share its location.")); return; }
    navigator.geolocation.getCurrentPosition(
      (p) => resolve({ latitude: p.coords.latitude, longitude: p.coords.longitude, accuracy_m: Math.round(p.coords.accuracy) }),
      (e) => reject(new Error(e.code === e.PERMISSION_DENIED ? "Location is blocked for this site. Allow location in the browser settings, then try again."
        : "Could not read your location. Step outside the shed or turn on GPS, then try again.")),
      { enableHighAccuracy: true, timeout: 20_000, maximumAge: 0 });
  });
}

/** Check in / out card for the employee home. Uses the factory-area check + emailed code when it is switched on. */
export function GateCheckIn({ assignmentId, rec, onChange }: { assignmentId: string; rec: AttendanceRecord | undefined; onChange: () => void }) {
  const st = useQuery({ queryKey: ["checkin-status"], queryFn: () => api.get<CheckInStatus>("/attendance/check-in/status"), staleTime: 60_000 });
  const [step, setStep] = useState<"idle" | "locating" | "code">("idle");
  const [ch, setCh] = useState<CodeChallenge | null>(null);
  const [code, setCode] = useState("");
  const [err, setErr] = useState<string | null>(null);
  const [wait, setWait] = useState(0);
  const [key, setKey] = useState(newIdempotencyKey);
  useEffect(() => {
    if (wait <= 0) return;
    const t = setTimeout(() => setWait(wait - 1), 1000);
    return () => clearTimeout(t);
  }, [wait]);

  const fail = (e: unknown) => { setErr(e instanceof ApiError || e instanceof Error ? errorMessage(e) : "Something went wrong"); };
  const start = useAction(async () => {
    setErr(null); setStep("locating");
    const where = await locate();
    return api.post<CodeChallenge>("/attendance/check-in/start", { ...where, device_id: deviceId(), assignment_id: assignmentId });
  }, { onSuccess: (c) => { setCh(c); setCode(""); setStep("code"); setWait(c.resend_after_seconds); }, onError: (e) => { fail(e); setStep(ch ? "code" : "idle"); } });
  const verify = useAction(() => api.post<AttendanceRecord>("/attendance/check-in/verify", { challenge_id: ch!.challenge_id, code, device_id: deviceId() }),
    { success: (r) => `Checked in at ${r.check_in}`, onSuccess: () => { setStep("idle"); setCh(null); onChange(); }, onError: fail });
  const checkOut = useAction(async () => {
    setErr(null);
    const where = st.data?.location_check ? await locate() : {};
    return api.post<AttendanceRecord>("/attendance/check-out", { ...where, device_id: deviceId(), assignment_id: assignmentId }, key);
  }, { success: (r) => `Checked out at ${r.check_out}`, onSuccess: () => { setKey(newIdempotencyKey()); onChange(); }, onError: fail });
  const plain = useAction(() => api.post<AttendanceRecord>("/attendance/check-in", { assignment_id: assignmentId }, key),
    { success: (r) => `Checked in at ${r.check_in}`, onSuccess: () => { setKey(newIdempotencyKey()); onChange(); }, onError: fail });

  const s = st.data;
  if (!s) return null;
  if (rec?.check_out_at) return <Bar><span className="text-xs text-fg-2">Checked in {rec.check_in} · out {rec.check_out}</span></Bar>;
  if (rec?.check_in_at) {
    return (
      <Bar>
        <span className="flex items-center gap-1.5 text-xs text-fg-2"><CheckCircle2 className="size-3.5 text-ok" />In at {rec.check_in}{rec.code_verified && " · verified"}</span>
        <Button size="sm" loading={checkOut.isPending} onClick={() => checkOut.mutate(undefined)}>Check out</Button>
        {err && <p className="w-full text-xs text-bad">{err}</p>}
      </Bar>
    );
  }
  if (!s.location_check) {
    return <Bar><span className="text-xs text-fg-2">Not checked in yet</span>
      <Button size="sm" variant="primary" loading={plain.isPending} onClick={() => plain.mutate(undefined)}>Check in</Button>{err && <p className="w-full text-xs text-bad">{err}</p>}</Bar>;
  }
  return (
    <div className="mt-3 rounded-lg bg-surface-2/70 px-3 py-3">
      {step !== "code" ? (
        <div className="space-y-2">
          <div className="flex items-start gap-2 text-xs text-fg-2"><MapPin className="mt-0.5 size-3.5 shrink-0" />
            <span>Check-in works inside {s.location_name} ({s.radius_m} m). Your location is checked once, now. Then a code is emailed to {s.email ?? "you"}.</span></div>
          {!s.email && <p className="text-xs text-bad">There is no email on your record. Ask your supervisor to mark you present.</p>}
          {s.email_channel === "none" && <p className="text-xs text-bad">Email is not set up yet. Ask your supervisor to mark you present.</p>}
          <Button variant="primary" className="w-full" size="lg" loading={start.isPending} disabled={!s.email || s.email_channel === "none"} onClick={() => start.mutate(undefined)}>
            {step === "locating" ? "Checking your location…" : "Check in"}</Button>
        </div>
      ) : ch && (
        <div className="space-y-2">
          <div className="flex items-start gap-2 text-xs text-fg-2"><Mail className="mt-0.5 size-3.5 shrink-0" />
            <span>You are inside ({ch.distance_m} m from the gate). Code sent to <b>{ch.sent_to}</b>. It works until {dateTime(ch.expires_at).split(", ").pop()}.
</span></div>
          {ch.dev_code && <p className="rounded-md bg-warn-soft px-2 py-1.5 text-xs text-warn">Test system without email: your code is <b className="num">{ch.dev_code}</b>.
            <button className="ml-2 underline" onClick={() => setCode(ch.dev_code!)}>Fill in</button></p>}
          {ch.flags.includes("weak_location") && <Badge tone="warn">Weak location signal · your supervisor will see this</Badge>}
          <div className="flex gap-2">
            <Input aria-label="6-digit code" inputMode="numeric" autoComplete="one-time-code" maxLength={6} autoFocus placeholder="••••••"
              className="h-12 text-center text-2xl tracking-[0.4em]" value={code} onChange={(e) => setCode(e.target.value.replace(/\D/g, "").slice(0, 6))} />
            <Button variant="primary" size="lg" loading={verify.isPending} disabled={code.length !== 6} onClick={() => verify.mutate(undefined)}>Confirm</Button>
          </div>
          <button className="text-xs text-accent disabled:text-muted" disabled={wait > 0 || start.isPending} onClick={() => start.mutate(undefined)}>
            {wait > 0 ? `Send a new code in ${wait} s` : "Send a new code"}</button>
        </div>
      )}
      {err && <p className="mt-2 text-xs text-bad">{err}</p>}
    </div>
  );
}

function Bar({ children }: { children: React.ReactNode }) {
  return <div className="mt-3 flex flex-wrap items-center justify-between gap-3 rounded-lg bg-surface-2/70 px-3 py-2.5">{children}</div>;
}
