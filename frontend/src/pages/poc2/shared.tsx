import { useCallback, useEffect, useState } from "react";
import { api } from "../../api/client";

export interface Poc2Metrics {
  purchase_orders: { total: number; today: number; completed: number; matched: number; approved: number; blocked: number };
  queue: Record<"pending" | "processing" | "completed" | "failed", number>;
  awaiting_review: { pos: number };
  exceptions: { total: number; open: number; decided: number; by_type: Record<string, number>; by_severity: Record<string, number> };
  values: { checked: number; auto_matched: number; auto_matched_share: number | null };
  review: { pos_reviewed: number; min_sample: number; avg_minutes_per_po: number | null; target_minutes: number; active_reviewers_28d: number };
  hours_saved: { baseline_minutes_per_po: number; baseline_is_assumption: boolean; share: number | null };
  writes_to_business_system: number;
  sales_orders: { batch_id: string | null; imported_at: string | null; quotes: number | null };
  last_sync: { at: string; by: string; found: number; new: number; duplicates: number; rejected: number } | null;
}

export type Severity = "ERROR" | "WARN" | "INFO";
export interface Decision { id: string; action: string; old_value: string; new_value: string | null; reviewer: string; comment: string; decided_at: string }
export interface PoFinding {
  id: string; code: string; severity: Severity; row: number | null; so_line: number | null; field: string; po_value: string;
  so_value: string; message: string; suggested_value: string | null; allowed: string[]; decision: Decision | null;
}
export interface OrderRow {
  so_line: number; part_no: string; so_qty: number; po_qty: number | null; qty: number; so_price: number; po_price: number | null;
  price: number; so_date: string | null; po_date: string | null; date: string | null; terms: string | null; source_po_lines: number[];
  status: "READY" | "REVIEW" | "HOLD"; line_total: number;
}
export interface PoState {
  document_id: string; file: string; po_id: string | null; quote_id: string | null; blocked: boolean; status: "READY" | "REVIEW" | "HOLD";
  open: number; held: number; errors: number; approved_by: string | null; approved_at: string | null; terms: string | null;
  can_approve: boolean; approval_comment: string | null; order: OrderRow[]; exceptions: PoFinding[];
}
export interface QueueRow {
  document_id: string; file: string; po_id: string | null; quote_id: string | null; blocked: boolean; status: string; open: number;
  held: number; errors: number; approved_by: string | null; approved_at: string | null;
}

export const CODE_TEXT: Record<string, string> = {
  QUOTE_NOT_FOUND: "Quote not found", QUOTE_NOT_REFERENCED: "No quote on the PO", DUPLICATE_PO: "PO already received",
  QTY_CHANGED: "Quantity changed", PRICE_CHANGED: "Price changed", DATE_CHANGED: "Date changed", TERMS_CHANGED: "Terms changed",
  PART_NOT_ON_ORDER: "Part not on the order", PART_NO_NEAR_MATCH: "Part number looks mistyped", SO_LINE_NOT_ORDERED: "Order line not on the PO",
  AMBIGUOUS_CHARACTER: "Ambiguous character", CORRECTION_ON_PO: "Correction on the PO", DITTO_MARK: "Ditto mark",
  UNCERTAIN_READING: "Uncertain reading", SPLIT: "Split over lines", REORDERED: "Lines in another order", VALUE_NORMALIZED: "Written another way",
};
export const FIELD_TEXT: Record<string, string> = {
  qty: "Quantity", unit_price: "Unit price", requested_date: "Requested date", terms: "Payment terms", part_no: "Part no.",
  quote_no: "Quote no.", po_no: "PO no.", line_no: "Line",
};
export const ACTION_TEXT: Record<string, string> = {
  use_po: "Used the PO value", keep_order: "Kept the order value", enter: "Entered a value", reject_line: "Rejected the line",
  hold: "Put on hold", accept_sheet: "Accepted the reading", reopen: "Reopened",
};

export const POC2_CHANGED = "poc2:changed";
export const announce2 = () => window.dispatchEvent(new Event(POC2_CHANGED));

export function useMetrics2() {
  const [m, setM] = useState<Poc2Metrics | null>(null);
  const load = useCallback(() => { api.get<Poc2Metrics>("/metrics/poc2").then((r) => setM(r.data)).catch(() => undefined); }, []);
  useEffect(load, [load]);
  return { m, load };
}

const KEY = "poc2.reviewer";
export function useReviewer2() {
  const [names, setNames] = useState<string[]>([]);
  const [name, setName] = useState<string>(() => localStorage.getItem(KEY) ?? "");
  useEffect(() => { api.get<string[]>("/po-review/reviewers").then((r) => setNames(r.data)).catch(() => undefined); }, []);
  const choose = (n: string) => { setName(n); localStorage.setItem(KEY, n); window.dispatchEvent(new Event("reviewer:changed")); };
  const current = names.includes(name) ? name : names.length === 1 ? names[0] : "";
  useEffect(() => {  // remember an auto-picked name too, so the top bar avatar shows it
    if (current && localStorage.getItem(KEY) !== current) {
      localStorage.setItem(KEY, current);
      window.dispatchEvent(new Event("reviewer:changed"));
    }
  }, [current]);
  return { names, name: current, choose };
}
export function ReviewerPicker2({ names, name, choose, label = "Reviewer" }: ReturnType<typeof useReviewer2> & { label?: string }) {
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

export const money2 = (v: number | null | undefined) => (v == null ? "" : v.toLocaleString(undefined, { style: "currency", currency: "USD" }));
export const num = (v: number | null | undefined) => (v == null ? "" : String(v));
