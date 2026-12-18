import { useEffect, useState } from "react";
import { api } from "../../api/client";
import { Alert, Empty, Icon, Meter, Metric, PageHead } from "../../components/ui";
import { minsec, pct } from "../poc1/Dashboard";
import { AuditLog, isMismatchCode, type AuditEvent } from "../poc1/Audit";
import { errText } from "../poc1/review";
import { CODE_TEXT, useMetrics2 } from "./shared";

export default function Poc2Audit() {
  const { m } = useMetrics2();
  const [log, setLog] = useState<AuditEvent[]>([]);
  const [err, setErr] = useState<string | null>(null);
  useEffect(() => { api.get<AuditEvent[]>("/po-audit", { params: { limit: 300 } }).then((r) => setLog(r.data)).catch((e) => setErr(errText(e, "Failed to load the audit log"))); }, []);
  const types = m ? Object.entries(m.exceptions.by_type).sort((a, b) => b[1] - a[1]) : [];
  const max = Math.max(1, ...types.map(([, n]) => n));
  return (
    <section className="audit-page">
      <PageHead title="Audit & metrics" actions={<>
        <a className="btn sm" href="/api/v1/po-audit.csv" download><Icon name="download" size={14} />Audit log (CSV)</a>
        <a className="btn sm" href="/api/v1/po-review/report.xlsx" download><Icon name="download" size={14} />Excel report</a>
      </>} />
      {err && <Alert tone="bad">{err}</Alert>}
      {m && (
        <>
          <div className="kpis">
            <div className="kpi">
              <span className="cap">Hours saved vs manual</span>
              <strong className="kpi-value">{pct(m.hours_saved.share)}</strong>
              <span className="kpi-note">{m.hours_saved.share == null ? `Shown after ${m.review.min_sample} POs are approved · ` : "Target 50%+ · "}assumes {m.hours_saved.baseline_minutes_per_po} min/PO by hand</span>
            </div>
            <div className={`kpi ${m.exceptions.open ? "warn" : "ok"}`}>
              <span className="cap">Differences caught</span>
              <strong className="kpi-value">{m.exceptions.total}</strong>
              <span className="kpi-note">{m.exceptions.decided} decided · {m.exceptions.open} open</span>
            </div>
            <div className="kpi">
              <span className="cap">Active reviewers</span>
              <strong className="kpi-value">{m.review.active_reviewers_28d}</strong>
              <span className="kpi-note">Last 28 days · avg {minsec(m.review.avg_minutes_per_po)} per PO</span>
            </div>
            <div className={`kpi ${m.writes_to_business_system ? "bad" : "ok"}`}>
              <span className="cap">Writes to the business system</span>
              <strong className="kpi-value">{m.writes_to_business_system}</strong>
              <span className="kpi-note">Required: zero (read-only pilot)</span>
            </div>
          </div>
          <div className="audit-grid">
            <section className="panel flush">
              <div className="panel-head"><h3>Differences by type</h3></div>
              <div className="panel-body">
                {types.length ? (
                  <div className="hbars">
                    {types.map(([c, n]) => (
                      <div key={c} className="hb">
                        <span title={CODE_TEXT[c] ?? c}>{CODE_TEXT[c] ?? c}</span>
                        <Meter value={(n / max) * 100} tone={isMismatchCode(c) ? "rose" : "amber"} label={CODE_TEXT[c] ?? c} />
                        <b className="num right">{n}</b>
                      </div>
                    ))}
                  </div>
                ) : <Empty>None yet.</Empty>}
              </div>
            </section>
            <section className="panel flush">
              <div className="panel-head"><h3>Values matched without review</h3></div>
              <div className="panel-body">
                <Metric label="Values read" value={m.values.auto_matched_share == null ? null : m.values.auto_matched_share * 100}
                  note={`${m.values.auto_matched} of ${m.values.checked}`} />
              </div>
            </section>
          </div>
        </>
      )}
      <AuditLog log={log} codeText={CODE_TEXT} first="When" second="Who" />
    </section>
  );
}
