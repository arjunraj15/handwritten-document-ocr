import { useCallback, useEffect, useState } from "react";
import { Link } from "react-router-dom";
import { api } from "../../api/client";
import { toast, useToastError } from "../../components/Toast";
import { Count, Empty, ExportLink, Meter, PageHead, Pill, Spinner, StatusTag } from "../../components/ui";
import { errText, fmtTime } from "../poc1/review";
import { PoState, QueueRow, ReviewerPicker2, announce2, money2, useReviewer2 } from "./shared";

interface Line { quote_id: string; line_no: number; part_no: string; qty: number; unit_price: string; requested_date: string; terms: string;
  po_id: string; source_po_lines: string; line_total: string; approved_by: string; approved_at: string }

const STATUS_TEXT: Record<string, string> = { READY: "Ready", REVIEW: "Review", HOLD: "On hold" };

/** Why a PO can't be approved yet, or null when it can. */
function blocker(q: QueueRow): { tone: "warn" | "bad"; text: string } | null {
  if (q.held > 0) return { tone: "bad", text: `${q.held} on hold` };
  if (q.open > 0) return { tone: "warn", text: `${q.open} to review` };
  if (q.blocked) return { tone: "bad", text: "Blocked" };
  if (!q.quote_id) return { tone: "warn", text: "No quote matched" };
  return null;
}

const plural = (n: number, word: string) => `${n} ${word}${n === 1 ? "" : "s"}`;

/** Step 4: approve each PO and export the reconciled orders (the sales order columns, ready to be keyed in by a person). */
export default function ApprovedOrders() {
  const reviewer = useReviewer2();
  const [queue, setQueue] = useState<QueueRow[] | null>(null);
  const [lines, setLines] = useState<Line[]>([]);
  const [open, setOpen] = useState<Record<string, PoState | null>>({});
  const [notes, setNotes] = useState<Record<string, string>>({});
  const [busy, setBusy] = useState<string | null>(null);
  const [, setError] = useToastError();

  const load = useCallback(() => {
    api.get<QueueRow[]>("/po-review/queue").then((r) => setQueue(r.data)).catch((e) => setError(errText(e, "Failed to load")));
    api.get<Line[]>("/approved-orders").then((r) => setLines(r.data)).catch(() => undefined);
  }, []);
  useEffect(load, [load]);

  const approve = async (q: QueueRow) => {
    if (!reviewer.name) return setError("Choose your name first (Reviewer).");
    setBusy(q.document_id);
    try {
      await api.post(`/purchase-orders/${q.document_id}/approve`, { reviewer: reviewer.name, comment: notes[q.document_id] ?? "" });
      toast.success(`${q.po_id ?? q.file} approved`); load(); announce2();
    } catch (e) { setError(errText(e, "Could not approve")); } finally { setBusy(null); }
  };
  const toggle = (q: QueueRow) => {
    if (open[q.document_id]) return setOpen((o) => ({ ...o, [q.document_id]: null }));
    api.get<PoState>(`/purchase-orders/${q.document_id}/review`).then((r) => setOpen((o) => ({ ...o, [q.document_id]: r.data })))
      .catch((e) => setError(errText(e, "Could not load the order lines")));
  };

  const total = lines.reduce((a, l) => a + Number(l.line_total), 0);
  const all = queue?.length ?? 0;
  const waiting = queue?.filter((q) => !q.approved_by) ?? [];
  const approvedCount = all - waiting.length;
  const readyCount = waiting.filter((q) => !blocker(q)).length;
  const inReview = waiting.length - readyCount;

  return (
    <section className="appr">
      <PageHead title="Approved orders" actions={<>
        <ExportLink href="/api/v1/approved-orders.csv">Approved orders (CSV)</ExportLink>
        <ExportLink href="/api/v1/po-review/report.xlsx">Excel report</ExportLink>
      </>} />
      <p className="intro">
        The sales order as it should read after the customer's purchase order and every decision. Nothing is written back to the
        business system: the CSV is for a person to key in.
      </p>

      <div className="kpis">
        <div className="kpi">
          <span className="cap">Purchase orders approved</span>
          <span className="kpi-value">{approvedCount} <span className="appr-of">of {all}</span></span>
          <Meter value={all ? (approvedCount / all) * 100 : 0} label="approved" />
        </div>
        <div className="kpi ok">
          <span className="cap">Ready to approve</span>
          <span className="kpi-value">{readyCount}</span>
          <span className="kpi-note">Every difference decided</span>
        </div>
        <div className={`kpi ${inReview ? "warn" : ""}`}>
          <span className="cap">Still in review</span>
          <span className="kpi-value">{inReview}</span>
          <span className="kpi-note"><Link to="/poc2/review">Go to review →</Link></span>
        </div>
        <div className="kpi">
          <span className="cap">Approved value</span>
          <span className="kpi-value">{money2(total)}</span>
          <span className="kpi-note">{plural(lines.length, "order line")}</span>
        </div>
      </div>

      <div className="row appr-head">
        <h3>Awaiting approval <Count n={waiting.length} /></h3>
        <span className="spacer" />
        <ReviewerPicker2 {...reviewer} />
      </div>

      {queue && !waiting.length && <div className="panel flush"><Empty>Every purchase order is approved.</Empty></div>}

      {waiting.map((q) => {
        const why = blocker(q);
        const state = open[q.document_id];
        const isBusy = busy === q.document_id;
        const linesId = `appr-lines-${q.document_id}`;
        return (
          <article key={q.document_id} className={`po-card${why ? "" : " ready"}`}>
            <div className="po-card-head">
              <b className="po-card-id">{q.po_id ?? q.file}</b>
              <span className="muted small">{q.quote_id ? `Quote ${q.quote_id}` : "No quote"}</span>
              {why
                ? (q.open > 0 && !q.held
                  ? <Link to="/poc2/review" className={`pill ${why.tone === "bad" ? "red" : "amber"}`}>{why.text} →</Link>
                  : <Pill tone={why.tone === "bad" ? "red" : "amber"}>{why.text}</Pill>)
                : <Pill tone="green">Ready to approve</Pill>}
              <button type="button" className="ulink small" onClick={() => toggle(q)} aria-expanded={!!state} aria-controls={linesId}>
                {state ? "▾ Hide order lines" : "▸ Show order lines"}
              </button>
              <span className="spacer" />
              <div className="po-card-actions">
                <input className="appr-note" placeholder="Approval note (optional)" aria-label={`Approval note for ${q.po_id ?? q.file}`}
                       value={notes[q.document_id] ?? ""} maxLength={1000}
                       onChange={(e) => setNotes({ ...notes, [q.document_id]: e.target.value })} />
                <button type="button" className="btn primary" disabled={!!why || isBusy} onClick={() => approve(q)}
                        title={why ? "Decide every difference first" : "Release this PO"}>
                  {isBusy ? <><Spinner /> Approving…</> : "Approve purchase order"}
                </button>
              </div>
            </div>

            {state && (
              <div className="tbl-wrap po-card-lines" id={linesId}>
                <table className="tbl">
                  <thead><tr><th className="right">Line</th><th>Part</th><th className="right">Qty</th><th className="right">Unit price</th><th>Date</th>
                    <th className="right">Total</th><th>Status</th></tr></thead>
                  <tbody>
                    {state.order.map((r) => (
                      <tr key={r.so_line}><td className="num">{r.so_line}</td><td className="mono">{r.part_no}</td><td className="right num">{r.qty}</td>
                        <td className="right num">{money2(r.price)}</td><td>{r.date}</td><td className="right num">{money2(r.line_total)}</td>
                        <td><StatusTag status={r.status} label={STATUS_TEXT[r.status] ?? r.status} /></td></tr>))}
                    {!state.order.length && <tr><td colSpan={7} className="empty">No quote matched yet.</td></tr>}
                  </tbody>
                  {state.order.length > 0 && (
                    <tfoot><tr><td colSpan={5}>Order total</td>
                      <td className="right num">{money2(state.order.reduce((a, r) => a + r.line_total, 0))}</td><td /></tr></tfoot>
                  )}
                </table>
              </div>
            )}
          </article>
        );
      })}

      <div className="row appr-head appr-head-gap">
        <h3>Approved order lines <Count n={lines.length} /></h3>
        <span className="spacer" />
        <b className="num">Total {money2(total)}</b>
      </div>
      <section className="panel flush">
        <div className="tbl-wrap">
          <table className="tbl">
            <thead><tr><th>Quote</th><th className="right">Line</th><th>Part no.</th><th className="right">Qty</th><th className="right">Unit price</th><th>Requested</th>
              <th>Terms</th><th>From PO</th><th className="right">Total</th><th>Approved by</th></tr></thead>
            <tbody>
              {lines.map((l) => (
                <tr key={`${l.po_id}-${l.line_no}`}>
                  <td className="mono">{l.quote_id}</td><td className="num">{l.line_no}</td><td className="mono">{l.part_no}</td>
                  <td className="right num">{l.qty}</td><td className="right num">{money2(Number(l.unit_price))}</td><td>{l.requested_date}</td><td>{l.terms}</td>
                  <td>{l.source_po_lines
                    ? l.source_po_lines.split("+").map((s) => <span key={s} className="scanchip">{s}</span>)
                    : <span className="small muted">not on PO</span>}</td>
                  <td className="right num">{money2(Number(l.line_total))}</td>
                  <td className="small">{l.approved_by}<div className="muted">{fmtTime(l.approved_at)}</div></td>
                </tr>
              ))}
              {!lines.length && <tr><td colSpan={10} className="empty">No purchase order approved yet.</td></tr>}
            </tbody>
          </table>
        </div>
      </section>
    </section>
  );
}
