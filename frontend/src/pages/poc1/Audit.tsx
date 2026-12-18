import { useEffect, useState } from "react";
import { api } from "../../api/client";
import { Alert, Avatar, Empty, Icon, Meter, Metric, PageHead } from "../../components/ui";
import { minsec, pct, useMetrics } from "./Dashboard";
import { CODE_TEXT, errText, fmtTime } from "./review";

export interface AuditEvent { at: string; user: string | null; kind: string; action: string; value: string; source: string;
  code: string | null; note: string | null }

/** Mismatch-type codes get a red bar, reading doubts amber (as in the mockup). */
export const isMismatchCode = (code: string) => /MISMATCH|CHANGED|DUPLICATE|NOT_FOUND|NOT_ON_ORDER|NOT_ORDERED|NEAR_MATCH|IMPLAUSIBLE|REFERENCED/.test(code);
const share = (v: number | null | undefined) => (v == null ? null : v * 100);

export default function Audit() {
  const { m, error } = useMetrics();
  const [log, setLog] = useState<AuditEvent[]>([]);
  const [logError, setLogError] = useState<string | null>(null);
  useEffect(() => {
    api.get<AuditEvent[]>("/audit", { params: { limit: 300 } }).then((r) => setLog(r.data))
      .catch((e) => setLogError(errText(e, "Failed to load the audit log")));
  }, []);
  const types = m ? Object.entries(m.exceptions.by_type).sort((a, b) => b[1] - a[1]) : [];
  const maxType = Math.max(1, ...types.map(([, n]) => n));

  return (
    <section className="audit-page">
      <PageHead title="Audit & metrics" actions={<>
        <a className="btn sm" href="/api/v1/audit.csv" download><Icon name="download" size={14} />Audit log (CSV)</a>
        <a className="btn sm" href="/api/v1/review/report.xlsx" download><Icon name="download" size={14} />Excel report</a>
      </>} />
      {(error || logError) && <Alert tone="bad">{error ?? logError}</Alert>}
      {m && (
        <div className="kpis">
          <div className="kpi">
            <span className="cap">Hours saved vs manual</span>
            <strong className="kpi-value">{pct(m.hours_saved.share)}</strong>
            <span className="kpi-note">
              {m.hours_saved.share == null ? `Shown after ${m.review.min_sample} sheets are approved · ` : "Target 50%+ · "}
              assumes {m.hours_saved.baseline_minutes_per_sheet} min/sheet by hand
            </span>
          </div>
          <div className={`kpi ${m.exceptions.open ? "warn" : "ok"}`}>
            <span className="cap">Exceptions caught</span>
            <strong className="kpi-value">{m.exceptions.total}</strong>
            <span className="kpi-note">{m.exceptions.decided} decided · {m.exceptions.open} open</span>
          </div>
          <div className="kpi">
            <span className="cap">Active reviewers</span>
            <strong className="kpi-value">{m.review.active_reviewers_28d}</strong>
            <span className="kpi-note">Last 28 days · avg {minsec(m.review.avg_minutes_per_sheet)} per sheet</span>
          </div>
          <div className={`kpi ${m.writes_to_business_system ? "bad" : "ok"}`}>
            <span className="cap">Writes to the business system</span>
            <strong className="kpi-value">{m.writes_to_business_system}</strong>
            <span className="kpi-note">Required: zero (read-only pilot)</span>
          </div>
        </div>
      )}

      {m && (
        <div className="audit-grid">
          <section className="panel flush">
            <div className="panel-head"><h3>Exceptions by type</h3></div>
            <div className="panel-body">
              {types.length ? (
                <div className="hbars">
                  {types.map(([code, n]) => (
                    <div key={code} className="hb">
                      <span title={CODE_TEXT[code] ?? code}>{CODE_TEXT[code] ?? code}</span>
                      <Meter value={(n / maxType) * 100} tone={isMismatchCode(code) ? "rose" : "amber"} label={CODE_TEXT[code] ?? code} />
                      <b className="num right">{n}</b>
                    </div>
                  ))}
                </div>
              ) : <Empty>None yet.</Empty>}
            </div>
          </section>
          <section className="panel flush">
            <div className="panel-head"><h3>Quality</h3></div>
            <div className="panel-body">
              <Metric label="Values matched without review" value={share(m.values.auto_matched_share)}
                note={`${m.values.auto_matched} of ${m.values.checked}`} />
              <Metric label="Exceptions reviewed" value={share(m.exceptions.reviewed_share)}
                note={`${m.exceptions.decided} of ${m.exceptions.total}`} tone="amber" />
              <Metric label="Sheets approved for billing"
                value={m.routing_sheets.completed ? (m.routing_sheets.approved / m.routing_sheets.completed) * 100 : null}
                note={`${m.routing_sheets.approved} of ${m.routing_sheets.completed}`} tone="dark" />
              <p className="small muted audit-quality-note">
                Job data snapshot: {m.job_data.imported_at ? fmtTime(m.job_data.imported_at) : "none imported"}.
                Reconciliation-time trend per billing day needs a few weeks of use; it starts filling in during the pilot.
              </p>
            </div>
          </section>
        </div>
      )}

      <AuditLog log={log} codeText={CODE_TEXT} first="Time" second="User" />
    </section>
  );
}

/** Audit log panel shared by both pilots' Audit & metrics pages. */
export function AuditLog({ log, codeText, first, second }: {
  log: AuditEvent[]; codeText: Record<string, string>; first: string; second: string;
}) {
  return (
    <section className="panel flush">
      <div className="panel-head"><h3>Audit log</h3><span className="small muted">every decision, approval, import and sync</span></div>
      <div className="tbl-wrap">
        <table className="tbl audit-log">
          <thead><tr><th>{first}</th><th>{second}</th><th>Action</th><th className="right">Value</th><th>Source</th><th>Note</th></tr></thead>
          <tbody>
            {log.map((e, i) => (
              <tr key={i}>
                <td className="nowrap muted">{fmtTime(e.at)}</td>
                <td className="nowrap">{e.user ? <span className="audit-user"><Avatar name={e.user} small />{e.user}</span> : "—"}</td>
                <td>{e.action}{e.code ? <span className="muted"> · {codeText[e.code] ?? e.code}</span> : null}</td>
                <td className="num">{e.value}</td>
                <td className="small muted">{e.source}</td>
                <td className="small muted">{e.note}</td>
              </tr>
            ))}
            {!log.length && <tr><td colSpan={6} className="empty">Nothing recorded yet.</td></tr>}
          </tbody>
        </table>
      </div>
    </section>
  );
}
