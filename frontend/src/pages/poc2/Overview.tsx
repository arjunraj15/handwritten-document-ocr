import { useEffect, useState } from "react";
import { Link } from "react-router-dom";
import { api } from "../../api/client";
import { Alert, Count, Empty, Meter, PageHead, Pill } from "../../components/ui";
import { minsec } from "../poc1/Dashboard";
import { fmtTime } from "../poc1/review";
import { CODE_TEXT, QueueRow, useMetrics2 } from "./shared";

const pct = (v: number | null | undefined) => (v == null ? "—" : `${Math.round(v * 100)}%`);
const PILL = { bad: "red", warn: "amber", ok: "green" } as const;

/** What a PO waiting in the queue needs next. */
function nextStep(q: QueueRow): { tone: "ok" | "warn" | "bad"; label: string; to: string; action: string } {
  if (q.held > 0) return { tone: "bad", label: `${q.held} on hold`, to: "/poc2/review", action: "Open" };
  if (q.blocked || !q.quote_id) return { tone: "bad", label: q.quote_id ? "Blocked" : "No quote matched", to: "/poc2/review", action: "Open" };
  if (q.open > 0) return { tone: "warn", label: `${q.open} difference${q.open > 1 ? "s" : ""} to decide`, to: "/poc2/review", action: "Review" };
  return { tone: "ok", label: "Ready to approve", to: "/poc2/approved", action: "Approve" };
}

/** POC 2 dashboard: purchase orders matched against the sales order CSV. */
export default function Poc2Overview() {
  const { m } = useMetrics2();
  const [queue, setQueue] = useState<QueueRow[]>([]);
  useEffect(() => { api.get<QueueRow[]>("/po-review/queue").then((r) => setQueue(r.data)).catch(() => undefined); }, []);

  const waiting = queue.filter((q) => !q.approved_by)
    .map((q) => ({ q, s: nextStep(q) }))
    .sort((a, b) => ["bad", "warn", "ok"].indexOf(a.s.tone) - ["bad", "warn", "ok"].indexOf(b.s.tone));

  const po = m?.purchase_orders;
  const inFlight = m ? m.queue.pending + m.queue.processing : 0;
  const types = m ? Object.entries(m.exceptions.by_type).sort((a, b) => b[1] - a[1]) : [];
  const maxType = Math.max(1, types[0]?.[1] ?? 1);
  const approvedShare = po?.completed ? po.approved / po.completed : 0;
  const typeText = (code: string) => CODE_TEXT[code] ?? code.replace(/_/g, " ").toLowerCase();

  return (
    <section className="p2ov">
      <PageHead
        title="Purchase-order matching"
        sub={<>
          <span className="p2ov-intro">Typed customer POs are read, matched to the sales order CSV, and every difference is decided by a named reviewer. Nothing is written back to the business system.</span>
          <span className="p2ov-meta">
            {m?.sales_orders.imported_at ? <>Sales orders: <b>{m.sales_orders.quotes} quotes</b>, {fmtTime(m.sales_orders.imported_at)}</> : "No sales orders imported"}
            {" · "}
            {m?.last_sync ? <>Last folder sync: <b>{fmtTime(m.last_sync.at)}</b></> : "No folder sync yet"}
          </span>
        </>}
        actions={<Link className="btn primary" to="/poc2/add">Add POs →</Link>}
      />

      {m && !m.sales_orders.imported_at && (
        <Alert tone="bad"><span>No sales orders imported yet. Import the CSV so POs can be matched. <Link to="/sales-orders">Sales orders →</Link></span></Alert>
      )}
      {m && m.queue.failed > 0 && (
        <Alert tone="bad"><span>{m.queue.failed} PO{m.queue.failed > 1 ? "s" : ""} could not be read. <Link to="/poc2/reading">Check reading</Link></span></Alert>
      )}
      {inFlight > 0 && <Alert tone="info"><span role="status">Reading {inFlight} PO{inFlight > 1 ? "s" : ""}…</span></Alert>}

      {m && po && (
        <>
          <nav className="flow" aria-label="PO matching steps">
            <Link to="/poc2/add">
              <span className="cap">Received</span>
              <span className="val">{po.total}</span>
              <span className="kpi-note">{po.today} today</span>
            </Link>
            <Link to="/poc2/reading">
              <span className="cap">Read</span>
              <span className="val">{po.completed}</span>
              <span className="kpi-note">{pct(m.values.auto_matched_share)} of values matched without review</span>
            </Link>
            <Link to="/poc2/review">
              <span className="cap">Differences to decide</span>
              <span className={`val ${m.exceptions.open ? "p2ov-warn" : ""}`}>{m.exceptions.open}</span>
              <span className="kpi-note">{m.exceptions.decided} decided · {po.blocked} PO blocked</span>
            </Link>
            <Link to="/poc2/approved">
              <span className="cap">Approved</span>
              <span className="val">{po.approved} <span className="p2ov-of">of {po.completed}</span></span>
              <Meter value={approvedShare * 100} label="approved" />
            </Link>
          </nav>

          <div className="p2ov-grid">
            <section className="panel flush" aria-labelledby="p2ov-attn">
              <div className="panel-head">
                <h3 id="p2ov-attn">Needs attention <Count n={waiting.length} /></h3>
                <Link className="ulink" to="/poc2/review">Go to review</Link>
              </div>
              {waiting.length ? waiting.map(({ q, s }) => (
                <div className="attn-row" key={q.document_id}>
                  <span className={`dot ${s.tone}`} aria-hidden="true" />
                  <b className="p2ov-po" title={q.po_id ?? q.file}>{q.po_id ?? q.file}</b>
                  <span className="muted">{q.quote_id ? `Quote ${q.quote_id}` : "No quote"}</span>
                  <Pill tone={PILL[s.tone]}>{s.label}</Pill>
                  <Link to={s.to} className="btn sm">{s.action}</Link>
                </div>
              )) : <Empty>All purchase orders are approved.</Empty>}
            </section>

            <div className="stack">
              <section className="panel flush" aria-labelledby="p2ov-quality">
                <div className="panel-head"><h3 id="p2ov-quality">Quality</h3></div>
                <div className="panel-body">
                  <div className="metric-top"><span>Matched without review</span><b className="num">{pct(m.values.auto_matched_share)}</b></div>
                  <p className="p2ov-note">{m.values.auto_matched} of {m.values.checked} values</p>
                  <div className="metric-top p2ov-gap"><span>Avg review per PO</span><b className="num">{minsec(m.review.avg_minutes_per_po)}</b></div>
                  <p className="p2ov-note">{m.review.avg_minutes_per_po == null ? `after ${m.review.min_sample} approvals (${m.review.pos_reviewed} so far)` : `target under ${m.review.target_minutes}m`}</p>
                </div>
              </section>
              <section className="panel flush" aria-labelledby="p2ov-diff">
                <div className="panel-head"><h3 id="p2ov-diff">Differences found <Count n={m.exceptions.total} /></h3></div>
                <div className="panel-body">
                  {types.length ? (
                    <>
                      <div className="hbars">
                        {types.slice(0, 5).map(([code, n]) => (
                          <div className="hb" key={code}>
                            <span className="p2ov-type" title={typeText(code)}>{typeText(code)}</span>
                            <Meter value={(n / maxType) * 100} tone="amber" label={typeText(code)} />
                            <b className="num right">{n}</b>
                          </div>
                        ))}
                      </div>
                      {types.length > 5 && (
                        <p className="p2ov-note p2ov-more">+ {types.length - 5} more types ({types.slice(5).reduce((a, [, n]) => a + n, 0)} differences) · <Link className="ulink" to="/poc2/audit">Audit &amp; metrics</Link></p>
                      )}
                    </>
                  ) : <Empty>No differences found.</Empty>}
                </div>
              </section>
            </div>
          </div>
        </>
      )}
    </section>
  );
}
