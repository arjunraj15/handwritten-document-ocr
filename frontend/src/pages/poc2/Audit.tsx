import { useEffect, useState } from "react";
import { api } from "../../api/client";
import { Bar, minsec, pct } from "../poc1/Dashboard";
import { errText, fmtTime } from "../poc1/review";
import { CODE_TEXT, useMetrics2 } from "./shared";

interface Ev { at: string; user: string | null; kind: string; action: string; value: string; source: string; code: string | null; note: string | null }

export default function Poc2Audit() {
  const { m } = useMetrics2();
  const [log, setLog] = useState<Ev[]>([]);
  const [err, setErr] = useState<string | null>(null);
  useEffect(() => { api.get<Ev[]>("/po-audit", { params: { limit: 300 } }).then((r) => setLog(r.data)).catch((e) => setErr(errText(e, "Failed to load the audit log"))); }, []);
  const types = m ? Object.entries(m.exceptions.by_type) : [];
  const max = Math.max(1, ...types.map(([, n]) => n));
  return (
    <section>
      <div className="section-head">
        <h2>Audit & metrics</h2>
        <a className="export" href="/api/v1/po-audit.csv" download>Audit log (CSV)</a>
        <a className="export" href="/api/v1/po-review/report.xlsx" download>Excel report</a>
      </div>
      {err && <div className="error">{err}</div>}
      {m && (
        <>
          <div className="kpis">
            <div className="kpi"><span className="muted">Hours saved vs manual</span><strong className="kpi-value">{pct(m.hours_saved.share)}</strong>
              <span className="muted small">{m.hours_saved.share == null ? `Shown after ${m.review.min_sample} POs are approved · ` : "Target 50%+ · "}assumes {m.hours_saved.baseline_minutes_per_po} min/PO by hand</span></div>
            <div className="kpi"><span className="muted">Differences caught</span><strong className="kpi-value">{m.exceptions.total}</strong><span className="muted small">{m.exceptions.decided} decided · {m.exceptions.open} open</span></div>
            <div className="kpi"><span className="muted">Active reviewers</span><strong className="kpi-value">{m.review.active_reviewers_28d}</strong><span className="muted small">Last 28 days · avg {minsec(m.review.avg_minutes_per_po)} per PO</span></div>
            <div className="kpi"><span className="muted">Writes to the business system</span><strong className="kpi-value">{m.writes_to_business_system}</strong><span className="muted small">Required: zero (read-only pilot)</span></div>
          </div>
          <div className="dash">
            <div className="panel">
              <div className="panel-head"><strong>Differences by type</strong></div>
              {types.map(([c, n]) => (<div key={c} className="bar"><div className="bar-label"><span>{CODE_TEXT[c] ?? c}</span><strong>{n}</strong></div><div className="bar-track"><div className="bar-fill" style={{ width: `${(n / max) * 100}%` }} /></div></div>))}
              {!types.length && <p className="muted">None yet.</p>}
            </div>
            <div className="panel">
              <div className="panel-head"><strong>Values matched without review</strong></div>
              <Bar label="Handwritten values" value={m.values.auto_matched_share} note={`${m.values.auto_matched} of ${m.values.checked}`} />
            </div>
          </div>
        </>
      )}
      <div className="panel">
        <div className="panel-head"><strong>Audit log</strong></div>
        <div className="table-scroll">
          <table>
            <thead><tr><th>When</th><th>Who</th><th>Action</th><th>Value</th><th>Source</th><th>Note</th></tr></thead>
            <tbody>
              {log.map((e, i) => (<tr key={i}><td>{fmtTime(e.at)}</td><td>{e.user ?? ""}</td><td>{e.action}</td><td>{e.value}</td><td className="muted">{e.source}</td><td className="muted">{e.note}</td></tr>))}
              {!log.length && <tr><td colSpan={6} className="muted">Nothing recorded yet.</td></tr>}
            </tbody>
          </table>
        </div>
      </div>
    </section>
  );
}
