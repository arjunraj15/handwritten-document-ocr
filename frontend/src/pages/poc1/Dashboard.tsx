import { useCallback, useEffect, useState } from "react";
import { Link } from "react-router-dom";
import { api } from "../../api/client";
import type { DocumentPage } from "../../api/types";
import { errText, fmtTime } from "./review";
import { FetchButton } from "./InboxSync";
import { Alert, DocIcon, Empty, Metric, PageHead, StatusTag } from "../../components/ui";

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
  const share = (v: number | null | undefined) => (v == null ? null : v * 100);

  return (
    <section className="p1-dash">
      <PageHead
        title="Dashboard"
        sub={m?.last_sync ? `Last sync ${fmtTime(m.last_sync.at)}` : "No folder sync yet"}
        actions={<FetchButton onDone={() => { load(); loadDocs(); }} />}
      />
      {error && <Alert tone="bad">{error}</Alert>}
      {m && (
        <>
          <div className="kpis">
            <Link className="kpi" to="/poc1/documents">
              <span className="cap">Routing sheets today</span>
              <span className="kpi-val">{m.routing_sheets.today}
                {diff !== 0 && <span className={`delta ${diff > 0 ? "up" : "down"}`}>{diff > 0 ? "↑" : "↓"} {Math.abs(diff)}</span>}
              </span>
              <span className="kpi-note">{`${diff >= 0 ? "+" : ""}${diff} vs yesterday · ${m.routing_sheets.completed} read in total`}</span>
            </Link>
            <Link className={`kpi ${m.awaiting_review.sheets ? "warn" : "ok"}`} to="/poc1/review">
              <span className="cap">Awaiting review</span>
              <span className="kpi-val">{m.awaiting_review.sheets}</span>
              <span className="kpi-note">{m.awaiting_review.older_than_1_day} older than 1 day</span>
            </Link>
            <Link className={`kpi ${m.exceptions.by_severity.ERROR ? "bad" : m.exceptions.open ? "warn" : "ok"}`} to="/poc1/review">
              <span className="cap">Open exceptions</span>
              <span className="kpi-val">{m.exceptions.open}</span>
              <span className="kpi-note">{m.exceptions.by_severity.ERROR ?? 0} errors among {m.exceptions.total} found</span>
            </Link>
            <div className="kpi">
              <span className="cap">Avg review time</span>
              <span className="kpi-val">{minsec(m.review.avg_minutes_per_sheet)}</span>
              <span className="kpi-note">{m.review.avg_minutes_per_sheet == null
                ? `Shown after ${m.review.min_sample} sheets are approved (${m.review.sheets_reviewed} so far)`
                : `Target: under ${m.review.target_minutes}m · ${m.review.sheets_reviewed} sheets`}</span>
            </div>
          </div>

          <div className="p1-dash-grid">
            <section className="panel flush">
              <div className="panel-head"><h3>Recent documents</h3><Link className="ulink" to="/poc1/documents">View all</Link></div>
              <div className="tbl-wrap">
                <table className="tbl">
                  <thead><tr><th>Document</th><th>Status</th><th className="right">Fields to review</th><th /></tr></thead>
                  <tbody>
                    {docs?.items.map((d) => {
                      const rv = d.extraction?.review_count ?? 0;
                      const st = d.status === "completed" && rv > 0 ? "needs review" : d.status;
                      return (
                        <tr key={d.id}>
                          <td>
                            <div className="cell-flex">
                              <DocIcon file={d.filename} />
                              <div className="p1-dash-doc">
                                <div className="b" title={d.filename}>{d.filename}</div>
                                <div className="small muted">{fmtTime(d.created_at)} · {d.engine.toUpperCase()}</div>
                              </div>
                            </div>
                          </td>
                          <td><StatusTag status={st} /></td>
                          <td className="right num">{d.extraction ? d.extraction.review_count : "—"}</td>
                          <td className="right"><Link className="ulink" to="/poc1/documents">Open →</Link></td>
                        </tr>
                      );
                    })}
                    {docs && docs.items.length === 0 && (
                      <tr><td colSpan={4}><Empty>Nothing added yet.</Empty></td></tr>
                    )}
                  </tbody>
                </table>
              </div>
            </section>
            <section className="panel flush">
              <div className="panel-head"><h3>Processing queue</h3></div>
              <div className="panel-body">
                {(["pending", "processing", "completed", "failed"] as const).map((s) => (
                  <div key={s} className="metric-top p1-dash-qrow"><StatusTag status={s} /><b className="num">{m.queue[s]}</b></div>
                ))}
                <Metric label="Read" value={totalQueue ? (m.queue.completed / totalQueue) * 100 : null}
                        note={totalQueue ? `${m.queue.completed} of ${totalQueue}` : undefined} />
                <div className="cap p1-dash-progress">Progress</div>
                <Metric label="Exceptions reviewed" tone="amber" value={share(m.exceptions.reviewed_share)}
                        note={`${m.exceptions.decided} of ${m.exceptions.total}`} />
                <Metric label="Values matched without review" value={share(m.values.auto_matched_share)}
                        note={`${m.values.auto_matched} of ${m.values.checked}`} />
                <Metric label="Hours saved vs manual" tone="dark" value={share(m.hours_saved.share)}
                        note={m.hours_saved.share == null ? `after ${m.review.min_sample} approved sheets` : "goal 50%+"} />
                <p className="small muted p1-dash-foot">
                  Hours saved assumes {m.hours_saved.baseline_minutes_per_sheet} min of manual work per sheet: a placeholder
                  until the measured baseline is agreed.
                </p>
              </div>
            </section>
          </div>
        </>
      )}
    </section>
  );
}

export function Bar({ label, value, note }: { label: string; value: number | null; note?: string }) {
  return (
    <div className="bar">
      <div className="bar-label"><span>{label}</span><strong>{pct(value)}{note ? <span className="muted"> · {note}</span> : null}</strong></div>
      <div className="bar-track"><div className="bar-fill" style={{ width: `${Math.max(0, Math.min(1, value ?? 0)) * 100}%` }} /></div>
    </div>
  );
}
