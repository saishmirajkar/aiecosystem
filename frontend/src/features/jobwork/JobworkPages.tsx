import { useQuery } from "@tanstack/react-query";
import { ArrowRight, CircleAlert, ClipboardList, PackageCheck, Plus, Printer, Timer, Trash2, Truck, Users } from "lucide-react";
import { useMemo, useState, type ReactNode } from "react";
import { Link, useNavigate, useParams, useSearchParams } from "react-router-dom";
import { DataTable } from "@/components/ui/data-table";
import { ConfirmDialog, Dialog, Tabs, TabsContent, TabsList, TabsTrigger } from "@/components/ui/overlay";
import { EmptyState, ErrorState, PageHeader, SearchInput, Stat } from "@/components/ui/page";
import { Badge, Button, buttonVariants, Card, CardHeader, Checkbox, Field, Input, Select, Skeleton, Textarea } from "@/components/ui/primitives";
import { useAuth } from "@/hooks/auth";
import { useDebounced } from "@/hooks/data";
import { useAction } from "@/hooks/mutation";
import { api } from "@/lib/api";
import { date, dateTime, qty, today } from "@/lib/format";
import { cn, newIdempotencyKey } from "@/lib/utils";
import type { Page } from "@/types/api";
import type { Challan, Dc, DcDetail, DcLine, DcTotals, JobCustomer, JobDashboard, JobLogRow, JobProduct, OpenLine, OutputReport } from "@/types/jobwork";
import type { Employee } from "@/types/workforce";

// ------------------------------------------------------------------ shared
export const useCustomers = () => useQuery({ queryKey: ["jw-customers"], queryFn: () => api.get<JobCustomer[]>("/jobwork/customers"), staleTime: 60_000 });
export const useJobProducts = (customerId?: string) =>
  useQuery({ queryKey: ["jw-products", customerId ?? ""], queryFn: () => api.get<JobProduct[]>("/jobwork/products", { customer_id: customerId }), staleTime: 60_000 });
export const useOpenLines = (customerId?: string, forDispatch = false) =>
  useQuery({ queryKey: ["jw-open-lines", customerId ?? "", forDispatch], queryFn: () => api.get<OpenLine[]>("/jobwork/open-lines", { customer_id: customerId, for_dispatch: forDispatch }) });

const JW_KEYS = [["jw-dash"], ["jw-dcs"], ["jw-dc"], ["jw-open-lines"], ["jw-logs"], ["jw-challans"], ["jw-me"], ["jw-output"]];

const SEG = [
  { key: "dispatched", label: "Dispatched", cls: "bg-ok" },
  { key: "ready", label: "Ready to send", cls: "bg-info" },
  { key: "lost", label: "Scrap / returned", cls: "bg-bad" },
  { key: "to_make", label: "Still to make", cls: "bg-surface-2" },
] as const;

/** The DC balance as one bar: dispatched + ready + scrap/returned + still to make = received. */
export function DcBar({ t, legend = false, className }: { t: DcTotals; legend?: boolean; className?: string }) {
  const parts = { dispatched: t.dispatched, ready: t.ready, lost: t.scrapped + t.returned, to_make: t.to_make };
  const total = Math.max(1, t.jobs_expected);
  return (
    <div className={className}>
      <div className="flex h-2.5 w-full overflow-hidden rounded-full bg-surface-2" role="img"
        aria-label={`${t.dispatched} dispatched, ${t.ready} ready, ${parts.lost} scrap or returned, ${t.to_make} still to make, of ${t.jobs_expected}`}>
        {SEG.map((s) => parts[s.key] > 0 && <div key={s.key} className={cn("h-full", s.cls)} style={{ width: `${(100 * parts[s.key]) / total}%` }} />)}
      </div>
      {legend && (
        <div className="mt-2 flex flex-wrap gap-x-4 gap-y-1 text-xs text-fg-2">
          {SEG.map((s) => <span key={s.key} className="inline-flex items-center gap-1.5"><span className={cn("size-2.5 rounded-sm border border-line", s.cls)} />
            {s.label} <b className="num">{parts[s.key]}</b></span>)}
        </div>
      )}
    </div>
  );
}

function DcStatus({ dc }: { dc: Pick<Dc, "status" | "totals"> }) {
  if (dc.status === "closed") return <Badge tone="ok">Closed</Badge>;
  if (dc.totals.ready > 0) return <Badge tone="info">{dc.totals.ready} ready</Badge>;
  return <Badge tone="neutral">Open</Badge>;
}

function n(v: number) { return <span className="num">{v.toLocaleString()}</span>; }

// ------------------------------------------------------------------ owner overview
export function JobworkHomePage() {
  const { can } = useAuth();
  const q = useQuery({ queryKey: ["jw-dash"], queryFn: () => api.get<JobDashboard>("/jobwork/dashboard"), refetchInterval: 60_000 });
  if (q.error) return <ErrorState error={q.error} onRetry={q.refetch} />;
  const d = q.data;
  return (
    <div>
      <PageHeader title="Overview" description="Customer DCs in the shop, today's output and what is ready to go back."
        actions={<>
          {can("jobwork.inward") && <Link className={buttonVariants({ variant: "primary" })} to="/jobwork/inward"><Plus />Inward DC</Link>}
          {can("jobwork.dispatch") && <Link className={buttonVariants()} to="/jobwork/dispatch/new"><Truck />Dispatch</Link>}
        </>} />
      {!d ? <Skeleton className="h-96" /> : <>
        <div className="grid grid-cols-2 gap-3 lg:grid-cols-4">
          <Stat label="Open DCs" value={d.open_dcs} icon={<ClipboardList />} to="/jobwork/dcs?status=open" />
          <Stat label="Jobs to make" value={d.jobs_to_make.toLocaleString()} icon={<Timer />} />
          <Stat label="Ready to dispatch" value={d.ready_to_dispatch.toLocaleString()} icon={<PackageCheck />} tone={d.ready_to_dispatch ? "ok" : undefined}
            to={can("jobwork.dispatch") ? "/jobwork/dispatch/new" : undefined} />
          <Stat label="Oldest open DC" value={d.oldest_open ? `${d.oldest_open.days} d` : "—"} tone={d.oldest_open && d.oldest_open.days > 30 ? "warn" : undefined}
            hint={d.oldest_open ? `DC ${d.oldest_open.dc_number} · ${d.oldest_open.customer_name}` : "Nothing open"}
            to={d.oldest_open ? `/jobwork/dcs/${d.oldest_open.id}` : undefined} />
        </div>

        <div className="mt-5 grid gap-5 lg:grid-cols-5">
          <Card className="lg:col-span-3">
            <CardHeader title="Open DCs" description="Oldest first" actions={<Link to="/jobwork/dcs" className="text-xs text-accent">All DCs</Link>} />
            {d.dcs.length === 0 ? <p className="px-5 py-8 text-sm text-muted">No open DCs.</p> : (
              <ul className="divide-y divide-line">
                {d.dcs.map((dc) => (
                  <li key={dc.id}>
                    <Link to={`/jobwork/dcs/${dc.id}`} className="block px-5 py-3 hover:bg-surface-2/50">
                      <div className="flex items-baseline justify-between gap-3">
                        <span className="font-medium">DC {dc.dc_number} <span className="font-normal text-muted">· {dc.customer.name}</span></span>
                        <span className="num shrink-0 text-xs text-muted">{dc.totals.to_make} to make · {dc.age_days} d</span>
                      </div>
                      <div className="mt-0.5 truncate text-xs text-fg-2">{dc.lines.map((l) => l.product.name).join(", ")}</div>
                      <DcBar t={dc.totals} className="mt-2" />
                    </Link>
                  </li>
                ))}
              </ul>
            )}
            <div className="border-t border-line px-5 py-3"><DcBar t={sumTotals(d.dcs)} legend className="[&>div:first-child]:hidden" /></div>
          </Card>

          <div className="space-y-5 lg:col-span-2">
            <Card>
              <CardHeader title={`Today's output · ${d.today.done.toLocaleString()} jobs`}
                description={d.today.scrap ? `${d.today.scrap} spoiled` : "By worker"} actions={<Link to="/jobwork/work-log" className="text-xs text-accent">Work log</Link>} />
              {d.today.by_worker.length === 0 ? <p className="px-5 py-6 text-sm text-muted">Nothing logged yet today.</p> : (
                <ul className="divide-y divide-line">
                  {d.today.by_worker.map((w) => (
                    <li key={w.employee.id} className="flex items-center justify-between gap-3 px-5 py-2.5">
                      <div className="min-w-0"><div className="truncate text-sm font-medium">{w.employee.full_name}</div>
                        <div className="truncate text-xs text-muted">DC {w.dcs.join(", ")}{!w.checked_in && <span className="text-warn"> · no check-in</span>}</div></div>
                      <span className="num text-lg font-semibold">{w.done}</span>
                    </li>
                  ))}
                </ul>
              )}
            </Card>
            <Card className="p-5">
              <div className="flex items-center justify-between"><span className="text-xs font-medium uppercase tracking-wider text-muted">Attendance today</span><Users className="size-4 text-muted" /></div>
              <div className="num mt-3 text-[26px] font-medium leading-none">{d.attendance.checked_in}<span className="text-base text-muted"> / {d.attendance.scheduled} checked in</span></div>
              {(d.attendance.flagged > 0 || d.today.logged_without_check_in > 0) && (
                <ul className="mt-3 space-y-1 text-xs text-warn">
                  {d.attendance.flagged > 0 && <li className="flex gap-1.5"><CircleAlert className="size-3.5 shrink-0" />{d.attendance.flagged} check-in{d.attendance.flagged > 1 ? "s" : ""} flagged (weak location or shared phone)</li>}
                  {d.today.logged_without_check_in > 0 && <li className="flex gap-1.5"><CircleAlert className="size-3.5 shrink-0" />{d.today.logged_without_check_in} worker{d.today.logged_without_check_in > 1 ? "s" : ""} logged work without checking in</li>}
                </ul>
              )}
              {can("workforce.view") && <Link to="/workforce/attendance" className="mt-3 inline-block text-xs text-accent">Open attendance</Link>}
            </Card>
            <Card>
              <CardHeader title="Recent dispatches" actions={<Link to="/jobwork/dispatch" className="text-xs text-accent">All challans</Link>} />
              {d.recent_challans.length === 0 ? <p className="px-5 py-6 text-sm text-muted">No challans yet.</p> : (
                <ul className="divide-y divide-line">
                  {d.recent_challans.map((c) => (
                    <li key={c.id}><Link to={`/jobwork/challans/${c.id}`} className="flex items-center justify-between gap-3 px-5 py-2.5 hover:bg-surface-2/50">
                      <div className="min-w-0"><div className="num text-sm font-medium">{c.number}</div>
                        <div className="truncate text-xs text-muted">{c.customer_name} · DC {c.dc_numbers.join(", ")} · {date(c.challan_date)}</div></div>
                      <span className="num text-sm">{c.total_ok}</span></Link></li>
                  ))}
                </ul>
              )}
            </Card>
          </div>
        </div>
      </>}
    </div>
  );
}

function sumTotals(dcs: Dc[]): DcTotals {
  const t: DcTotals = { jobs_expected: 0, finished: 0, scrapped: 0, dispatched: 0, returned: 0, to_make: 0, ready: 0 };
  for (const d of dcs) for (const k of Object.keys(t) as (keyof DcTotals)[]) t[k] += d.totals[k];
  return t;
}

// ------------------------------------------------------------------ DC tracker
export function DcListPage() {
  const { can } = useAuth();
  const navigate = useNavigate();
  const [sp, setSp] = useSearchParams();
  const status = sp.get("status") ?? "open";
  const [search, setSearch] = useState("");
  const q = useDebounced(search);
  const [page, setPage] = useState(1);
  const list = useQuery({ queryKey: ["jw-dcs", status, q, page], queryFn: () => api.get<Page<Dc>>("/jobwork/dcs", { status: status === "all" ? undefined : status, q, page }) });
  return (
    <div>
      <PageHeader title="DC tracker" description="Every customer DC: received, finished, dispatched and what is left."
        actions={can("jobwork.inward") && <Link className={buttonVariants({ variant: "primary" })} to="/jobwork/inward"><Plus />Inward DC</Link>} />
      <Card>
        <div className="flex flex-col gap-3 border-b border-line p-3 sm:flex-row sm:items-center">
          <SearchInput value={search} onChange={(v) => { setSearch(v); setPage(1); }} placeholder="DC number, customer or product…" className="sm:max-w-sm" />
          <div className="flex gap-1">
            {["open", "closed", "all"].map((s) => (
              <Button key={s} size="sm" variant={status === s ? "primary" : "ghost"} onClick={() => { setSp(s === "open" ? {} : { status: s }); setPage(1); }}>
                {s[0]!.toUpperCase() + s.slice(1)}</Button>
            ))}
          </div>
        </div>
        <DataTable rows={list.data?.items} loading={list.isLoading} error={list.error} onRetry={list.refetch} rowKey={(r) => r.id}
          onRowClick={(r) => navigate(`/jobwork/dcs/${r.id}`)} page={page} pageSize={list.data?.page_size} total={list.data?.total} onPage={setPage}
          empty={<EmptyState title={status === "open" ? "No open DCs" : "No DCs found"} description="Inward a customer DC to start tracking it." />}
          columns={[
            { key: "dc", header: "DC", cell: (r) => <div><div className="font-medium">DC {r.dc_number}</div><div className="text-xs text-muted">{r.customer.name}</div></div> },
            { key: "product", header: "Product", hideBelow: "md", cell: (r) => <span className="text-fg-2">{r.lines.map((l) => l.product.name).join(", ")}</span> },
            { key: "in", header: "Received", hideBelow: "lg", cell: (r) => <span className="num text-fg-2">{date(r.received_on)}</span> },
            { key: "bar", header: "Progress", className: "w-[28%]", cell: (r) => <DcBar t={r.totals} /> },
            { key: "qty", header: "In / sent / left", align: "right", cell: (r) => <span className="num whitespace-nowrap">{r.totals.jobs_expected} / {r.totals.dispatched} / <b>{r.totals.to_make + r.totals.ready}</b></span> },
            { key: "st", header: "Status", align: "right", cell: (r) => <DcStatus dc={r} /> },
          ]} />
      </Card>
    </div>
  );
}

export function DcDetailPage() {
  const { id } = useParams();
  const { can } = useAuth();
  const navigate = useNavigate();
  const q = useQuery({ queryKey: ["jw-dc", id], queryFn: () => api.get<DcDetail>(`/jobwork/dcs/${id}`) });
  const [fix, setFix] = useState<DcLine | null>(null);
  const [target, setTarget] = useState<DcLine | null>(null);
  const [del, setDel] = useState(false);
  const remove = useAction(() => api.del(`/jobwork/dcs/${id}`), { success: "DC deleted", invalidate: JW_KEYS, onSuccess: () => navigate("/jobwork/dcs") });
  if (q.error) return <ErrorState error={q.error} onRetry={q.refetch} />;
  if (!q.data) return <Skeleton className="h-96" />;
  const d = q.data;
  const untouched = d.logs.length === 0 && d.challans.length === 0;
  return (
    <div>
      <PageHeader breadcrumb={[{ label: "DC tracker", to: "/jobwork/dcs" }]}
        title={<span className="flex items-center gap-3">DC {d.dc_number} <DcStatus dc={d} /></span>}
        description={`${d.customer.name} · received ${date(d.received_on)}${d.dc_date ? ` · DC date ${date(d.dc_date)}` : ""}${d.vehicle_no ? ` · ${d.vehicle_no}` : ""}`}
        actions={<>
          {can("jobwork.dispatch") && d.status === "open" && d.totals.ready + d.totals.to_make > 0 &&
            <Link className={buttonVariants({ variant: "primary" })} to={`/jobwork/dispatch/new?customer=${d.customer.id}&dc=${d.id}`}><Truck />Dispatch</Link>}
          {can("jobwork.inward") && untouched && <Button variant="ghost" onClick={() => setDel(true)}><Trash2 />Delete</Button>}
        </>} />

      <Card className="p-5">
        <div className="grid grid-cols-2 gap-4 sm:grid-cols-5">
          {([["Received", d.totals.jobs_expected], ["Finished", d.totals.finished], ["Dispatched", d.totals.dispatched],
            ["Scrap / returned", d.totals.scrapped + d.totals.returned], ["Still to make", d.totals.to_make]] as const).map(([l, v]) => (
            <div key={l}><div className="text-xs text-muted">{l}</div><div className="num mt-1 text-2xl font-semibold">{v.toLocaleString()}</div></div>
          ))}
        </div>
        <DcBar t={d.totals} legend className="mt-4" />
        {d.notes && <p className="mt-4 whitespace-pre-line text-sm text-fg-2">{d.notes}</p>}
      </Card>

      <Card className="mt-5">
        <CardHeader title="Items on this DC" description="Raw material in, final product out. Counts are in jobs." />
        <DataTable rows={d.lines} rowKey={(r) => r.id} dense columns={[
          { key: "p", header: "Final product", cell: (r) => <div><div className="font-medium">{r.product.name}</div><div className="text-xs text-muted">{r.raw_material ?? r.product.code}</div></div> },
          { key: "q", header: "Received", align: "right", cell: (r) => <span className="num">{qty(r.qty_received)} {r.unit}{String(r.jobs_expected) !== String(Number(r.qty_received)) && <span className="text-muted"> = {r.jobs_expected} jobs</span>}</span> },
          { key: "f", header: "Finished", align: "right", cell: (r) => n(r.finished) },
          { key: "d", header: "Sent", align: "right", cell: (r) => n(r.dispatched) },
          { key: "r", header: "Ready", align: "right", cell: (r) => n(r.ready) },
          { key: "s", header: "Scrap / ret.", align: "right", hideBelow: "sm", cell: (r) => n(r.scrapped + r.returned) },
          { key: "m", header: "To make", align: "right", cell: (r) => <b className="num">{r.to_make}</b> },
          { key: "t", header: "Target / hour", align: "right", cell: (r) => can("jobwork.targets")
            ? <Button size="sm" variant="ghost" onClick={() => setTarget(r)} aria-label={`Set target for ${r.product.name}`}><span className="num">{r.target_jobs_per_hour ? `${qty(r.target_jobs_per_hour)} jobs` : "Set target"}</span></Button>
            : <span className="num text-fg-2">{r.target_jobs_per_hour ? `${qty(r.target_jobs_per_hour)} jobs` : "—"}</span> },
          ...(can("jobwork.inward") ? [{ key: "x", header: "", align: "right" as const, cell: (r: DcLine) => <Button size="sm" variant="ghost" onClick={() => setFix(r)}>Correct</Button> }] : []),
        ]} />
      </Card>

      <div className="mt-5 grid gap-5 lg:grid-cols-2">
        <Card>
          <CardHeader title="Who worked on it" description="Jobs finished per worker on this DC" />
          {d.workers.length === 0 ? <p className="px-5 py-6 text-sm text-muted">No work logged yet.</p> : (
            <ul className="divide-y divide-line">{d.workers.map((w) => (
              <li key={w.employee.id} className="flex items-center justify-between px-5 py-2.5">
                <div><div className="text-sm font-medium">{w.employee.full_name}</div><div className="text-xs text-muted">{w.days} day{w.days > 1 ? "s" : ""} · last {date(w.last_date)}{w.scrap ? ` · ${w.scrap} spoiled` : ""}</div></div>
                <span className="num text-lg font-semibold">{w.done}</span></li>))}</ul>
          )}
        </Card>
        <Card>
          <CardHeader title="Dispatches against this DC" />
          {d.challans.length === 0 ? <p className="px-5 py-6 text-sm text-muted">Nothing dispatched yet.</p> : (
            <ul className="divide-y divide-line">{d.challans.map((c) => (
              <li key={c.id}><Link to={`/jobwork/challans/${c.id}`} className="flex items-center justify-between px-5 py-2.5 hover:bg-surface-2/50">
                <div><div className={cn("num text-sm font-medium", c.status === "cancelled" && "line-through text-muted")}>{c.number}</div>
                  <div className="text-xs text-muted">{date(c.challan_date)}{c.qty_returned ? ` · ${c.qty_returned} returned unworked` : ""}{c.status === "cancelled" ? " · cancelled" : ""}</div></div>
                <span className="num">{c.qty_ok}</span></Link></li>))}</ul>
          )}
        </Card>
      </div>

      <Card className="mt-5">
        <CardHeader title="Daily entries" description="Most recent first" />
        <LogTable rows={d.logs} hideDc />
      </Card>

      {fix && <CorrectLineDialog line={fix} onClose={() => setFix(null)} />}
      {target && <TargetDialog line={target} onClose={() => setTarget(null)} />}
      <ConfirmDialog open={del} onOpenChange={setDel} title={`Delete DC ${d.dc_number}?`} tone="danger" confirmLabel="Delete"
        description="Only possible while nothing has been logged or dispatched on it." loading={remove.isPending} onConfirm={() => remove.mutate(undefined)} />
    </div>
  );
}

/** Super admin: how many jobs one worker should finish in an hour on this item. Used for efficiency. */
function TargetDialog({ line, onClose }: { line: DcLine; onClose: () => void }) {
  const [v, setV] = useState(line.target_jobs_per_hour ? String(Number(line.target_jobs_per_hour)) : "");
  const save = useAction(() => api.put(`/jobwork/dc-lines/${line.id}/target`, { target_jobs_per_hour: v.trim() ? v.trim() : null }),
    { success: v.trim() ? "Target saved" : "Target cleared", invalidate: [...JW_KEYS, ["wf-wages"]], onSuccess: onClose });
  const minutes = Number(v) > 0 ? 60 / Number(v) : null;
  return (
    <Dialog open onOpenChange={(o) => !o && onClose()} title={`Target for ${line.product.name}`}
      description="How many jobs one worker should finish in an hour on this item. Efficiency compares what each worker finishes with this."
      footer={<><Button onClick={onClose}>Cancel</Button><Button variant="primary" loading={save.isPending} disabled={!!v && !(Number(v) > 0)} onClick={() => save.mutate(undefined)}>Save</Button></>}>
      <Field label="Jobs per hour" htmlFor="tg" hint={minutes ? `About ${minutes >= 1 ? `${Number(minutes.toFixed(1))} min` : `${Math.round(minutes * 60)} s`} a job. Leave empty to clear.` : "Leave empty to clear."}>
        <Input id="tg" type="number" min={0} step="0.5" inputMode="decimal" value={v} onChange={(e) => setV(e.target.value)} />
      </Field>
    </Dialog>
  );
}

function CorrectLineDialog({ line, onClose }: { line: DcLine; onClose: () => void }) {
  const [f, setF] = useState({ qty_received: String(Number(line.qty_received)), jobs_expected: String(line.jobs_expected), reason: "" });
  const save = useAction(() => api.patch(`/jobwork/dc-lines/${line.id}`, { qty_received: f.qty_received, jobs_expected: Number(f.jobs_expected) || null, reason: f.reason }),
    { success: "Quantity corrected", invalidate: JW_KEYS, onSuccess: onClose });
  return (
    <Dialog open onOpenChange={(o) => !o && onClose()} title={`Correct ${line.product.name}`} description="For a mistyped quantity. It cannot go below what is already logged or sent back."
      footer={<><Button onClick={onClose}>Cancel</Button><Button variant="primary" loading={save.isPending} disabled={f.reason.trim().length < 3} onClick={() => save.mutate(undefined)}>Save</Button></>}>
      <div className="grid grid-cols-2 gap-3">
        <Field label={`Received (${line.unit})`} htmlFor="cq"><Input id="cq" inputMode="decimal" value={f.qty_received} onChange={(e) => setF({ ...f, qty_received: e.target.value })} /></Field>
        <Field label="Jobs" htmlFor="cj"><Input id="cj" inputMode="numeric" value={f.jobs_expected} onChange={(e) => setF({ ...f, jobs_expected: e.target.value })} /></Field>
      </div>
      <Field label="Reason" htmlFor="cr" className="mt-3"><Textarea id="cr" value={f.reason} onChange={(e) => setF({ ...f, reason: e.target.value })} /></Field>
    </Dialog>
  );
}

// ------------------------------------------------------------------ inward
interface LineDraft { product_id: string; qty_received: string; jobs_expected: string; target: string }

export function InwardPage() {
  const navigate = useNavigate();
  const { can } = useAuth();
  const canTarget = can("jobwork.targets");
  const customers = useCustomers();
  const [key] = useState(newIdempotencyKey);
  const [f, setF] = useState({ customer_id: "", dc_number: "", dc_date: today(), received_on: today(), vehicle_no: "", notes: "" });
  const [lines, setLines] = useState<LineDraft[]>([{ product_id: "", qty_received: "", jobs_expected: "", target: "" }]);
  const products = useJobProducts(f.customer_id || undefined);
  const [adding, setAdding] = useState<"customer" | "product" | null>(null);
  const byId = useMemo(() => new Map((products.data ?? []).map((p) => [p.id, p])), [products.data]);
  const save = useAction(() => api.post<Dc>("/jobwork/dcs", {
    ...f, dc_date: f.dc_date || null, vehicle_no: f.vehicle_no || null, notes: f.notes || null,
    lines: lines.filter((l) => l.product_id).map((l) => ({ product_id: l.product_id, qty_received: l.qty_received, jobs_expected: l.jobs_expected ? Number(l.jobs_expected) : null,
      ...(canTarget && l.target ? { target_jobs_per_hour: l.target } : {}) })),
  }, key), { success: (d) => `DC ${d.dc_number} recorded`, invalidate: JW_KEYS, onSuccess: (d) => navigate(`/jobwork/dcs/${d.id}`) });
  const valid = f.customer_id && f.dc_number.trim() && lines.some((l) => l.product_id && Number(l.qty_received) > 0);
  const jobsFor = (l: LineDraft) => {
    const p = byId.get(l.product_id);
    if (l.jobs_expected) return Number(l.jobs_expected);
    return p && Number(l.qty_received) > 0 ? Math.floor(Number(l.qty_received) * Number(p.jobs_per_unit)) : null;
  };
  return (
    <div className="mx-auto max-w-3xl">
      <PageHeader breadcrumb={[{ label: "DC tracker", to: "/jobwork/dcs" }]} title="Inward DC"
        description="Customer material arriving. Type the DC number exactly as printed on their challan; every dispatch will quote it." />
      <Card className="p-5">
        <div className="grid gap-4 sm:grid-cols-2">
          <Field label="Customer" htmlFor="in-c" required>
            <div className="flex gap-2">
              <Select id="in-c" value={f.customer_id} onChange={(e) => setF({ ...f, customer_id: e.target.value })}>
                <option value="">Choose customer</option>
                {customers.data?.map((c) => <option key={c.id} value={c.id}>{c.name}</option>)}
              </Select>
              <Button variant="ghost" size="icon" aria-label="New customer" onClick={() => setAdding("customer")}><Plus /></Button>
            </div>
          </Field>
          <Field label="Customer DC number" htmlFor="in-dc" required hint="As printed on their challan, e.g. 001">
            <Input id="in-dc" value={f.dc_number} onChange={(e) => setF({ ...f, dc_number: e.target.value })} autoComplete="off" /></Field>
          <Field label="DC date" htmlFor="in-dd"><Input id="in-dd" type="date" value={f.dc_date} onChange={(e) => setF({ ...f, dc_date: e.target.value })} /></Field>
          <Field label="Received on" htmlFor="in-rd"><Input id="in-rd" type="date" max={today()} value={f.received_on} onChange={(e) => setF({ ...f, received_on: e.target.value })} /></Field>
          <Field label="Vehicle number" htmlFor="in-v"><Input id="in-v" value={f.vehicle_no} onChange={(e) => setF({ ...f, vehicle_no: e.target.value })} /></Field>
        </div>

        <div className="mt-6 flex items-center justify-between"><h3 className="text-sm font-semibold">Material</h3>
          <Button size="sm" variant="ghost" onClick={() => setAdding("product")}><Plus />New product</Button></div>
        <div className="mt-2 space-y-3">
          {lines.map((l, i) => {
            const p = byId.get(l.product_id);
            const jobs = jobsFor(l);
            return (
              <div key={i} className={cn("grid gap-3 rounded-lg border border-line p-3 sm:items-end", canTarget ? "sm:grid-cols-[1fr_7rem_6rem_6rem_auto]" : "sm:grid-cols-[1fr_8rem_7rem_auto]")}>
                <Field label="Final product" htmlFor={`in-p${i}`}>
                  <Select id={`in-p${i}`} value={l.product_id} onChange={(e) => {
                    const np = byId.get(e.target.value);
                    setLines(lines.map((x, j) => (j === i ? { ...x, product_id: e.target.value, target: np?.target_jobs_per_hour ? String(Number(np.target_jobs_per_hour)) : "" } : x)));
                  }}>
                    <option value="">{f.customer_id ? "Choose product" : "Choose the customer first"}</option>
                    {products.data?.map((pp) => <option key={pp.id} value={pp.id}>{pp.name}{pp.raw_material ? ` (from ${pp.raw_material})` : ""}</option>)}
                  </Select>
                </Field>
                <Field label={`Quantity${p ? ` (${p.unit})` : ""}`} htmlFor={`in-q${i}`}>
                  <Input id={`in-q${i}`} inputMode="decimal" value={l.qty_received} onChange={(e) => setLines(lines.map((x, j) => (j === i ? { ...x, qty_received: e.target.value } : x)))} /></Field>
                <Field label="Jobs" htmlFor={`in-j${i}`} hint={p && Number(p.jobs_per_unit) !== 1 ? `${qty(p.jobs_per_unit)} per ${p.unit}` : undefined}>
                  <Input id={`in-j${i}`} inputMode="numeric" placeholder={jobs ? String(jobs) : ""} value={l.jobs_expected}
                    onChange={(e) => setLines(lines.map((x, j) => (j === i ? { ...x, jobs_expected: e.target.value } : x)))} /></Field>
                {canTarget && <Field label="Jobs / hour" htmlFor={`in-t${i}`} hint={p?.target_jobs_per_hour && l.target === String(Number(p.target_jobs_per_hour)) ? "From product" : undefined}>
                  <Input id={`in-t${i}`} type="number" min={0} inputMode="decimal" placeholder="Target" value={l.target}
                    onChange={(e) => setLines(lines.map((x, j) => (j === i ? { ...x, target: e.target.value } : x)))} /></Field>}
                <Button variant="ghost" size="icon" aria-label="Remove line" disabled={lines.length === 1} onClick={() => setLines(lines.filter((_, j) => j !== i))}><Trash2 /></Button>
              </div>
            );
          })}
          <Button size="sm" onClick={() => setLines([...lines, { product_id: "", qty_received: "", jobs_expected: "", target: "" }])}><Plus />Another item on this DC</Button>
        </div>
        <Field label="Notes" htmlFor="in-n" className="mt-5"><Textarea id="in-n" value={f.notes} onChange={(e) => setF({ ...f, notes: e.target.value })} /></Field>
        <div className="mt-5 flex justify-end gap-2">
          <Button onClick={() => navigate(-1)}>Cancel</Button>
          <Button variant="primary" loading={save.isPending} disabled={!valid} onClick={() => save.mutate(undefined)}>Save DC</Button>
        </div>
      </Card>
      {adding === "customer" && <CustomerDialog onClose={() => setAdding(null)} onSaved={(c) => setF({ ...f, customer_id: c.id })} />}
      {adding === "product" && <ProductDialog customerId={f.customer_id || undefined} onClose={() => setAdding(null)}
        onSaved={(p) => { const i = lines.findIndex((l) => !l.product_id); setLines(lines.map((x, j) => (j === (i < 0 ? lines.length - 1 : i) ? { ...x, product_id: p.id } : x))); }} />}
    </div>
  );
}

// ------------------------------------------------------------------ customers & products
function codeFrom(name: string) { return name.toUpperCase().replace(/[^A-Z0-9]+/g, "").slice(0, 10) || "C"; }

export function CustomerDialog({ customer, onClose, onSaved }: { customer?: JobCustomer; onClose: () => void; onSaved?: (c: JobCustomer) => void }) {
  const [f, setF] = useState({ code: customer?.code ?? "", name: customer?.name ?? "", gstin: customer?.gstin ?? "", address: customer?.address ?? "",
    contact_name: customer?.contact_name ?? "", phone: customer?.phone ?? "" });
  const body = { name: f.name, gstin: f.gstin || null, address: f.address || null, contact_name: f.contact_name || null, phone: f.phone || null };
  const save = useAction(() => (customer ? api.patch<JobCustomer>(`/jobwork/customers/${customer.id}`, body)
    : api.post<JobCustomer>("/jobwork/customers", { ...body, code: f.code || codeFrom(f.name) })),
  { success: "Customer saved", invalidate: [["jw-customers"]], onSuccess: (c) => { onSaved?.(c); onClose(); } });
  return (
    <Dialog open onOpenChange={(o) => !o && onClose()} title={customer ? "Edit customer" : "New customer"}
      footer={<><Button onClick={onClose}>Cancel</Button><Button variant="primary" loading={save.isPending} disabled={!f.name.trim()} onClick={() => save.mutate(undefined)}>Save</Button></>}>
      <div className="grid gap-3 sm:grid-cols-2">
        <Field label="Name" htmlFor="cu-n" required><Input id="cu-n" value={f.name} onChange={(e) => setF({ ...f, name: e.target.value })} autoFocus /></Field>
        <Field label="Short code" htmlFor="cu-c" hint={customer ? undefined : "Leave empty to make one from the name"}>
          <Input id="cu-c" value={f.code} disabled={!!customer} placeholder={f.name ? codeFrom(f.name) : ""} onChange={(e) => setF({ ...f, code: e.target.value })} /></Field>
        <Field label="GSTIN" htmlFor="cu-g"><Input id="cu-g" value={f.gstin} onChange={(e) => setF({ ...f, gstin: e.target.value })} /></Field>
        <Field label="Phone" htmlFor="cu-p"><Input id="cu-p" value={f.phone} onChange={(e) => setF({ ...f, phone: e.target.value })} /></Field>
        <Field label="Contact person" htmlFor="cu-cp"><Input id="cu-cp" value={f.contact_name} onChange={(e) => setF({ ...f, contact_name: e.target.value })} /></Field>
        <Field label="Address (printed on challans)" htmlFor="cu-a" className="sm:col-span-2"><Textarea id="cu-a" value={f.address} onChange={(e) => setF({ ...f, address: e.target.value })} /></Field>
      </div>
    </Dialog>
  );
}

export function ProductDialog({ product, customerId, onClose, onSaved }: { product?: JobProduct; customerId?: string; onClose: () => void; onSaved?: (p: JobProduct) => void }) {
  const customers = useCustomers();
  const canTarget = useAuth().can("jobwork.targets");
  const [f, setF] = useState({ code: product?.code ?? "", name: product?.name ?? "", customer_id: product?.customer_id ?? customerId ?? "",
    raw_material: product?.raw_material ?? "", unit: product?.unit ?? "PCS", jobs_per_unit: product ? String(Number(product.jobs_per_unit)) : "1", drawing_no: product?.drawing_no ?? "",
    target: product?.target_jobs_per_hour ? String(Number(product.target_jobs_per_hour)) : "" });
  const [applyOpen, setApplyOpen] = useState(true);
  const targetChanged = !!product && Number(f.target || 0) !== Number(product.target_jobs_per_hour ?? 0);
  const body = { name: f.name, customer_id: f.customer_id || null, raw_material: f.raw_material || null, unit: f.unit || "PCS",
    jobs_per_unit: f.jobs_per_unit || "1", drawing_no: f.drawing_no || null,
    ...(canTarget ? { target_jobs_per_hour: f.target || null } : {}),
    ...(canTarget && targetChanged && f.target && applyOpen ? { apply_target_to_open_dcs: true } : {}) };
  const save = useAction(() => (product ? api.patch<JobProduct>(`/jobwork/products/${product.id}`, body)
    : api.post<JobProduct>("/jobwork/products", { ...body, code: f.code || codeFrom(f.name) })),
  { success: (p) => (p.target_applied_to_open_dc_lines ? `Product saved; target put on ${p.target_applied_to_open_dc_lines} open DC line${p.target_applied_to_open_dc_lines > 1 ? "s" : ""}` : "Product saved"),
    invalidate: [["jw-products"], ["jw-dcs"], ["jw-dc"], ["wf-wages"]], onSuccess: (p) => { onSaved?.(p); onClose(); } });
  return (
    <Dialog open onOpenChange={(o) => !o && onClose()} title={product ? "Edit product" : "New product"} description="The final product you make from the customer's raw material."
      footer={<><Button onClick={onClose}>Cancel</Button><Button variant="primary" loading={save.isPending} disabled={!f.name.trim()} onClick={() => save.mutate(undefined)}>Save</Button></>}>
      <div className="grid gap-3 sm:grid-cols-2">
        <Field label="Final product name" htmlFor="pr-n" required className="sm:col-span-2"><Input id="pr-n" value={f.name} onChange={(e) => setF({ ...f, name: e.target.value })} autoFocus /></Field>
        <Field label="Raw material" htmlFor="pr-r" hint="e.g. EN8 bar 40 mm"><Input id="pr-r" value={f.raw_material} onChange={(e) => setF({ ...f, raw_material: e.target.value })} /></Field>
        <Field label="Customer" htmlFor="pr-c" hint="Empty: any customer">
          <Select id="pr-c" value={f.customer_id} onChange={(e) => setF({ ...f, customer_id: e.target.value })}>
            <option value="">Any customer</option>{customers.data?.map((c) => <option key={c.id} value={c.id}>{c.name}</option>)}</Select></Field>
        <Field label="Material comes in" htmlFor="pr-u" hint="PCS, BAR, KG…"><Input id="pr-u" value={f.unit} onChange={(e) => setF({ ...f, unit: e.target.value.toUpperCase() })} /></Field>
        <Field label="Jobs per unit" htmlFor="pr-j" hint="1 piece = 1 job; 1 bar = 4 jobs…"><Input id="pr-j" inputMode="decimal" value={f.jobs_per_unit} onChange={(e) => setF({ ...f, jobs_per_unit: e.target.value })} /></Field>
        <Field label="Drawing number" htmlFor="pr-d"><Input id="pr-d" value={f.drawing_no} onChange={(e) => setF({ ...f, drawing_no: e.target.value })} /></Field>
        {canTarget ? <Field label="Jobs per hour (target)" htmlFor="pr-t"
            hint={Number(f.target) > 0 ? `About ${Math.round(600 / Number(f.target)) / 10} min a job. New DCs of this product get it; you can still change it on one DC.` : "Used for efficiency. New DCs of this product get it."}>
            <Input id="pr-t" type="number" min={0} inputMode="decimal" value={f.target} onChange={(e) => setF({ ...f, target: e.target.value })} /></Field>
          : product?.target_jobs_per_hour && <Field label="Jobs per hour (target)" hint="Set by the owner"><div className="num py-2">{qty(product.target_jobs_per_hour)}</div></Field>}
        {canTarget && targetChanged && Number(f.target) > 0 && <div className="sm:col-span-2">
          <Checkbox label="Also put it on open DCs of this product that have no target yet" checked={applyOpen} onChange={(e) => setApplyOpen(e.target.checked)} /></div>}
        {!product && <Field label="Short code" htmlFor="pr-code" hint="Leave empty to make one from the name"><Input id="pr-code" value={f.code} placeholder={f.name ? codeFrom(f.name) : ""} onChange={(e) => setF({ ...f, code: e.target.value })} /></Field>}
      </div>
    </Dialog>
  );
}

export function MastersPage() {
  const { can } = useAuth();
  const customers = useQuery({ queryKey: ["jw-customers", "all"], queryFn: () => api.get<JobCustomer[]>("/jobwork/customers", { include_inactive: true }) });
  const products = useQuery({ queryKey: ["jw-products", "all"], queryFn: () => api.get<JobProduct[]>("/jobwork/products", { include_inactive: true }) });
  const [edit, setEdit] = useState<{ kind: "customer"; row?: JobCustomer } | { kind: "product"; row?: JobProduct } | null>(null);
  const edits = can("jobwork.inward");
  return (
    <div>
      <PageHeader title="Customers & products" description="Who sends material, and the final products you make from it." />
      <Tabs defaultValue="customers">
        <TabsList><TabsTrigger value="customers">Customers</TabsTrigger><TabsTrigger value="products">Products</TabsTrigger></TabsList>
        <TabsContent value="customers" className="mt-4">
          <Card><CardHeader title="Customers" actions={edits && <Button size="sm" variant="primary" onClick={() => setEdit({ kind: "customer" })}><Plus />New customer</Button>} />
            <DataTable rows={customers.data} loading={customers.isLoading} error={customers.error} rowKey={(r) => r.id} dense
              onRowClick={edits ? (r) => setEdit({ kind: "customer", row: r }) : undefined}
              columns={[
                { key: "n", header: "Name", cell: (r) => <div><div className="font-medium">{r.name}</div><div className="text-xs text-muted">{r.code}</div></div> },
                { key: "g", header: "GSTIN", hideBelow: "sm", cell: (r) => r.gstin ?? "—" },
                { key: "c", header: "Contact", hideBelow: "md", cell: (r) => [r.contact_name, r.phone].filter(Boolean).join(" · ") || "—" },
                { key: "a", header: "", align: "right", cell: (r) => !r.is_active && <Badge>Inactive</Badge> },
              ]} /></Card>
        </TabsContent>
        <TabsContent value="products" className="mt-4">
          <Card><CardHeader title="Final products" actions={edits && <Button size="sm" variant="primary" onClick={() => setEdit({ kind: "product" })}><Plus />New product</Button>} />
            <DataTable rows={products.data} loading={products.isLoading} error={products.error} rowKey={(r) => r.id} dense
              onRowClick={edits ? (r) => setEdit({ kind: "product", row: r }) : undefined}
              columns={[
                { key: "n", header: "Product", cell: (r) => <div><div className="font-medium">{r.name}</div><div className="text-xs text-muted">{r.code}{r.drawing_no ? ` · drg ${r.drawing_no}` : ""}</div></div> },
                { key: "r", header: "Raw material", hideBelow: "sm", cell: (r) => r.raw_material ?? "—" },
                { key: "c", header: "Customer", hideBelow: "md", cell: (r) => r.customer_name ?? "Any" },
                { key: "j", header: "Jobs per unit", align: "right", cell: (r) => <span className="num">{qty(r.jobs_per_unit)} / {r.unit}</span> },
                { key: "t", header: "Jobs / hour", align: "right", cell: (r) => r.target_jobs_per_hour ? <span className="num">{qty(r.target_jobs_per_hour)}</span> : <span className="text-xs text-muted">No target</span> },
              ]} /></Card>
        </TabsContent>
      </Tabs>
      {edit?.kind === "customer" && <CustomerDialog customer={edit.row} onClose={() => setEdit(null)} />}
      {edit?.kind === "product" && <ProductDialog product={edit.row} onClose={() => setEdit(null)} />}
    </div>
  );
}

// ------------------------------------------------------------------ work log
export function LogTable({ rows, hideDc, onEdit, loading }: { rows: JobLogRow[] | undefined; hideDc?: boolean; onEdit?: (r: JobLogRow) => void; loading?: boolean }) {
  return (
    <DataTable rows={rows} loading={loading} rowKey={(r) => r.id} dense onRowClick={onEdit}
      empty={<p className="px-5 py-6 text-sm text-muted">No entries.</p>}
      columns={[
        { key: "d", header: "Date", cell: (r) => <span className="num whitespace-nowrap">{date(r.work_date)}</span> },
        { key: "w", header: "Worker", cell: (r) => <div><div className="font-medium">{r.employee.full_name}</div>
          <div className="text-xs text-muted">{r.source === "supervisor" ? "Entered by supervisor" : "Own entry"}{r.checked_in === false && <span className="text-warn"> · no check-in</span>}</div></div> },
        ...(hideDc ? [] : [{ key: "dc", header: "DC", cell: (r: JobLogRow) => <div><div className="font-medium">DC {r.dc_number}</div><div className="text-xs text-muted">{r.customer_name} · {r.product_name}</div></div> }]),
        { key: "q", header: "Jobs", align: "right", cell: (r) => <b className="num">{r.qty_done}</b> },
        { key: "s", header: "Spoiled", align: "right", hideBelow: "sm", cell: (r) => (r.qty_scrap ? <span className="num text-bad" title={r.scrap_reason ?? ""}>{r.qty_scrap}</span> : <span className="text-muted">—</span>) },
        { key: "t", header: "Entered", align: "right", hideBelow: "md", cell: (r) => <span className="text-xs text-muted">{dateTime(r.created_at)}</span> },
      ]} />
  );
}

export function WorkLogPage() {
  const { can } = useAuth();
  const [day, setDay] = useState(today());
  const logs = useQuery({ queryKey: ["jw-logs", day], queryFn: () => api.get<JobLogRow[]>("/jobwork/logs", { date_from: day, date_to: day }) });
  const [edit, setEdit] = useState<JobLogRow | null>(null);
  const total = (logs.data ?? []).reduce((s, r) => s + r.qty_done, 0);
  return (
    <div>
      <PageHeader title="Work log" description="Jobs each worker finished, per DC. Workers enter their own on the phone; enter here for anyone who couldn't."
        actions={<Input type="date" aria-label="Day" max={today()} value={day} onChange={(e) => setDay(e.target.value || today())} className="w-40" />} />
      <div className="grid gap-5 lg:grid-cols-3">
        {can("jobwork.log.manage") && <Card className="p-5 lg:order-2"><h3 className="text-sm font-semibold">Add an entry</h3><SupervisorLogForm day={day} /></Card>}
        <Card className={cn(can("jobwork.log.manage") ? "lg:col-span-2" : "lg:col-span-3")}>
          <CardHeader title={`${date(day)} · ${total.toLocaleString()} jobs`} description={can("jobwork.log.manage") ? "Click an entry to correct or remove it" : undefined} />
          <LogTable rows={logs.data} loading={logs.isLoading} onEdit={can("jobwork.log.manage") ? setEdit : undefined} />
        </Card>
      </div>
      {edit && <EditLogDialog row={edit} onClose={() => setEdit(null)} />}
    </div>
  );
}

function useEmployees() {
  return useQuery({ queryKey: ["jw-employees"], queryFn: () => api.get<Page<Employee>>("/employees", { status: "active", page_size: 200 }), staleTime: 300_000 });
}

function SupervisorLogForm({ day }: { day: string }) {
  const emps = useEmployees();
  const lines = useOpenLines();
  const [key, setKey] = useState(newIdempotencyKey);
  const blank = { employee_id: "", dc_line_id: "", qty_done: "", qty_scrap: "", scrap_reason: "" };
  const [f, setF] = useState(blank);
  const line = lines.data?.find((l) => l.id === f.dc_line_id);
  const save = useAction(() => api.post<JobLogRow>("/jobwork/logs", { employee_id: f.employee_id, dc_line_id: f.dc_line_id, work_date: day,
    qty_done: Number(f.qty_done) || 0, qty_scrap: Number(f.qty_scrap) || 0, scrap_reason: f.scrap_reason || null }, key),
  { success: (r) => `${r.qty_done} jobs logged for ${r.employee.full_name}`, invalidate: JW_KEYS, onSuccess: () => { setF({ ...blank, employee_id: f.employee_id }); setKey(newIdempotencyKey()); } });
  const valid = f.employee_id && f.dc_line_id && (Number(f.qty_done) > 0 || Number(f.qty_scrap) > 0) && (!Number(f.qty_scrap) || f.scrap_reason.trim());
  return (
    <div className="mt-3 space-y-3">
      <Field label="Worker" htmlFor="wl-e"><Select id="wl-e" value={f.employee_id} onChange={(e) => setF({ ...f, employee_id: e.target.value })}>
        <option value="">Choose worker</option>{emps.data?.items.map((e) => <option key={e.id} value={e.id}>{e.full_name} ({e.employee_code})</option>)}</Select></Field>
      <Field label="DC" htmlFor="wl-l"><Select id="wl-l" value={f.dc_line_id} onChange={(e) => setF({ ...f, dc_line_id: e.target.value })}>
        <option value="">Choose DC</option>{lines.data?.map((l) => <option key={l.id} value={l.id}>DC {l.dc_number} · {l.customer.name} · {l.product.name} ({l.to_make} left)</option>)}</Select></Field>
      <div className="grid grid-cols-2 gap-3">
        <Field label="Jobs finished" htmlFor="wl-q" hint={line ? `${line.to_make} left on this DC` : undefined}>
          <Input id="wl-q" inputMode="numeric" value={f.qty_done} onChange={(e) => setF({ ...f, qty_done: e.target.value.replace(/\D/g, "") })} /></Field>
        <Field label="Spoiled" htmlFor="wl-s"><Input id="wl-s" inputMode="numeric" value={f.qty_scrap} onChange={(e) => setF({ ...f, qty_scrap: e.target.value.replace(/\D/g, "") })} /></Field>
      </div>
      {Number(f.qty_scrap) > 0 && <Field label="Why spoiled?" htmlFor="wl-r"><Input id="wl-r" value={f.scrap_reason} onChange={(e) => setF({ ...f, scrap_reason: e.target.value })} /></Field>}
      <Button variant="primary" className="w-full" loading={save.isPending} disabled={!valid} onClick={() => save.mutate(undefined)}>Save entry</Button>
    </div>
  );
}

export function EditLogDialog({ row, onClose }: { row: JobLogRow; onClose: () => void }) {
  const [f, setF] = useState({ qty_done: String(row.qty_done), qty_scrap: String(row.qty_scrap), scrap_reason: row.scrap_reason ?? "", reason: "" });
  const [del, setDel] = useState(false);
  const save = useAction(() => api.patch(`/jobwork/logs/${row.id}`, { qty_done: Number(f.qty_done) || 0, qty_scrap: Number(f.qty_scrap) || 0,
    scrap_reason: f.scrap_reason || null, reason: f.reason }), { success: "Entry corrected", invalidate: JW_KEYS, onSuccess: onClose });
  const remove = useAction((reason: string) => api.post(`/jobwork/logs/${row.id}/delete`, { reason }), { success: "Entry removed", invalidate: JW_KEYS, onSuccess: onClose });
  return (
    <Dialog open onOpenChange={(o) => !o && onClose()} title={`${row.employee.full_name} · DC ${row.dc_number}`} description={`${row.product_name} · ${date(row.work_date)}`}
      footer={<><Button variant="ghost" className="mr-auto text-bad" onClick={() => setDel(true)}><Trash2 />Remove</Button><Button onClick={onClose}>Cancel</Button>
        <Button variant="primary" loading={save.isPending} disabled={f.reason.trim().length < 3} onClick={() => save.mutate(undefined)}>Save</Button></>}>
      <div className="grid grid-cols-2 gap-3">
        <Field label="Jobs finished" htmlFor="el-q"><Input id="el-q" inputMode="numeric" value={f.qty_done} onChange={(e) => setF({ ...f, qty_done: e.target.value.replace(/\D/g, "") })} /></Field>
        <Field label="Spoiled" htmlFor="el-s"><Input id="el-s" inputMode="numeric" value={f.qty_scrap} onChange={(e) => setF({ ...f, qty_scrap: e.target.value.replace(/\D/g, "") })} /></Field>
      </div>
      {Number(f.qty_scrap) > 0 && <Field label="Why spoiled?" htmlFor="el-r" className="mt-3"><Input id="el-r" value={f.scrap_reason} onChange={(e) => setF({ ...f, scrap_reason: e.target.value })} /></Field>}
      <Field label="Reason for the correction" htmlFor="el-why" className="mt-3"><Input id="el-why" value={f.reason} onChange={(e) => setF({ ...f, reason: e.target.value })} /></Field>
      <ConfirmDialog open={del} onOpenChange={setDel} title="Remove this entry?" tone="danger" confirmLabel="Remove" requireReason loading={remove.isPending} onConfirm={(r) => remove.mutate(r)} />
    </Dialog>
  );
}

export function OutputReportPage() {
  const [range, setRange] = useState({ from: addDaysIso(today(), -6), to: today() });
  const q = useQuery({ queryKey: ["jw-output", range], queryFn: () => api.get<OutputReport>("/jobwork/reports/output", { date_from: range.from, date_to: range.to }) });
  return (
    <div>
      <PageHeader title="Output report" description="Jobs finished per worker and per DC. Days with work but no check-in are marked."
        actions={<>
          <Input type="date" aria-label="From" value={range.from} max={range.to} onChange={(e) => setRange({ ...range, from: e.target.value || range.from })} className="w-40" />
          <Input type="date" aria-label="To" value={range.to} max={today()} onChange={(e) => setRange({ ...range, to: e.target.value || range.to })} className="w-40" />
          <Button onClick={() => q.data && downloadCsv(q.data)} disabled={!q.data?.rows.length}>Download CSV</Button>
        </>} />
      {q.error ? <ErrorState error={q.error} onRetry={q.refetch} /> : <>
        <div className="grid grid-cols-2 gap-3 sm:grid-cols-3">
          <Stat label="Jobs finished" value={q.data?.total_done.toLocaleString() ?? "—"} />
          <Stat label="Spoiled" value={q.data?.total_scrap ?? "—"} tone={q.data?.total_scrap ? "bad" : undefined} />
          <Stat label="Workers" value={q.data?.by_worker.length ?? "—"} />
        </div>
        <div className="mt-5 grid gap-5 lg:grid-cols-5">
          <Card className="lg:col-span-2"><CardHeader title="By worker" />
            <DataTable rows={q.data?.by_worker} loading={q.isLoading} rowKey={(r) => r.employee.id} dense columns={[
              { key: "w", header: "Worker", cell: (r) => <div><div className="font-medium">{r.employee.full_name}</div>
                <div className="text-xs text-muted">{r.days} day{r.days > 1 ? "s" : ""}{r.unchecked_days.length > 0 && <span className="text-warn"> · {r.unchecked_days.length} without check-in</span>}</div></div> },
              { key: "d", header: "Jobs", align: "right", cell: (r) => <b className="num">{r.done}</b> },
              { key: "a", header: "Per day", align: "right", cell: (r) => <span className="num">{Math.round(r.done / Math.max(1, r.days))}</span> },
            ]} /></Card>
          <Card className="lg:col-span-3"><CardHeader title="By day, worker and DC" />
            <DataTable rows={q.data?.rows} loading={q.isLoading} rowKey={(r) => `${r.work_date}-${r.employee.id}-${r.dc_id}-${r.product_name}`} dense columns={[
              { key: "d", header: "Date", cell: (r) => <span className="num">{date(r.work_date)}</span> },
              { key: "w", header: "Worker", cell: (r) => <span>{r.employee.full_name}{!r.checked_in && <Badge tone="warn" className="ml-2">No check-in</Badge>}</span> },
              { key: "dc", header: "DC", cell: (r) => <Link to={`/jobwork/dcs/${r.dc_id}`} className="hover:text-accent">DC {r.dc_number} <span className="text-muted">· {r.product_name}</span></Link> },
              { key: "q", header: "Jobs", align: "right", cell: (r) => <b className="num">{r.done}</b> },
            ]} /></Card>
        </div>
      </>}
    </div>
  );
}

function addDaysIso(iso: string, days: number) {
  const d = new Date(`${iso}T00:00:00`);
  d.setDate(d.getDate() + days);
  return `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, "0")}-${String(d.getDate()).padStart(2, "0")}`;
}

function downloadCsv(r: OutputReport) {
  const esc = (v: unknown) => `"${String(v ?? "").replace(/"/g, '""')}"`;
  const lines = [["date", "employee_code", "employee", "customer", "dc_number", "product", "jobs", "spoiled", "checked_in"].join(",")]
    .concat(r.rows.map((x) => [x.work_date, x.employee.employee_code, x.employee.full_name, x.customer_name, x.dc_number, x.product_name, x.done, x.scrap, x.checked_in ? "yes" : "no"].map(esc).join(",")));
  const url = URL.createObjectURL(new Blob([lines.join("\n")], { type: "text/csv" }));
  const a = Object.assign(document.createElement("a"), { href: url, download: `output-${r.date_from}-to-${r.date_to}.csv` });
  a.click();
  URL.revokeObjectURL(url);
}

// ------------------------------------------------------------------ dispatch
export function DispatchListPage() {
  const { can } = useAuth();
  const navigate = useNavigate();
  const [search, setSearch] = useState("");
  const q = useDebounced(search);
  const [page, setPage] = useState(1);
  const list = useQuery({ queryKey: ["jw-challans", q, page], queryFn: () => api.get<Page<Challan>>("/jobwork/challans", { q, page }) });
  return (
    <div>
      <PageHeader title="Dispatch" description="Our outward challans. Each one quotes the customer's DC numbers."
        actions={can("jobwork.dispatch") && <Link className={buttonVariants({ variant: "primary" })} to="/jobwork/dispatch/new"><Truck />New challan</Link>} />
      <Card>
        <div className="border-b border-line p-3"><SearchInput value={search} onChange={(v) => { setSearch(v); setPage(1); }} placeholder="Challan or DC number…" className="sm:max-w-sm" /></div>
        <DataTable rows={list.data?.items} loading={list.isLoading} error={list.error} rowKey={(r) => r.id} onRowClick={(r) => navigate(`/jobwork/challans/${r.id}`)}
          page={page} pageSize={list.data?.page_size} total={list.data?.total} onPage={setPage}
          empty={<EmptyState title="No challans yet" description="Dispatch finished jobs from an open DC." />}
          columns={[
            { key: "n", header: "Challan", cell: (r) => <div><div className={cn("num font-medium", r.status === "cancelled" && "line-through text-muted")}>{r.number}</div><div className="text-xs text-muted">{date(r.challan_date)}</div></div> },
            { key: "c", header: "Customer", cell: (r) => r.customer.name },
            { key: "dc", header: "Against DC", cell: (r) => <span className="num">{r.dc_numbers.join(", ")}</span> },
            { key: "q", header: "Jobs", align: "right", cell: (r) => <span className="num">{r.total_ok}{r.total_returned ? <span className="text-muted"> + {r.total_returned} ret.</span> : null}</span> },
            { key: "s", header: "", align: "right", cell: (r) => r.status === "cancelled" && <Badge tone="bad">Cancelled</Badge> },
          ]} />
      </Card>
    </div>
  );
}

export function NewChallanPage() {
  const navigate = useNavigate();
  const [sp] = useSearchParams();
  const customers = useCustomers();
  const [customer, setCustomer] = useState(sp.get("customer") ?? "");
  const lines = useOpenLines(customer || undefined, true);
  const [key] = useState(newIdempotencyKey);
  const [qtys, setQtys] = useState<Record<string, { ok: string; ret: string; reason: string }>>({});
  const [f, setF] = useState({ challan_date: today(), vehicle_no: "", notes: "" });
  const focusDc = sp.get("dc");
  const rows = useMemo(() => [...(lines.data ?? [])].sort((a, b) => Number(b.dc_id === focusDc) - Number(a.dc_id === focusDc)), [lines.data, focusDc]);
  const picked = Object.entries(qtys).filter(([, v]) => Number(v.ok) > 0 || Number(v.ret) > 0);
  const save = useAction(() => api.post<Challan>("/jobwork/challans", { customer_id: customer, challan_date: f.challan_date, vehicle_no: f.vehicle_no || null, notes: f.notes || null,
    lines: picked.map(([id, v]) => ({ dc_line_id: id, qty_ok: Number(v.ok) || 0, qty_returned: Number(v.ret) || 0, return_reason: v.reason || null })) }, key),
  { success: (c) => `Challan ${c.number} created`, invalidate: JW_KEYS, onSuccess: (c) => navigate(`/jobwork/challans/${c.id}?print=1`) });
  const set = (id: string, patch: Partial<{ ok: string; ret: string; reason: string }>) =>
    setQtys({ ...qtys, [id]: { ...(qtys[id] ?? { ok: "", ret: "", reason: "" }), ...patch } });
  const problems = picked.flatMap(([id, v]) => {
    const l = rows.find((x) => x.id === id);
    if (!l) return [];
    const out: string[] = [];
    if (Number(v.ok) > l.ready) out.push(`DC ${l.dc_number}: only ${l.ready} ready`);
    if (Number(v.ret) > l.to_make) out.push(`DC ${l.dc_number}: only ${l.to_make} unworked`);
    if (Number(v.ret) > 0 && !v.reason.trim()) out.push(`DC ${l.dc_number}: reason for returned pieces`);
    return out;
  });
  return (
    <div className="mx-auto max-w-4xl">
      <PageHeader breadcrumb={[{ label: "Dispatch", to: "/jobwork/dispatch" }]} title="New challan" description="Send finished jobs back. One challan can carry several DCs of the same customer." />
      <Card className="p-5">
        <div className="grid gap-4 sm:grid-cols-3">
          <Field label="Customer" htmlFor="ch-c" required><Select id="ch-c" value={customer} onChange={(e) => { setCustomer(e.target.value); setQtys({}); }}>
            <option value="">Choose customer</option>{customers.data?.map((c) => <option key={c.id} value={c.id}>{c.name}</option>)}</Select></Field>
          <Field label="Challan date" htmlFor="ch-d"><Input id="ch-d" type="date" max={today()} value={f.challan_date} onChange={(e) => setF({ ...f, challan_date: e.target.value })} /></Field>
          <Field label="Vehicle number" htmlFor="ch-v"><Input id="ch-v" value={f.vehicle_no} onChange={(e) => setF({ ...f, vehicle_no: e.target.value })} /></Field>
        </div>
      </Card>
      {customer && (
        <Card className="mt-5">
          <CardHeader title="What goes on this challan" description="Finished jobs (up to what is ready), and any raw pieces sent back unworked." />
          {lines.isLoading ? <Skeleton className="m-5 h-24" /> : rows.length === 0 ? <p className="px-5 py-8 text-sm text-muted">Nothing open for this customer.</p> : (
            <div className="divide-y divide-line">
              {rows.map((l) => {
                const v = qtys[l.id] ?? { ok: "", ret: "", reason: "" };
                return (
                  <div key={l.id} className={cn("grid gap-3 px-5 py-3 sm:grid-cols-[1fr_7rem_7rem] sm:items-center", l.dc_id === focusDc && "bg-accent-soft/30")}>
                    <div className="min-w-0">
                      <div className="font-medium">DC {l.dc_number} <span className="font-normal text-muted">· {l.product.name}</span></div>
                      <div className="text-xs text-muted"><b className="num text-fg-2">{l.ready}</b> ready · {l.to_make} still to make · {l.dispatched} sent of {l.jobs_expected}</div>
                      {Number(v.ret) > 0 && <Input className="mt-2" aria-label={`Reason for returned pieces on DC ${l.dc_number}`} placeholder="Why returned unworked?" value={v.reason} onChange={(e) => set(l.id, { reason: e.target.value })} />}
                    </div>
                    <Field label="Jobs" htmlFor={`ok-${l.id}`}>
                      <div className="flex gap-1"><Input id={`ok-${l.id}`} inputMode="numeric" value={v.ok} disabled={l.ready === 0} onChange={(e) => set(l.id, { ok: e.target.value.replace(/\D/g, "") })} />
                        {l.ready > 0 && <Button size="sm" variant="ghost" onClick={() => set(l.id, { ok: String(l.ready) })}>All</Button>}</div></Field>
                    <Field label="Returned" htmlFor={`ret-${l.id}`}><Input id={`ret-${l.id}`} inputMode="numeric" value={v.ret} disabled={l.to_make === 0} onChange={(e) => set(l.id, { ret: e.target.value.replace(/\D/g, "") })} /></Field>
                  </div>
                );
              })}
            </div>
          )}
          <div className="border-t border-line p-5">
            <Field label="Notes (printed)" htmlFor="ch-n"><Textarea id="ch-n" value={f.notes} onChange={(e) => setF({ ...f, notes: e.target.value })} /></Field>
            {problems.length > 0 && <ul className="mt-3 space-y-1 text-sm text-bad">{problems.map((p) => <li key={p}>{p}</li>)}</ul>}
            <div className="mt-4 flex items-center justify-between gap-3">
              <span className="text-sm text-fg-2"><b className="num">{picked.reduce((s, [, v]) => s + (Number(v.ok) || 0), 0)}</b> jobs from {new Set(picked.map(([id]) => rows.find((x) => x.id === id)?.dc_number)).size} DC(s)</span>
              <Button variant="primary" loading={save.isPending} disabled={!picked.length || problems.length > 0} onClick={() => save.mutate(undefined)}>Create challan</Button>
            </div>
          </div>
        </Card>
      )}
    </div>
  );
}

export function ChallanPage() {
  const { id } = useParams();
  const { can, user } = useAuth();
  const [sp] = useSearchParams();
  const q = useQuery({ queryKey: ["jw-challan", id], queryFn: () => api.get<Challan>(`/jobwork/challans/${id}`) });
  const [cancel, setCancel] = useState(false);
  const run = useAction((reason: string) => api.post(`/jobwork/challans/${id}/cancel`, { reason }), { success: "Challan cancelled; the jobs are back on their DCs", invalidate: [...JW_KEYS, ["jw-challan", id]], onSuccess: () => setCancel(false) });
  if (q.error) return <ErrorState error={q.error} onRetry={q.refetch} />;
  if (!q.data) return <Skeleton className="h-96" />;
  const c = q.data;
  const company = user?.company;
  return (
    <div>
      <div className="print:hidden">
        <PageHeader breadcrumb={[{ label: "Dispatch", to: "/jobwork/dispatch" }]} title={<span className="flex items-center gap-3"><span className="num">{c.number}</span>{c.status === "cancelled" && <Badge tone="bad">Cancelled</Badge>}</span>}
          description={`${c.customer.name} · ${date(c.challan_date)}`}
          actions={<>
            <Button variant="primary" onClick={() => window.print()}><Printer />Print</Button>
            {can("jobwork.dispatch") && c.status === "issued" && <Button variant="ghost" onClick={() => setCancel(true)}>Cancel challan</Button>}
          </>} />
        {sp.get("print") && c.status === "issued" && <p className="-mt-3 mb-4 text-sm text-ok">Challan created. Print two copies: one goes with the vehicle.</p>}
        {c.status === "cancelled" && <p className="-mt-3 mb-4 text-sm text-bad">Cancelled {dateTime(c.cancelled_at)}: {c.cancel_reason}</p>}
      </div>
      <Card className="mx-auto max-w-3xl p-8 print:max-w-none print:border-0 print:p-0 print:shadow-none">
        <div className="flex items-start justify-between gap-6 border-b border-line pb-4">
          <div><div className="text-lg font-semibold">{company?.name}</div>
            {company && "address" in company && <div className="whitespace-pre-line text-xs text-fg-2">{String((company as { address?: string | null }).address ?? "")}</div>}</div>
          <div className="text-right"><div className="text-xs uppercase tracking-wider text-muted">Delivery challan (job work)</div>
            <div className="num text-lg font-semibold">{c.number}</div><div className="text-sm">{date(c.challan_date)}</div></div>
        </div>
        <div className="grid grid-cols-2 gap-6 py-4 text-sm">
          <div><div className="text-xs uppercase tracking-wider text-muted">To</div><div className="font-medium">{c.customer.name}</div>
            {c.customer.address && <div className="whitespace-pre-line text-fg-2">{c.customer.address}</div>}{c.customer.gstin && <div className="text-fg-2">GSTIN {c.customer.gstin}</div>}</div>
          <div className="text-right"><div className="text-xs uppercase tracking-wider text-muted">Against your DC</div><div className="num font-medium">{c.dc_numbers.join(", ")}</div>
            {c.vehicle_no && <div className="mt-2 text-fg-2">Vehicle {c.vehicle_no}</div>}</div>
        </div>
        <table className="w-full border-collapse text-sm">
          <thead><tr className="border-y border-line text-left text-xs uppercase tracking-wider text-muted">
            <th className="py-2 pr-2">#</th><th className="py-2 pr-2">Your DC</th><th className="py-2 pr-2">Item (from your material)</th><th className="py-2 pr-2 text-right">Finished</th><th className="py-2 text-right">Returned</th></tr></thead>
          <tbody>{c.lines.map((l, i) => (
            <tr key={l.id} className="border-b border-line align-top">
              <td className="py-2 pr-2 num">{i + 1}</td><td className="py-2 pr-2 num">{l.dc_number}{l.dc_date ? <div className="text-xs text-muted">{date(l.dc_date)}</div> : null}</td>
              <td className="py-2 pr-2">{l.product_name}{l.raw_material && <div className="text-xs text-muted">{l.raw_material}</div>}{l.return_reason && <div className="text-xs text-muted">Returned: {l.return_reason}</div>}</td>
              <td className="py-2 pr-2 text-right num">{l.qty_ok}</td><td className="py-2 text-right num">{l.qty_returned || "—"}</td></tr>))}</tbody>
          <tfoot><tr className="font-semibold"><td colSpan={3} className="py-2 text-right">Total</td><td className="py-2 pr-2 text-right num">{c.total_ok}</td><td className="py-2 text-right num">{c.total_returned || "—"}</td></tr></tfoot>
        </table>
        {c.notes && <p className="mt-4 whitespace-pre-line text-sm">{c.notes}</p>}
        <div className="mt-14 grid grid-cols-2 gap-10 text-xs text-muted"><div className="border-t border-line pt-2">Received by (name, sign, date)</div>
          <div className="border-t border-line pt-2 text-right">For {company?.name}</div></div>
      </Card>
      <ConfirmDialog open={cancel} onOpenChange={setCancel} title={`Cancel ${c.number}?`} tone="danger" confirmLabel="Cancel challan" requireReason
        description="The jobs go back to 'ready to send' on their DCs, and closed DCs reopen." loading={run.isPending} onConfirm={(r) => run.mutate(r)} />
    </div>
  );
}

export function JwEmpty({ children }: { children: ReactNode }) {
  return <div className="flex items-center gap-2 text-sm text-muted"><ArrowRight className="size-4" />{children}</div>;
}
