import { useEffect, useState } from "react";
import { api } from "../../api/client";
import { Bar, minsec, pct, useMetrics } from "./Dashboard";
import { CODE_TEXT, errText, fmtTime } from "./review";

interface AuditEvent { at: string; user: string | null; kind: string; action: string; value: string; source: string;
  code: string | null; note: string | null }

export default function Audit() {
  const { m, error } = useMetrics();
  const [log, setLog] = useState<AuditEvent[]>([]);
  const [logError, setLogError] = useState<string | null>(null);
  useEffect(() => {
    api.get<AuditEvent[]>("/audit", { params: { limit: 300 } }).then((r) => setLog(r.data))
      .catch((e) => setLogError(errText(e, "Failed to load the audit log")));
  }, []);
  const types = m ? Object.entries(m.exceptions.by_type) : [];
  const maxType = Math.max(1, ...types.map(([, n]) => n));

  return (
    <section>
      <div className="section-head">
        <h2>Audit & metrics</h2>
        <a className="export" href="/api/v1/audit.csv" download>Audit log (CSV)</a>
        <a className="export" href="/api/v1/review/report.xlsx" download>Excel report</a>
      </div>
      {(error || logError) && <div className="error">{error ?? logError}</div>}
      {m && (
        <div className="kpis">
          <div className="kpi">
            <span className="muted">Hours saved vs manual</span>
            <strong className="kpi-value">{pct(m.hours_saved.share)}</strong>
            <span className="muted small">
              {m.hours_saved.share == null ? `Shown after ${m.review.min_sample} sheets are approved · ` : "Target 50%+ · "}
              assumes {m.hours_saved.baseline_minutes_per_sheet} min/sheet by hand
            </span>
          </div>
          <div className="kpi">
            <span className="muted">Exceptions caught</span>
            <strong className="kpi-value">{m.exceptions.total}</strong>
            <span className="muted small">{m.exceptions.decided} decided · {m.exceptions.open} open</span>
          </div>
          <div className="kpi">
            <span className="muted">Active reviewers</span>
            <strong className="kpi-value">{m.review.active_reviewers_28d}</strong>
            <span className="muted small">Last 28 days · avg {minsec(m.review.avg_minutes_per_sheet)} per sheet</span>
          </div>
          <div className="kpi">
            <span className="muted">Writes to the business system</span>
            <strong className="kpi-value">{m.writes_to_business_system}</strong>
            <span className="muted small">Required: zero (read-only pilot)</span>
          </div>
        </div>
      )}

      {m && (
        <div className="dash">
          <div className="panel">
            <div className="panel-head"><strong>Exceptions by type</strong></div>
            {types.map(([code, n]) => (
              <div key={code} className="hbar">
                <span>{CODE_TEXT[code] ?? code}</span>
                <div className="bar-track"><div className="bar-fill" style={{ width: `${(n / maxType) * 100}%` }} /></div>
                <strong>{n}</strong>
              </div>
            ))}
            {!types.length && <p className="muted">None yet.</p>}
          </div>
          <div className="panel">
            <div className="panel-head"><strong>Quality</strong></div>
            <Bar label="Values matched without review" value={m.values.auto_matched_share}
                 note={`${m.values.auto_matched} of ${m.values.checked}`} />
            <Bar label="Exceptions reviewed" value={m.exceptions.reviewed_share} />
            <Bar label="Sheets approved for billing" value={m.routing_sheets.completed ? m.routing_sheets.approved / m.routing_sheets.completed : null}
                 note={`${m.routing_sheets.approved} of ${m.routing_sheets.completed}`} />
            <p className="muted small">
              Job data snapshot: {m.job_data.imported_at ? fmtTime(m.job_data.imported_at) : "none imported"}.
              Reconciliation-time trend per billing day needs a few weeks of use; it starts filling in during the pilot.
            </p>
          </div>
        </div>
      )}

      <div className="panel">
        <div className="panel-head"><strong>Audit log</strong><span className="muted">every decision, approval, import and sync</span></div>
        <div className="table-scroll">
          <table>
            <thead><tr><th>Time</th><th>User</th><th>Action</th><th>Value</th><th>Source</th><th>Note</th></tr></thead>
            <tbody>
              {log.map((e, i) => (
                <tr key={i}>
                  <td>{fmtTime(e.at)}</td><td>{e.user ?? "—"}</td>
                  <td>{e.action}{e.code ? <span className="muted"> · {CODE_TEXT[e.code] ?? e.code}</span> : null}</td>
                  <td>{e.value}</td><td className="muted">{e.source}</td><td>{e.note}</td>
                </tr>
              ))}
              {!log.length && <tr><td colSpan={6} className="muted">Nothing recorded yet.</td></tr>}
            </tbody>
          </table>
        </div>
      </div>
    </section>
  );
}
