import { useQuery } from "@tanstack/react-query";
import { Gauge, Hammer, IndianRupee, Timer } from "lucide-react";
import { useMemo, useState } from "react";
import { Link } from "react-router-dom";
import { DataTable } from "@/components/ui/data-table";
import { Dialog } from "@/components/ui/overlay";
import { ErrorState, PageHeader, Stat } from "@/components/ui/page";
import { Badge, Card, Input, Select, Skeleton } from "@/components/ui/primitives";
import { useAuth } from "@/hooks/auth";
import { api } from "@/lib/api";
import { money } from "@/lib/format";
import { cn } from "@/lib/utils";
import type { EmpBrief } from "@/types/workforce";
import { addDays, dayLabel, DepartmentSelect, hrs, mondayOf, useToday } from "./shared";

export interface WageSummary {
  employee: EmpBrief; daily_wage: string | null; shift_pay_12h: string | null; hourly_rate: string | null; wage_missing: boolean; days_worked: number;
  worked_minutes: number; regular_minutes: number; overtime_minutes: number; regular_pay: string | null; overtime_pay: string | null;
  total_pay: string | null; jobs_done: number; jobs_scrap: number; measured_days: number;
  measured_minutes: number; standard_minutes: number; unmeasured_job_days: number; efficiency_pct: number | null;
}
export interface WageReport {
  date_from: string; date_to: string; rows: WageSummary[];
  totals: { worked_minutes: number; overtime_minutes: number; total_pay: string; overtime_pay: string; jobs_done: number; wage_missing: number; efficiency_pct: number | null };
}
interface WageJob { dc_line_id: string; dc_id: string; dc_number: string; customer_name: string; product_name: string; done: number; scrap: number; target_jobs_per_hour: string | null; standard_minutes: number | null }
interface WageDay {
  date: string; status: string | null; check_in: string | null; check_out: string | null; worked_minutes: number; regular_minutes: number;
  overtime_minutes: number; shifts: { label: string | null; scheduled_minutes: number | null; hourly_rate: string | null }[];
  regular_pay: string | null; overtime_pay: string | null;
  total_pay: string | null; jobs: WageJob[]; jobs_done: number; jobs_scrap: number; standard_minutes: number; measured: boolean;
  not_measured_reason: string | null; efficiency_pct: number | null;
}

type Period = "this_month" | "last_month" | "this_week" | "last_week" | "custom";

function range(p: Period, today: string, custom: { from: string; to: string }): { from: string; to: string } {
  const monthStart = `${today.slice(0, 8)}01`;
  if (p === "this_month") return { from: monthStart, to: today };
  if (p === "last_month") { const end = addDays(monthStart, -1); return { from: `${end.slice(0, 8)}01`, to: end }; }
  if (p === "this_week") return { from: mondayOf(today), to: today };
  if (p === "last_week") return { from: addDays(mondayOf(today), -7), to: addDays(mondayOf(today), -1) };
  return custom;
}

export function Efficiency({ pct, className }: { pct: number | null; className?: string }) {
  if (pct === null) return <span className={cn("text-xs text-muted", className)}>Not measured</span>;
  const tone = pct >= 100 ? "bg-ok" : pct >= 80 ? "bg-warn" : "bg-bad";
  const text = pct >= 100 ? "text-ok" : pct >= 80 ? "text-warn" : "text-bad";
  return (
    <span className={cn("inline-flex items-center gap-2", className)}>
      <span className="hidden h-1.5 w-16 overflow-hidden rounded-full bg-surface-2 sm:block" aria-hidden><span className={cn("block h-full rounded-full", tone)} style={{ width: `${Math.min(100, pct)}%` }} /></span>
      <b className={cn("num", text)}>{pct}%</b>
    </span>
  );
}

const rupees = (v: string | null) => (v === null ? "—" : money(v));

export function WagesPage() {
  const today = useToday();
  const [period, setPeriod] = useState<Period>("this_month");
  const [custom, setCustom] = useState({ from: `${today.slice(0, 8)}01`, to: today });
  const [dept, setDept] = useState("");
  const [open, setOpen] = useState<WageSummary | null>(null);
  const r = range(period, today, custom);
  const signedIn = !!useAuth().user; // the date range depends on the company's time zone
  const q = useQuery({ queryKey: ["wf-wages", r.from, r.to, dept], enabled: signedIn,
    queryFn: () => api.get<WageReport>("/workforce/wages", { date_from: r.from, date_to: r.to, department_id: dept || undefined }) });
  const rows = useMemo(() => [...(q.data?.rows ?? [])].sort((a, b) => b.worked_minutes - a.worked_minutes || a.employee.full_name.localeCompare(b.employee.full_name)), [q.data]);
  const t = q.data?.totals;
  return (
    <div className="space-y-4">
      <PageHeader title="Wages & efficiency"
        description="Pay by the hour worked, at each worker’s 8-hour or 12-hour shift rate (set by the owner). Efficiency: jobs finished against each DC’s jobs-per-hour target."
        actions={<>
          <Select value={period} onChange={(e) => setPeriod(e.target.value as Period)} aria-label="Period" className="w-36">
            <option value="this_month">This month</option><option value="last_month">Last month</option>
            <option value="this_week">This week</option><option value="last_week">Last week</option><option value="custom">Dates…</option>
          </Select>
          {period === "custom" && <>
            <Input type="date" value={custom.from} max={custom.to} onChange={(e) => setCustom({ ...custom, from: e.target.value })} className="w-40" aria-label="From" />
            <Input type="date" value={custom.to} min={custom.from} onChange={(e) => setCustom({ ...custom, to: e.target.value })} className="w-40" aria-label="To" />
          </>}
          <DepartmentSelect value={dept} onChange={setDept} />
        </>} />
      <div className="grid grid-cols-2 gap-3 lg:grid-cols-4">
        {!t ? Array.from({ length: 4 }).map((_, i) => <Skeleton key={i} className="h-[104px] rounded-xl" />) : <>
          <Stat label="Wages" value={money(t.total_pay)} hint={`${money(t.overtime_pay)} of it overtime`} icon={<IndianRupee />} />
          <Stat label="Hours worked" value={hrs(t.worked_minutes)} hint={`${hrs(t.overtime_minutes)} overtime`} icon={<Timer />} />
          <Stat label="Jobs finished" value={t.jobs_done.toLocaleString("en-IN")} icon={<Hammer />} />
          <Stat label="Efficiency" value={t.efficiency_pct === null ? "—" : `${t.efficiency_pct}%`} hint="All measured days together" icon={<Gauge />}
            tone={t.efficiency_pct === null ? undefined : t.efficiency_pct >= 100 ? "ok" : t.efficiency_pct >= 80 ? "warn" : "bad"} />
        </>}
      </div>
      {t && t.wage_missing > 0 && <p className="rounded-lg bg-warn-soft px-3 py-2 text-sm text-warn">{t.wage_missing} worker{t.wage_missing > 1 ? "s have" : " has"} no shift pay yet, so no pay is shown for them. The owner sets it on the user or the employee.</p>}
      {q.error ? <ErrorState error={q.error} onRetry={q.refetch} /> : (
        <Card>
          <DataTable rows={rows} loading={q.isLoading} rowKey={(x) => x.employee.id} onRowClick={(x) => setOpen(x)} columns={[
            { key: "n", header: "Worker", cell: (x) => <div><div className="font-medium">{x.employee.full_name}</div><div className="num text-xs text-muted">{x.employee.employee_code} · {x.employee.department_name}</div></div> },
            { key: "w", header: "Shift pay 8 h / 12 h", align: "right", hideBelow: "md", cell: (x) => x.daily_wage ? <span className="num whitespace-nowrap">{money(x.daily_wage)}<span className="block text-xs text-muted">{x.shift_pay_12h ? money(x.shift_pay_12h) : "12 h not set"}</span></span>
              : x.hourly_rate ? <span className="num text-xs text-muted">{money(x.hourly_rate)}/h</span> : <Badge tone="warn">Not set</Badge> },
            { key: "d", header: "Days", align: "right", hideBelow: "sm", cell: (x) => <span className="num">{x.days_worked}</span> },
            { key: "h", header: "Hours", align: "right", cell: (x) => <span className="num whitespace-nowrap">{hrs(x.worked_minutes)}{x.overtime_minutes > 0 && <span className="block text-xs text-muted">{hrs(x.overtime_minutes)} past shift</span>}</span> },
            { key: "p", header: "Pay", align: "right", cell: (x) => <span className="num whitespace-nowrap"><b>{rupees(x.total_pay)}</b>{x.overtime_pay && Number(x.overtime_pay) > 0 && <span className="block text-xs text-muted">{money(x.overtime_pay)} past shift</span>}</span> },
            { key: "j", header: "Jobs", align: "right", hideBelow: "sm", cell: (x) => <span className="num">{x.jobs_done.toLocaleString("en-IN")}{x.jobs_scrap > 0 && <span className="block text-xs text-bad">{x.jobs_scrap} spoiled</span>}</span> },
            { key: "e", header: "Efficiency", align: "right", cell: (x) => <div className="text-right"><Efficiency pct={x.efficiency_pct} />
              {x.unmeasured_job_days > 0 && <div className="text-[11px] text-muted">{x.unmeasured_job_days} day{x.unmeasured_job_days > 1 ? "s" : ""} not counted</div>}</div> },
          ]} />
        </Card>
      )}
      {open && <WageDetail s={open} from={r.from} to={r.to} onClose={() => setOpen(null)} />}
    </div>
  );
}

function WageDetail({ s, from, to, onClose }: { s: WageSummary; from: string; to: string; onClose: () => void }) {
  const q = useQuery({ queryKey: ["wf-wages", s.employee.id, from, to],
    queryFn: () => api.get<{ summary: WageSummary; days: WageDay[] }>(`/workforce/wages/${s.employee.id}`, { date_from: from, date_to: to }) });
  const x = q.data?.summary ?? s;
  return (
    <Dialog open onOpenChange={(o) => !o && onClose()} size="xl" title={`${s.employee.full_name} · ${dayLabel(from)} – ${dayLabel(to)}`}
      description={x.daily_wage ? `8-hour shift ${money(x.daily_wage)} · 12-hour shift ${x.shift_pay_12h ? money(x.shift_pay_12h) : "not set (8-hour rate per hour)"} · paid by the hour worked`
        : x.hourly_rate ? `${money(x.hourly_rate)} an hour · no shift pay set` : "No shift pay set"}>
      <div className="mb-4 grid grid-cols-2 gap-3 sm:grid-cols-4">
        {([["Pay", rupees(x.total_pay)], ["Hours", `${hrs(x.worked_minutes)}${x.overtime_minutes ? ` (${hrs(x.overtime_minutes)} extra)` : ""}`],
          ["Jobs finished", x.jobs_done.toLocaleString("en-IN")], ["Efficiency", x.efficiency_pct === null ? "—" : `${x.efficiency_pct}%`]] as const).map(([l, v]) => (
          <div key={l} className="rounded-lg border border-line px-3 py-2"><div className="text-xs text-muted">{l}</div><div className="num mt-0.5 text-lg font-semibold">{v}</div></div>
        ))}
      </div>
      {x.efficiency_pct !== null && <p className="mb-3 text-xs text-muted">Earned {hrs(Math.round(x.standard_minutes))} of target time in {hrs(x.measured_minutes)} worked on {x.measured_days} measured day{x.measured_days === 1 ? "" : "s"}.</p>}
      {!q.data ? <Skeleton className="h-40" /> : !q.data.days.length ? <p className="py-6 text-center text-sm text-muted">No attendance or jobs in this period.</p> : (
        <div className="overflow-x-auto">
          <table className="w-full min-w-[720px] text-sm">
            <thead><tr className="border-b border-line text-left text-xs text-muted">
              <th className="py-2 pr-3 font-medium">Day</th><th className="py-2 pr-3 font-medium">In – out</th><th className="py-2 pr-3 text-right font-medium">Hours</th>
              <th className="py-2 pr-3 text-right font-medium">Pay</th><th className="py-2 pr-3 font-medium">Jobs</th><th className="py-2 text-right font-medium">Efficiency</th></tr></thead>
            <tbody>{q.data.days.map((d) => (
              <tr key={d.date} className="border-b border-line align-top last:border-0">
                <td className="py-2 pr-3 whitespace-nowrap">{dayLabel(d.date)}{d.status && d.status !== "present" && <span className="block text-xs capitalize text-muted">{d.status.replace("_", " ")}</span>}</td>
                <td className="num py-2 pr-3 whitespace-nowrap text-fg-2">{d.check_in ?? "—"} – {d.check_out ?? "—"}</td>
                <td className="num py-2 pr-3 text-right whitespace-nowrap">{hrs(d.worked_minutes)}{d.overtime_minutes > 0 && <span className="block text-xs text-muted">{hrs(d.overtime_minutes)} past shift</span>}</td>
                <td className="num py-2 pr-3 text-right whitespace-nowrap">{rupees(d.total_pay)}
                  {d.shifts.filter((sh) => sh.label).map((sh, i) => <span key={i} className="block text-xs text-muted">{sh.label} shift{sh.hourly_rate ? ` · ${money(sh.hourly_rate)}/h` : ""}</span>)}</td>
                <td className="py-2 pr-3">{d.jobs.length === 0 ? <span className="text-xs text-muted">None logged</span> : d.jobs.map((j) => (
                  <div key={j.dc_line_id} className="text-xs"><Link to={`/jobwork/dcs/${j.dc_id}`} className="font-medium hover:underline">DC {j.dc_number}</Link> · {j.product_name}: <b className="num">{j.done}</b>
                    <span className="text-muted">{j.target_jobs_per_hour ? ` (target ${Number(j.target_jobs_per_hour)}/h)` : " (no target)"}</span>{j.scrap > 0 && <span className="text-bad"> · {j.scrap} spoiled</span>}</div>))}</td>
                <td className="py-2 text-right">{d.measured ? <Efficiency pct={d.efficiency_pct} /> : d.not_measured_reason ? <span className="text-xs text-muted">{d.not_measured_reason}</span> : <span className="text-xs text-muted">—</span>}</td>
              </tr>
            ))}</tbody>
          </table>
        </div>
      )}
    </Dialog>
  );
}
