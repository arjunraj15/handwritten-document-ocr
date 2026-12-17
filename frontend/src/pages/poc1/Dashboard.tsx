import { useCallback, useEffect, useState } from "react";
import { Link } from "react-router-dom";
import { api } from "../../api/client";
import type { DocumentPage } from "../../api/types";
import { errText, fmtTime } from "./review";
import { FetchButton } from "./InboxSync";

export interface Metrics {
  routing_sheets: { total: number; today: number; yesterday: number; completed: number; approved: number };
  queue: Record<"pending" | "processing" | "completed" | "failed", number>;
  awaiting_review: { sheets: number; older_than_1_day: number };
  exceptions: { total: number; open: number; decided: number; reviewed_share: number | null;
    by_type: Record<string, number>; by_severity: Record<string, number> };
  values: { checked: number; auto_matched: number; auto_matched_share: number | null };
  review: { sheets_reviewed: number; min_sample: number; avg_minutes_per_sheet: number | null; target_minutes: number;
    active_reviewers_28d: number };
  hours_saved: { baseline_minutes_per_sheet: number; baseline_is_assumption: boolean; share: number | null };
  writes_to_business_system: number;
  job_data: { batch_id: string | null; imported_at: string | null };
  last_sync: { at: string; by: string; found: number; new: number; duplicates: number; rejected: number } | null;
}

export const pct = (v: number | null | undefined) => (v == null ? "—" : `${Math.round(v * 100)}%`);
export const minsec = (m: number | null | undefined) => {
  if (m == null) return "—";
  const s = Math.round(m * 60);
  return `${Math.floor(s / 60)}m ${String(s % 60).padStart(2, "0")}s`;
};

export function useMetrics() {
  const [m, setM] = useState<Metrics | null>(null);
  const [error, setError] = useState<string | null>(null);
  const load = useCallback(() => {
    api.get<Metrics>("/metrics/poc1").then((r) => setM(r.data)).catch((e) => setError(errText(e, "Failed to load metrics")));
  }, []);
  useEffect(load, [load]);
  return { m, error, load };
}

export default function Dashboard() {
  const { m, error, load } = useMetrics();
  const [docs, setDocs] = useState<DocumentPage | null>(null);
  const loadDocs = useCallback(() => {
    api.get<DocumentPage>("/documents", { params: { limit: 8 } }).then((r) => setDocs(r.data)).catch(() => undefined);
  }, []);
  useEffect(loadDocs, [loadDocs]);
  const diff = m ? m.routing_sheets.today - m.routing_sheets.yesterday : 0;
  const totalQueue = m ? Object.values(m.queue).reduce((a, b) => a + b, 0) : 0;

  return (
    <section>
      <div className="section-head">
        <h2>Dashboard</h2>
        <span className="muted">
          {m?.last_sync ? `Last sync ${fmtTime(m.last_sync.at)}` : "No folder sync yet"}
        </span>
        <FetchButton onDone={() => { load(); loadDocs(); }} />
      </div>
      {error && <div className="error">{error}</div>}
      {m && (
        <>
          <div className="kpis">
            <Kpi label="Routing sheets today" value={m.routing_sheets.today}
                 note={`${diff >= 0 ? "+" : ""}${diff} vs yesterday · ${m.routing_sheets.completed} read in total`} />
            <Kpi label="Awaiting review" value={m.awaiting_review.sheets} to="/poc1/review"
                 note={`${m.awaiting_review.older_than_1_day} older than 1 day`} />
            <Kpi label="Open exceptions" value={m.exceptions.open} to="/poc1/review"
                 note={`${m.exceptions.by_severity.ERROR ?? 0} errors among ${m.exceptions.total} found`} />
            <Kpi label="Avg review time" value={minsec(m.review.avg_minutes_per_sheet)}
                 note={m.review.avg_minutes_per_sheet == null
                   ? `Shown after ${m.review.min_sample} sheets are approved (${m.review.sheets_reviewed} so far)`
                   : `Target: under ${m.review.target_minutes}m · ${m.review.sheets_reviewed} sheets`} />
          </div>

          <div className="dash">
            <div className="panel">
              <div className="panel-head"><strong>Recent documents</strong><Link to="/poc1/documents">View all</Link></div>
              <table>
                <thead><tr><th>Document</th><th>Status</th><th>Fields to review</th><th /></tr></thead>
                <tbody>
                  {docs?.items.map((d) => (
                    <tr key={d.id}>
                      <td>{d.filename}</td>
                      <td><span className={`badge ${d.status}`}>{d.status === "completed" && (d.extraction?.review_count ?? 0) > 0 ? "needs review" : d.status}</span></td>
                      <td>{d.extraction ? d.extraction.review_count : "—"}</td>
                      <td><Link to="/poc1/documents">Open →</Link></td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
            <div className="panel">
              <div className="panel-head"><strong>Processing queue</strong></div>
              {(["pending", "processing", "completed", "failed"] as const).map((s) => (
                <div key={s} className="qrow"><span className={`badge ${s}`}>{s}</span><strong>{m.queue[s]}</strong></div>
              ))}
              <Bar label="Read" value={totalQueue ? m.queue.completed / totalQueue : null} />
              <div className="panel-head gap"><strong>Progress</strong></div>
              <Bar label="Exceptions reviewed" value={m.exceptions.reviewed_share}
                   note={`${m.exceptions.decided} of ${m.exceptions.total}`} />
              <Bar label="Values matched without review" value={m.values.auto_matched_share}
                   note={`${m.values.auto_matched} of ${m.values.checked}`} />
              <Bar label="Hours saved vs manual" value={m.hours_saved.share}
                   note={m.hours_saved.share == null ? `after ${m.review.min_sample} approved sheets` : "goal 50%+"} />
              <p className="muted small">
                Hours saved assumes {m.hours_saved.baseline_minutes_per_sheet} min of manual work per sheet: a placeholder
                until the measured baseline is agreed.
              </p>
            </div>
          </div>
        </>
      )}
    </section>
  );
}

function Kpi({ label, value, note, to }: { label: string; value: number | string; note: string; to?: string }) {
  const body = (
    <>
      <span className="muted">{label}</span>
      <strong className="kpi-value">{value}</strong>
      <span className="muted small">{note}</span>
    </>
  );
  return to ? <Link to={to} className="kpi">{body}</Link> : <div className="kpi">{body}</div>;
}

export function Bar({ label, value, note }: { label: string; value: number | null; note?: string }) {
  return (
    <div className="bar">
      <div className="bar-label"><span>{label}</span><strong>{pct(value)}{note ? <span className="muted"> · {note}</span> : null}</strong></div>
      <div className="bar-track"><div className="bar-fill" style={{ width: `${Math.max(0, Math.min(1, value ?? 0)) * 100}%` }} /></div>
    </div>
  );
}
