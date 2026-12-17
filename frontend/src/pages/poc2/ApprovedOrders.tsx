import { useCallback, useEffect, useState } from "react";
import { Link } from "react-router-dom";
import { api } from "../../api/client";
import { toast, useToastError } from "../../components/Toast";
import { errText, fmtTime } from "../poc1/review";
import { PoState, QueueRow, ReviewerPicker2, announce2, money2, useReviewer2 } from "./shared";

interface Line { quote_id: string; line_no: number; part_no: string; qty: number; unit_price: string; requested_date: string; terms: string;
  po_id: string; source_po_lines: string; line_total: string; approved_by: string; approved_at: string }

/** Step 4: approve each PO and export the reconciled orders (the sales order columns, ready to be keyed in by a person). */
export default function ApprovedOrders() {
  const reviewer = useReviewer2();
  const [queue, setQueue] = useState<QueueRow[] | null>(null);
  const [lines, setLines] = useState<Line[]>([]);
  const [open, setOpen] = useState<Record<string, PoState>>({});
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
  const peek = (q: QueueRow) => api.get<PoState>(`/purchase-orders/${q.document_id}/review`).then((r) => setOpen({ ...open, [q.document_id]: r.data }));
  const total = lines.reduce((a, l) => a + Number(l.line_total), 0);
  const waiting = queue?.filter((q) => !q.approved_by) ?? [];

  return (
    <section>
      <div className="section-head">
        <h2>Approved orders</h2>
        <a className="export" href="/api/v1/approved-orders.csv" download>Approved orders (CSV)</a>
        <a className="export" href="/api/v1/po-review/report.xlsx" download>Excel report</a>
      </div>
      <p className="muted">
        The sales order as it should read after the customer's purchase order and every decision. Nothing is written back to the business
        system: the CSV is for a person to key in.
      </p>
      <div className="rq-bar"><ReviewerPicker2 {...reviewer} /><span className="muted">{lines.length} approved order lines · {money2(total)}</span></div>

      {waiting.map((q) => (
        <div key={q.document_id} className="bill-sheet">
          <div className="bill-head">
            <strong>{q.po_id ?? q.file}</strong><span className="muted">{q.quote_id ?? "no quote"}</span>
            {q.open > 0 && <Link to="/poc2/review" className="badge processing">{q.open} to review</Link>}
            {q.held > 0 && <span className="badge failed">{q.held} on hold</span>}
            <button className="link-btn" onClick={() => peek(q)}>Show reconciled lines</button>
            <span className="bill-approve">
              <input placeholder="Approval note (optional)" value={notes[q.document_id] ?? ""} maxLength={1000} onChange={(e) => setNotes({ ...notes, [q.document_id]: e.target.value })} />
              <button disabled={q.open > 0 || q.held > 0 || q.blocked || !q.quote_id || busy === q.document_id} onClick={() => approve(q)}
                      title={q.open || q.held ? "Decide every difference first" : "Release this PO"}>Approve purchase order</button>
            </span>
          </div>
          {open[q.document_id] && (
            <table className="ops bill"><thead><tr><th>Line</th><th>Part</th><th>Qty</th><th>Price</th><th>Date</th><th>Total</th><th>Status</th></tr></thead>
              <tbody>{open[q.document_id].order.map((r) => (
                <tr key={r.so_line}><td>{r.so_line}</td><td>{r.part_no}</td><td>{r.qty}</td><td>{r.price}</td><td>{r.date}</td><td>{money2(r.line_total)}</td><td><span className={`st ${r.status}`}>{r.status}</span></td></tr>))}</tbody></table>
          )}
        </div>
      ))}

      <div className="panel">
        <div className="panel-head"><h3>Approved</h3></div>
        <div className="table-scroll">
          <table className="ops">
            <thead><tr><th>Quote</th><th>Line</th><th>Part no.</th><th>Qty</th><th>Unit price</th><th>Requested date</th><th>Terms</th><th>From PO</th><th>Total</th><th>Approved</th></tr></thead>
            <tbody>
              {lines.map((l) => (
                <tr key={`${l.po_id}-${l.line_no}`}><td>{l.quote_id}</td><td>{l.line_no}</td><td>{l.part_no}</td><td>{l.qty}</td><td>{l.unit_price}</td>
                  <td>{l.requested_date}</td><td>{l.terms}</td><td>{l.source_po_lines || <span className="muted">not on PO</span>}</td><td>{money2(Number(l.line_total))}</td>
                  <td className="muted small">{l.approved_by}, {fmtTime(l.approved_at)}</td></tr>
              ))}
              {!lines.length && <tr><td colSpan={10} className="muted">No purchase order approved yet.</td></tr>}
            </tbody>
          </table>
        </div>
      </div>
    </section>
  );
}
