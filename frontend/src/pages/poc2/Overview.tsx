import { Link } from "react-router-dom";
import { Bar, minsec } from "../poc1/Dashboard";
import { fmtTime } from "../poc1/review";
import { useMetrics2 } from "./shared";

function Kpi({ label, value, note, to }: { label: string; value: number | string; note: string; to?: string }) {
  const body = (<><span className="muted">{label}</span><strong className="kpi-value">{value}</strong><span className="muted small">{note}</span></>);
  return to ? <Link to={to} className="kpi">{body}</Link> : <div className="kpi">{body}</div>;
}

/** POC 2 dashboard: purchase orders matched against the sales order CSV. */
export default function Poc2Overview() {
  const { m } = useMetrics2();
  const q = m?.queue;
  const totalQueue = q ? q.pending + q.processing + q.completed + q.failed : 0;
  return (
    <>
      <section>
        <div className="section-head">
          <h2>POC 2 · Purchase-order matching</h2>
          <span className="muted">{m?.last_sync ? `Last sync ${fmtTime(m.last_sync.at)}` : "No folder sync yet"}</span>
          <Link className="wbtn primary" to="/poc2/add">Add POs →</Link>
        </div>
        <p className="muted">
          Handwritten customer purchase orders are read, compared with the sales order CSV, and every difference is decided by a named
          reviewer before an approved, reconciled order is produced. Nothing is written back to the business system.
        </p>
        {m && !m.sales_orders.imported_at && <div className="error">No sales orders imported yet: <Link to="/sales-orders">import the CSV</Link> so POs can be matched.</div>}
        {m && (
          <>
            <div className="kpis">
              <Kpi label="POs today" value={m.purchase_orders.today} note={`${m.purchase_orders.completed} read in total`} to="/poc2/add" />
              <Kpi label="Awaiting review" value={m.awaiting_review.pos} to="/poc2/review" note={`${m.purchase_orders.blocked} blocked (duplicate or no quote)`} />
              <Kpi label="Open differences" value={m.exceptions.open} to="/poc2/review" note={`${m.exceptions.by_severity.ERROR ?? 0} errors among ${m.exceptions.total} found`} />
              <Kpi label="Avg review time" value={minsec(m.review.avg_minutes_per_po)}
                   note={m.review.avg_minutes_per_po == null ? `Shown after ${m.review.min_sample} POs are approved (${m.review.pos_reviewed} so far)` : `Target: under ${m.review.target_minutes}m`} />
            </div>
            <div className="dash">
              <div className="panel">
                <div className="panel-head"><strong>Sales orders in use</strong><Link to="/sales-orders">Open</Link></div>
                <p>{m.sales_orders.imported_at ? `${m.sales_orders.quotes} quotes, imported ${fmtTime(m.sales_orders.imported_at)}` : "None imported yet"}</p>
                <div className="panel-head gap"><strong>Differences by type</strong></div>
                {Object.entries(m.exceptions.by_type).map(([c, n]) => <div key={c} className="qrow"><span>{c.replace(/_/g, " ").toLowerCase()}</span><strong>{n}</strong></div>)}
              </div>
              <div className="panel">
                <div className="panel-head"><strong>Processing queue</strong></div>
                {(["pending", "processing", "completed", "failed"] as const).map((s) => (
                  <div key={s} className="qrow"><span className={`badge ${s}`}>{s}</span><strong>{m.queue[s]}</strong></div>
                ))}
                <Bar label="Read" value={totalQueue ? m.queue.completed / totalQueue : null} />
                <div className="panel-head gap"><strong>Progress</strong></div>
                <Bar label="POs approved" value={m.purchase_orders.completed ? m.purchase_orders.approved / m.purchase_orders.completed : null} note={`${m.purchase_orders.approved} of ${m.purchase_orders.completed}`} />
                <Bar label="Values matched without review" value={m.values.auto_matched_share} note={`${m.values.auto_matched} of ${m.values.checked}`} />
                <Bar label="Hours saved vs manual" value={m.hours_saved.share} note={m.hours_saved.share == null ? `after ${m.review.min_sample} approved POs` : "goal 50%+"} />
                <p className="muted small">Hours saved assumes {m.hours_saved.baseline_minutes_per_po} min of manual work per PO: a placeholder until the measured baseline is agreed.</p>
              </div>
            </div>
          </>
        )}
      </section>
    </>
  );
}
