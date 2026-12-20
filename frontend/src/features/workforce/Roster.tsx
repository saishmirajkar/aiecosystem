import { useQuery } from "@tanstack/react-query";
import { AlertTriangle, CalendarClock, Check, Plus, Trash2, X } from "lucide-react";
import { useEffect, useMemo, useState } from "react";
import { EmptyState, ErrorState } from "@/components/ui/page";
import { Button, Skeleton } from "@/components/ui/primitives";
import { useAuth } from "@/hooks/auth";
import { useAction } from "@/hooks/mutation";
import { api, ApiError } from "@/lib/api";
import { cn } from "@/lib/utils";
import type { Roster, RosterCell, RosterPerson, RosterResult, RosterTiming } from "@/types/workforce";
import { dayLabel, hrs } from "./shared";

const ROSTER_INV = [["wf-roster"], ["wf-cal"], ["wf-dash"], ["wf-vac"]];
const WEEKDAYS = ["Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"];

/** Colour for a timing: the template's own colour if it has one, otherwise by the usual names. */
export function timingColor(name: string, color?: string | null): string {
  if (color) return color;
  const n = name.toLowerCase();
  if (n.includes("night")) return "#8f9cf9";
  if (n.includes("general")) return "#e0ac4a";
  if (n.includes("day") || n.includes("morning")) return "#4cc38a";
  if (n.includes("evening") || n.includes("second")) return "#e58a5c";
  return "#c9a0dc";
}

function minutesOf(t: string): number {
  const [h, m] = t.split(":").map(Number);
  return (h ?? 0) * 60 + (m ?? 0);
}

/** "12 h, ends next morning" for a start and end time. */
export function lengthText(start: string, end: string): string {
  if (!start || !end) return "";
  if (start === end) return "Start and end must differ";
  let mins = minutesOf(end) - minutesOf(start);
  const overnight = mins <= 0;
  if (overnight) mins += 24 * 60;
  const h = mins / 60;
  const len = `${Number.isInteger(h) ? h : h.toFixed(1)} h`;
  return `${len}${overnight ? ", ends next morning" : ""}${mins > 12 * 60 ? " · longer than 12 h" : ""}`;
}

function initials(name: string): string {
  return name.split(/\s+/).filter(Boolean).slice(0, 2).map((p) => p[0]!.toUpperCase()).join("");
}

type Sel = { empId: string; date: string };

export function RosterView({ weekStart, dept }: { weekStart: string; dept: string }) {
  const { can } = useAuth();
  const canEdit = can("workforce.schedule");
  const q = useQuery({ queryKey: ["wf-roster", weekStart, dept], refetchInterval: 30_000,
    queryFn: () => api.get<Roster>("/workforce/roster", { week_start: weekStart, department_id: dept || undefined }) });
  const [sel, setSel] = useState<Sel | null>(null);
  useEffect(() => setSel(null), [weekStart, dept]);
  if (q.error) return <ErrorState error={q.error} onRetry={q.refetch} />;
  if (!q.data) return <Skeleton className="m-4 h-80" />;
  const r = q.data;
  if (!r.people.length) return <EmptyState title="Nobody to roster here" description="Add employees to this department in People, then give them shifts here." icon={<CalendarClock />} />;
  const person = sel ? r.people.find((p) => p.employee.id === sel.empId) : undefined;
  const timingColors = new Map(r.timings.map((t) => [t.name, t.color]));
  return (
    <div className="flex flex-col lg:flex-row">
      <div className="min-w-0 flex-1">
        <div className="overflow-x-auto">
          <div role="grid" aria-label="Roster" className="grid min-w-[1000px] grid-cols-[176px_repeat(7,minmax(92px,1fr))_56px] text-xs">
            <div role="row" className="contents">
              <div role="columnheader" className="sticky left-0 z-10 border-b border-line bg-surface-2 px-3 py-2 font-medium text-muted">Person</div>
              {r.days.map((d) => (
                <div role="columnheader" key={d} className={cn("border-b border-l border-line bg-surface-2/60 px-2 py-2 font-medium", d === r.today ? "text-accent" : "text-muted")}>
                  {dayLabel(d, { weekday: "short" })} <span className="num">{Number(d.slice(8))}</span>
                </div>
              ))}
              <div role="columnheader" className="border-b border-l border-line bg-surface-2/60 px-2 py-2 text-right font-medium text-muted">Week</div>
            </div>
            {r.people.map((p) => <RosterRow key={p.employee.id} p={p} sel={sel} canEdit={canEdit} colors={timingColors}
              onPick={(date) => setSel({ empId: p.employee.id, date })} />)}
            <div role="row" className="contents">
              <div className="sticky left-0 z-10 bg-surface-2 px-3 py-2 font-medium text-muted">On shift</div>
              {r.totals.map((t) => (
                <div key={t.date} className="border-l border-line bg-surface-2/40 px-2 py-2">
                  <div className="font-medium">{t.people} {t.people === 1 ? "person" : "people"}</div>
                  <div className="truncate text-[11px] text-muted">{Object.entries(t.by_timing).map(([k, v]) => `${v} ${k}`).join(" · ")}</div>
                  {t.open > 0 && <div className="text-[11px] font-medium text-bad">{t.open} open</div>}
                </div>
              ))}
              <div className="border-l border-line bg-surface-2/40" />
            </div>
          </div>
        </div>
        <div className="flex flex-wrap items-center gap-x-4 gap-y-1 border-t border-line px-4 py-2.5 text-[11.5px] text-muted">
          {r.timings.map((t) => (
            <span key={`${t.start}-${t.end}`} className="inline-flex items-center gap-1.5">
              <span className="size-2 rounded-full" style={{ background: timingColor(t.name, t.color) }} />{t.name} <span className="num">{t.start}–{t.end}</span>
            </span>
          ))}
          <span className="basis-full sm:basis-auto sm:ml-auto">Leave and week offs come from Workforce, so nobody gets a shift on a leave day.</span>
        </div>
      </div>
      {sel && person && <ShiftPanel key={`${sel.empId}-${sel.date}`} roster={r} person={person} date={sel.date} onClose={() => setSel(null)}
        onPick={(date) => setSel({ empId: sel.empId, date })} />}
    </div>
  );
}

function RosterRow({ p, sel, canEdit, colors, onPick }: { p: RosterPerson; sel: Sel | null; canEdit: boolean; colors: Map<string, string | null>; onPick: (d: string) => void }) {
  const over = p.week_minutes > p.limit_hours * 60;
  return (
    <div role="row" className="contents">
      <div role="rowheader" className="sticky left-0 z-10 flex items-center gap-2 border-b border-line bg-surface px-3 py-2">
        <span className="grid size-7 shrink-0 place-items-center rounded-full bg-surface-2 text-[11px] font-semibold text-fg-2">{initials(p.employee.full_name)}</span>
        <span className="min-w-0"><span className="block truncate text-[13px] font-medium">{p.employee.full_name}</span>
          <span className="num block truncate text-[11px] text-muted">{p.employee.employee_code}</span></span>
      </div>
      {p.cells.map((c) => <Cell key={c.date} c={c} name={p.employee.full_name} colors={colors}
        selected={sel?.empId === p.employee.id && sel.date === c.date} canEdit={canEdit} onPick={() => onPick(c.date)} />)}
      <div className={cn("num border-b border-l border-line px-2 py-2 text-right", over ? "font-semibold text-warn" : "text-fg-2")}
        title={over ? `Over the ${p.limit_hours} h weekly limit` : undefined}>{hrs(p.week_minutes)}</div>
    </div>
  );
}

function Cell({ c, name, colors, selected, canEdit, onPick }: { c: RosterCell; name: string; colors: Map<string, string | null>; selected: boolean; canEdit: boolean; onPick: () => void }) {
  const s = c.shifts[0];
  const label = s ? `${name}, ${dayLabel(c.date)}: ${s.name} ${s.start} to ${s.end}${s.overnight ? ", ends next day" : ""}`
    : c.leave ? `${name}, ${dayLabel(c.date)}: on leave` : `${name}, ${dayLabel(c.date)}: add shift`;
  const clickable = canEdit && !(c.past && !s);
  const body = s ? (
    <>
      <span className="num block whitespace-nowrap text-[12px] tracking-[-0.02em]">{s.start}–{s.end}</span>
      <span className="mt-0.5 flex items-center gap-1 whitespace-nowrap text-[11px] text-muted">
        <span className="size-1.5 shrink-0 rounded-full" style={{ background: timingColor(s.name, colors.get(s.name)) }} />
        <span className="truncate">{s.name}</span>
        {s.flags.length > 0 && <AlertTriangle className="size-3 shrink-0 text-warn" aria-label={s.flags.join(", ")} />}
        {c.shifts.length > 1 && <span className="text-fg-2">+{c.shifts.length - 1}</span>}
      </span>
    </>
  ) : c.leave ? (
    <><span className="block font-medium text-warn">On leave</span><span className="block truncate text-[11px] text-muted">{c.leave.type}</span></>
  ) : c.day_off ? (
    <span className="text-muted">{c.day_off === "holiday" ? "Holiday" : "Week off"}</span>
  ) : clickable ? (
    <span className="flex h-full items-center justify-center gap-1 rounded-md border border-dashed border-line text-muted opacity-60 group-hover:opacity-100"><Plus className="size-3" />Add</span>
  ) : null;
  return (
    <div role="gridcell" className={cn("border-b border-l border-line p-1", c.past && "bg-surface-2/30")}>
      <button type="button" onClick={onPick} disabled={!clickable} aria-label={label} aria-pressed={selected}
        className={cn("group block h-full min-h-11 w-full rounded-md px-2 py-1 text-left transition-colors disabled:cursor-default",
          s && "border border-line bg-surface hover:border-fg-2/40", !s && clickable && "hover:bg-surface-2/50",
          selected && "outline outline-2 outline-offset-1 outline-accent")}>
        {body}
      </button>
    </div>
  );
}

function ShiftPanel({ roster, person, date, onClose, onPick }: { roster: Roster; person: RosterPerson; date: string; onClose: () => void; onPick: (d: string) => void }) {
  const cell = person.cells.find((c) => c.date === date)!;
  const current = cell.shifts[0];
  const first = roster.timings[0];
  const [start, setStart] = useState(current?.start ?? first?.start ?? "06:00");
  const [end, setEnd] = useState(current?.end ?? first?.end ?? "14:00");
  const [pick, setPick] = useState<RosterTiming | null>(current ? roster.timings.find((t) => t.start === current.start && t.end === current.end) ?? null
    : first ?? null);
  const [days, setDays] = useState<string[]>([date]);
  const [check, setCheck] = useState<RosterResult | null>(null);
  const [savedMsg, setSavedMsg] = useState<string | null>(null);
  const blocked = (c: RosterCell) => c.past || !!c.leave || !!c.shifts.find((s) => s.started || s.source !== "schedule");
  const name = person.employee.full_name;

  const body = useMemo(() => ({
    employee_id: person.employee.id, dates: [...days].sort(), start_time: start, end_time: end,
    name: pick && pick.start === start && pick.end === end ? pick.name : null,
    break_minutes: pick && pick.start === start && pick.end === end ? pick.break_minutes : null,
  }), [person.employee.id, days, start, end, pick]);

  // Ask the server what saving would do (rest, weekly hours, leave), a moment after the last change.
  useEffect(() => {
    setCheck(null);
    if (!start || !end || start === end || !days.length || current?.started) return;
    let live = true;
    const t = setTimeout(() => { api.post<RosterResult>("/workforce/roster/check", body).then((r) => live && setCheck(r)).catch(() => undefined); }, 250);
    return () => { live = false; clearTimeout(t); };
  }, [body, start, end, days.length, current?.started]);

  const save = useAction(() => api.post<RosterResult>("/workforce/roster/set", { ...body, confirm_warnings: !!check?.needs_confirmation }), {
    invalidate: ROSTER_INV,
    onSuccess: (r) => setSavedMsg(r.saved ? `Saved for ${r.saved} day${r.saved > 1 ? "s" : ""}. ${name.split(" ")[0]} gets a notification.` : "Nothing changed."),
    onError: (e) => { if (e instanceof ApiError && e.code === "rules_failed") setCheck({ ...(check as RosterResult), needs_confirmation: true }); },
  });
  const remove = useAction(() => api.post("/workforce/roster/remove", { employee_id: person.employee.id, date }), {
    success: `Shift removed. ${name.split(" ")[0]} gets a notification.`, invalidate: ROSTER_INV, onSuccess: onClose,
  });

  const choose = (t: RosterTiming) => { setPick(t); setStart(t.start); setEnd(t.end); setSavedMsg(null); };
  const toggle = (d: string) => { if (d === date) return; setSavedMsg(null); setDays((x) => x.includes(d) ? x.filter((y) => y !== d) : [...x, d]); };
  const monSat = () => { setSavedMsg(null); setDays(person.cells.slice(0, 6).filter((c) => c.date === date || (!blocked(c) && !c.day_off)).map((c) => c.date)); };
  const warnings = check?.results.filter((x) => x.warnings.length || x.status === "skipped") ?? [];
  const replacing = check?.results.filter((x) => x.status !== "skipped" && x.message) ?? [];
  const len = lengthText(start, end);

  return (
    <aside aria-label="Shift editor" className="w-full shrink-0 border-t border-line p-4 lg:max-w-[340px] lg:border-l lg:border-t-0">
      <div className="flex items-start justify-between gap-2">
        <div><h2 className="text-[15px] font-semibold tracking-tight">{current ? "Change shift" : "Add shift"}</h2>
          <p className="text-xs text-muted">{name} · {dayLabel(date, { weekday: "long", day: "numeric", month: "short" })}</p></div>
        <Button variant="ghost" size="icon" onClick={onClose} aria-label="Close"><X /></Button>
      </div>

      {cell.leave ? <p className="mt-4 rounded-lg bg-warn-soft px-3 py-2 text-sm text-warn">On leave ({cell.leave.type}). A shift can’t be added on a leave day.</p>
        : current?.started ? <p className="mt-4 rounded-lg bg-surface-2 px-3 py-2 text-sm text-fg-2">This shift has started. Record attendance instead.</p>
        : current && current.source !== "schedule" ? <p className="mt-4 rounded-lg bg-surface-2 px-3 py-2 text-sm text-fg-2">{name.split(" ")[0]} is covering an overtime shift this day. Change it from Overtime.</p>
        : <>
          {roster.timings.length > 0 && <div className="mt-4">
            <div className="mb-1.5 text-xs font-medium text-fg-2">Timing</div>
            <div className="flex flex-wrap gap-1.5">{roster.timings.map((t) => {
              const on = start === t.start && end === t.end;
              return (
                <button key={`${t.start}-${t.end}`} type="button" onClick={() => choose(t)} aria-pressed={on}
                  className={cn("rounded-lg border px-2.5 py-1.5 text-left text-xs", on ? "border-fg-2 bg-surface-2" : "border-line hover:bg-surface-2/60")}>
                  <span className="flex items-center gap-1.5 font-medium"><span className="size-1.5 rounded-full" style={{ background: timingColor(t.name, t.color) }} />{t.name}</span>
                  <span className="num text-[11px] text-muted">{t.start}–{t.end}</span>
                </button>
              );
            })}</div>
          </div>}
          <div className="mt-3 grid grid-cols-2 gap-2">
            <label className="text-xs font-medium text-fg-2">Starts
              <input type="time" value={start} onChange={(e) => { setStart(e.target.value); setSavedMsg(null); }} className="num mt-1 h-9 w-full rounded-lg border border-line bg-surface px-2.5 text-sm outline-none focus:border-accent" />
            </label>
            <label className="text-xs font-medium text-fg-2">Ends
              <input type="time" value={end} onChange={(e) => { setEnd(e.target.value); setSavedMsg(null); }} className="num mt-1 h-9 w-full rounded-lg border border-line bg-surface px-2.5 text-sm outline-none focus:border-accent" />
            </label>
          </div>
          {len && <p className={cn("mt-1.5 text-xs", start === end ? "text-bad" : "text-muted")}>{len}</p>}

          <div className="mt-4">
            <div className="mb-1.5 text-xs font-medium text-fg-2">Same shift on</div>
            <div className="grid grid-cols-7 gap-1">{person.cells.map((c, i) => {
              const on = days.includes(c.date);
              const off = c.date !== date && blocked(c);
              return (
                <button key={c.date} type="button" disabled={off} onClick={() => toggle(c.date)} aria-pressed={on}
                  aria-label={`${WEEKDAYS[i]}${c.leave ? " (on leave)" : ""}`} title={c.leave ? `On leave (${c.leave.type})` : undefined}
                  className={cn("h-8 rounded-md border text-[11px] font-medium", on ? "border-fg bg-fg text-bg" : "border-line text-fg-2 hover:bg-surface-2/60",
                    off && "cursor-not-allowed opacity-40", c.leave && "line-through")}>{WEEKDAYS[i]}</button>
              );
            })}</div>
            <div className="mt-1.5 flex gap-1.5">
              <Button size="sm" variant="ghost" onClick={monSat}>Mon–Sat</Button>
              <Button size="sm" variant="ghost" onClick={() => { setDays([date]); setSavedMsg(null); }}>Only this day</Button>
            </div>
          </div>

          {replacing.length > 0 && <p className="mt-3 text-xs text-fg-2">{replacing.map((x) => `${dayLabel(x.date, { weekday: "short" })}: ${x.message!.toLowerCase()}`).join(" · ")}</p>}
          {warnings.length > 0 && <ul className="mt-3 space-y-1.5">{warnings.map((w) => (
            <li key={w.date} className={cn("flex gap-2 rounded-lg px-3 py-2 text-xs", w.status === "skipped" ? "bg-surface-2 text-fg-2" : "bg-warn-soft text-warn")}>
              <AlertTriangle className="mt-px size-3.5 shrink-0" />
              <span><b>{dayLabel(w.date, { weekday: "short" })}:</b> {w.status === "skipped" ? `${w.message}. This day will be skipped.` : `${w.warnings.join("; ")}. You can still save; it will be flagged.`}</span>
            </li>
          ))}</ul>}

          <div className="mt-4 flex flex-wrap gap-2">
            <Button variant="primary" loading={save.isPending} disabled={!start || !end || start === end} onClick={() => save.mutate(undefined)}>
              <Check />{check?.needs_confirmation ? "Save anyway" : days.length > 1 ? `Save for ${days.length} days` : "Save shift"}
            </Button>
            {current && <Button variant="ghost" loading={remove.isPending} onClick={() => remove.mutate(undefined)}><Trash2 /> Remove</Button>}
          </div>
          {savedMsg && <p role="status" className="mt-2 text-xs text-ok">{savedMsg}</p>}
          <p className="mt-4 text-[11px] text-muted">A timing you type yourself is remembered as a quick pick for next time.</p>
        </>}
      {cell.leave && <div className="mt-3"><Button size="sm" variant="ghost" onClick={() => {
        const next = person.cells.find((c) => c.date > date && !blocked(c));
        if (next) onPick(next.date);
      }}>Next free day</Button></div>}
    </aside>
  );
}
