import { useEffect, useState } from "react";
import { ApiError, api } from "../../api/client";

export interface Decision {
  id: string; action: string; old_value: string; new_value: string | null; reviewer: string; comment: string; decided_at: string;
}
export interface QueueItem {
  id: string; document_id: string; file: string; job_no: string | null; priority_customer: boolean;
  code: string; severity: "ERROR" | "WARN" | "INFO"; row: number | null; op_seq: number | null; field: string;
  sheet_value: string; job_data_value: string; suggested_value: string | null; message: string; cell_ids: string[];
  state: "open" | "accepted" | "corrected" | "held"; decision: Decision | null;
}
export interface Line {
  document_id: string; file: string; job: string; op_seq: number; work_center: string; sheet_hours: number;
  job_data_hours: number | null; approved_hours: number; rate: number | null; amount: number | null;
  status: "READY" | "REVIEW" | "HOLD"; exception_codes: string[]; sheet_approved_by: string | null; billable: boolean;
}
export interface Sheet {
  document_id: string; file: string; job: string; open: number; held: number; can_approve: boolean;
  approved_by: string | null; approved_at: string | null; approval_comment: string | null; lines: Line[];
  duplicate_of?: string | null; unpriced?: string[];
}

export const CODE_TEXT: Record<string, string> = {
  JOB_NOT_FOUND: "Job not found", JOB_REF_UNCLEAR: "Job no. unclear", HOURS_MISMATCH: "Hours mismatch",
  QTY_MISMATCH: "Qty mismatch", IMPLAUSIBLE_HOURS: "Implausible hours", DUPLICATE_ENTRY: "Duplicate entry",
  MULTI_DAY_SPLIT: "Split over days", MISSED_SCAN: "No time scan", MISSING_ON_ROUTING: "Missing on sheet",
  MISSING_IN_JOB_DATA: "Op not in job data", MISSING_VALUE: "Missing value", UNIT_NORMALIZED: "Unit converted",
  AMBIGUOUS_CHARACTER: "Ambiguous character", LOW_CONTRAST_INK: "Faint ink", CORRECTION_ON_SHEET: "Correction on sheet",
  UNCERTAIN_READING: "Uncertain reading", DUPLICATE_SHEET: "Duplicate upload", NO_RATE: "No rate",
};

export const ACTION_TEXT: Record<string, string> = {
  accept_sheet: "Accepted sheet value", accept_job_data: "Accepted job data value", correct: "Corrected",
  hold: "Put on hold", reopen: "Reopened",
};

export const errText = (e: unknown, fallback: string) => (e instanceof ApiError ? e.message : fallback);
export const fmtTime = (iso: string | null) => (iso ? new Date(iso).toLocaleString() : "");
export const money = (v: number | null) => (v == null ? "" : v.toLocaleString(undefined, { style: "currency", currency: "USD" }));

const KEY = "poc1.reviewer";
/** Fired when a reviewer picks their name (the top bar avatar listens). */
export const REVIEWER_CHANGED = "reviewer:changed";

/** The reviewer's name, picked from the server's list and remembered in this browser. */
export function useReviewer() {
  const [names, setNames] = useState<string[]>([]);
  const [name, setName] = useState<string>(() => localStorage.getItem(KEY) ?? "");
  useEffect(() => {
    api.get<string[]>("/reviewers").then((r) => setNames(r.data)).catch(() => undefined);
  }, []);
  const choose = (n: string) => {
    setName(n);
    localStorage.setItem(KEY, n);
    window.dispatchEvent(new Event(REVIEWER_CHANGED));
  };
  // With a single reviewer on the list it is the default, so nobody has to pick a name first.
  const current = names.includes(name) ? name : names.length === 1 ? names[0] : "";
  useEffect(() => {  // remember an auto-picked name too, so the top bar avatar shows it
    if (current && localStorage.getItem(KEY) !== current) {
      localStorage.setItem(KEY, current);
      window.dispatchEvent(new Event(REVIEWER_CHANGED));
    }
  }, [current]);
  return { names, name: current, choose };
}

export function ReviewerPicker({ names, name, choose, label = "Reviewer" }: ReturnType<typeof useReviewer> & { label?: string }) {
  const missing = !name;
  return (
    <label className="reviewer">
      {label}
      <select value={name} onChange={(e) => choose(e.target.value)} className={missing ? "invalid" : undefined} aria-invalid={missing}>
        <option value="">Choose your name…</option>
        {names.map((n) => <option key={n} value={n}>{n}</option>)}
      </select>
    </label>
  );
}
