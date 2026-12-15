import { useQuery } from "@tanstack/react-query";
import { Crosshair, MapPin } from "lucide-react";
import { useEffect, useState } from "react";
import { Badge, Button, Card, CardHeader, Checkbox, Field, Input, Select } from "@/components/ui/primitives";
import { useAuth } from "@/hooks/auth";
import { useAction } from "@/hooks/mutation";
import { api, errorMessage } from "@/lib/api";
import type { Ref, WorkforcePolicy } from "@/types/workforce";
import { locate } from "./EmployeeWork";

/** Workforce setup tab: where the factory is, how far around it phone check-in works, and whether the check is on. */
export function FactoryAreaTab() {
  const { can } = useAuth();
  const locs = useQuery({ queryKey: ["wf-ref", "locations"], queryFn: () => api.get<Ref[]>("/workforce/locations") });
  const policies = useQuery({ queryKey: ["wf-policies"], queryFn: () => api.get<WorkforcePolicy[]>("/workforce/policies") });
  const channels = useQuery({ queryKey: ["wf-channels"], queryFn: () => api.get<{ channel: string; connected: boolean; provider: string; detail: string }[]>("/workforce/notification-channels") });
  const [locId, setLocId] = useState("");
  const loc = locs.data?.find((l) => l.id === locId) ?? locs.data?.find((l) => l.location_check) ?? locs.data?.[0];
  const [f, setF] = useState({ latitude: "", longitude: "", radius_m: "150", location_check: true });
  const [hint, setHint] = useState<string | null>(null);
  useEffect(() => {
    if (loc) setF({ latitude: loc.latitude ?? "", longitude: loc.longitude ?? "", radius_m: String(loc.radius_m ?? 150), location_check: loc.location_check ?? false });
  }, [loc?.id]); // eslint-disable-line react-hooks/exhaustive-deps
  const save = useAction(() => api.put<Ref>(`/workforce/locations/${loc!.id}/factory-area`, { latitude: Number(f.latitude).toFixed(6), longitude: Number(f.longitude).toFixed(6),
    radius_m: Number(f.radius_m) || 150, location_check: f.location_check }), { success: "Factory area saved", invalidate: [["wf-ref", "locations"], ["checkin-status"]] });
  const here = useAction(locate, {
    onSuccess: (w) => { setF({ ...f, latitude: w.latitude.toFixed(6), longitude: w.longitude.toFixed(6) }); setHint(`Location read with about ${w.accuracy_m} m accuracy. Stand near the main gate for the best result.`); },
    onError: (e) => setHint(errorMessage(e)),
  });
  const email = channels.data?.find((c) => c.channel === "email");
  const selfOn = policies.data?.find((p) => !p.department_id)?.allow_self_check_in;
  const map = f.latitude && f.longitude ? `https://www.openstreetmap.org/?mlat=${f.latitude}&mlon=${f.longitude}#map=18/${f.latitude}/${f.longitude}` : null;
  if (!locs.data?.length) return <Card className="p-5 text-sm text-muted">Add a work location (Skills &amp; roles tab) first, e.g. “Factory”.</Card>;
  return (
    <div className="grid gap-4 lg:grid-cols-3">
      <Card className="lg:col-span-2">
        <CardHeader title="Phone check-in area" description="Employees can check themselves in only inside this circle. Then a 6-digit code is emailed to them to finish." />
        <div className="grid gap-4 p-5 sm:grid-cols-2">
          <Field label="Location" htmlFor="fa-l"><Select id="fa-l" value={loc?.id ?? ""} onChange={(e) => setLocId(e.target.value)}>
            {locs.data.map((l) => <option key={l.id} value={l.id}>{l.name}{l.location_check ? " (check on)" : ""}</option>)}</Select></Field>
          <Field label="Radius (metres)" htmlFor="fa-r" hint="Big enough for the whole compound; 100–300 m is typical"><Input id="fa-r" inputMode="numeric" value={f.radius_m} onChange={(e) => setF({ ...f, radius_m: e.target.value.replace(/\D/g, "") })} /></Field>
          <Field label="Latitude" htmlFor="fa-lat"><Input id="fa-lat" inputMode="decimal" value={f.latitude} onChange={(e) => setF({ ...f, latitude: e.target.value })} /></Field>
          <Field label="Longitude" htmlFor="fa-lng"><Input id="fa-lng" inputMode="decimal" value={f.longitude} onChange={(e) => setF({ ...f, longitude: e.target.value })} /></Field>
          <div className="flex flex-wrap items-center gap-3 sm:col-span-2">
            <Button onClick={() => here.mutate(undefined)} loading={here.isPending}><Crosshair />Use where I am now</Button>
            {map && <a href={map} target="_blank" rel="noreferrer" className="inline-flex items-center gap-1 text-sm text-accent"><MapPin className="size-4" />Check on the map</a>}
          </div>
          {hint && <p className="text-xs text-fg-2 sm:col-span-2">{hint}</p>}
          <div className="sm:col-span-2"><Checkbox label="Check-in only inside this area, with an emailed code" checked={f.location_check} onChange={(e) => setF({ ...f, location_check: e.target.checked })} /></div>
        </div>
        {can("workforce.config") && <div className="flex justify-end border-t border-line px-5 py-3">
          <Button variant="primary" loading={save.isPending} disabled={!f.latitude || !f.longitude} onClick={() => save.mutate(undefined)}>Save</Button></div>}
      </Card>
      <Card className="p-5 text-sm">
        <h3 className="font-semibold">Before it works</h3>
        <ul className="mt-3 space-y-3">
          <li className="flex items-start justify-between gap-2"><span>Self check-in switched on (Shift &amp; claim rules)</span>{selfOn ? <Badge tone="ok">On</Badge> : <Badge tone="warn">Off</Badge>}</li>
          <li className="flex items-start justify-between gap-2"><span>Factory email (SMTP) connected</span>
            {email?.connected ? <Badge tone="ok">Connected</Badge> : <Badge tone="warn">{email?.provider === "console" ? "Test mode" : "Not connected"}</Badge>}</li>
          <li>Each employee has an email address on their record. Without one, the supervisor marks them.</li>
        </ul>
        <p className="mt-4 text-xs text-muted">Privacy: the phone's location is read once, when they tap Check in or Check out. Only the distance from this point is stored, never where they were.</p>
      </Card>
    </div>
  );
}
