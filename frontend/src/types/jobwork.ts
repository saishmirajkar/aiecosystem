/** Job work (Yantirka): customer DCs in, daily job log, outward challans. Counts are whole jobs. */
type UUID = string;

export interface JobCustomer {
  id: UUID; code: string; name: string; gstin: string | null; address: string | null; contact_name: string | null; phone: string | null;
  is_active: boolean;
}

export interface JobProduct {
  id: UUID; code: string; name: string; customer_id: UUID | null; customer_name: string | null; raw_material: string | null;
  unit: string; jobs_per_unit: string; drawing_no: string | null; is_active: boolean;
  /** Default jobs per hour, copied onto new DC lines of this product (set by the super admin). */
  target_jobs_per_hour: string | null;
  /** Only in the response to an edit: open DC lines that took the new target. */
  target_applied_to_open_dc_lines?: number;
}

export interface DcTotals { jobs_expected: number; finished: number; scrapped: number; dispatched: number; returned: number; to_make: number; ready: number }

export interface DcLine extends Omit<DcTotals, never> {
  id: UUID; line_no: number; product: { id: UUID; code: string; name: string }; raw_material: string | null; qty_received: string; unit: string;
  balanced: boolean; closed_pct: number;
  /** Jobs one worker should finish in an hour (set by the super admin); drives efficiency. */
  target_jobs_per_hour: string | null;
}

export interface Dc {
  id: UUID; customer: { id: UUID; code: string; name: string }; dc_number: string; dc_date: string | null; received_on: string;
  vehicle_no: string | null; notes: string | null; status: "open" | "closed"; closed_at: string | null; age_days: number;
  totals: DcTotals; lines: DcLine[];
}

export interface WorkerTotal {
  employee: { id: UUID; employee_code: string; full_name: string }; done: number; scrap: number; days: number;
}

export interface JobLogRow {
  id: UUID; work_date: string; qty_done: number; qty_scrap: number; scrap_reason: string | null; notes: string | null;
  source: "self" | "supervisor"; created_at: string; employee: { id: UUID; employee_code: string; full_name: string };
  dc_line_id: UUID; dc_id: UUID; dc_number: string; customer_name: string; product_name: string; checked_in: boolean | null;
}

export interface DcDetail extends Dc {
  workers: (WorkerTotal & { last_date: string })[];
  logs: JobLogRow[];
  challans: { id: UUID; number: string; challan_date: string; status: string; qty_ok: number; qty_returned: number }[];
}

export interface OpenLine extends DcLine { dc_id: UUID; dc_number: string; received_on: string; customer: { id: UUID; name: string } }

export interface Challan {
  id: UUID; number: string; challan_date: string; vehicle_no: string | null; notes: string | null; status: "issued" | "cancelled";
  cancelled_at: string | null; cancel_reason: string | null; created_at: string;
  customer: { id: UUID; code: string; name: string; gstin: string | null; address: string | null };
  lines: { id: UUID; dc_line_id: UUID; dc_id: UUID; dc_number: string; dc_date: string | null; product_name: string; product_code: string;
    raw_material: string | null; qty_ok: number; qty_returned: number; return_reason: string | null }[];
  total_ok: number; total_returned: number; dc_numbers: string[];
}

export interface JobDashboard {
  date: string; open_dcs: number; jobs_to_make: number; ready_to_dispatch: number;
  oldest_open: { id: UUID; dc_number: string; customer_name: string; days: number } | null;
  today: { done: number; scrap: number; logged_without_check_in: number;
    by_worker: (WorkerTotal & { dcs: string[]; checked_in: boolean })[] };
  attendance: { scheduled: number; checked_in: number; flagged: number };
  dcs: Dc[];
  recent_challans: { id: UUID; number: string; challan_date: string; customer_name: string; total_ok: number; dc_numbers: string[] }[];
}

export interface OutputReport {
  date_from: string; date_to: string; total_done: number; total_scrap: number;
  by_worker: (WorkerTotal & { unchecked_days: string[] })[];
  rows: { work_date: string; employee: WorkerTotal["employee"]; dc_id: UUID; dc_number: string; customer_name: string; product_name: string;
    done: number; scrap: number; checked_in: boolean }[];
}

export interface MyWork {
  date: string; employee: WorkerTotal["employee"]; checked_in_today: boolean; today: JobLogRow[]; today_done: number;
  week: { date: string; done: number }[]; week_done: number; open_lines: OpenLine[];
}

export interface CheckInStatus {
  location_check: boolean; location_name: string | null; radius_m: number | null; email: string | null;
  email_channel: "smtp" | "console" | "none"; self_check_in: boolean;
}

export interface CodeChallenge {
  challenge_id: UUID; sent_to: string; expires_at: string; distance_m: number; radius_m: number; location_name: string;
  flags: string[]; delivery: "smtp" | "console"; resend_after_seconds: number;
  /** Test and demo systems without email only: the code itself. Never sent by a production server. */
  dev_code?: string;
}
