import { useCallback, useEffect, useMemo, useState } from "react";
import { api } from "../../api/client";
import type { SheetCell, SheetCells } from "../../api/types";
import { toast, useToastError } from "../../components/Toast";
import { errText } from "../poc1/review";
import {
  ACTION_TEXT, CODE_TEXT, FIELD_TEXT, OrderRow, PoFinding, PoState, QueueRow, ReviewerPicker2, announce2, money2, num, useReviewer2,
} from "./shared";

const HELP: Record<string, string> = {
  use_po: "The customer's value goes on the order", keep_order: "The order stays as it is", enter: "Type the value that is correct",
  reject_line: "Leave this PO line out; the order stays as it is", hold: "Not decided: this PO cannot be approved until reopened",
  accept_sheet: "The reading is right as it is",
};
const label = (f: PoFinding, a: string): string => {
  switch (a) {
    case "use_po": return `Use the PO's ${f.po_value}`;
    case "keep_order": return `Keep the order's ${f.so_value || "value"}`;
    case "enter": return f.code.startsWith("QUOTE") ? `Choose the quote${f.suggested_value ? ` (suggested ${f.suggested_value})` : ""}`
      : f.code === "PART_NO_NEAR_MATCH" ? `It means ${f.so_value}` : "Enter a different value";
    case "reject_line": return "Reject this PO line";
    case "hold": return "Put on hold";
    case "accept_sheet": return "Accept the reading";
    default: return a;
  }
};
const where = (f: PoFinding) => (f.row ? `line ${f.row}` : f.so_line ? `order line ${f.so_line}` : "the PO");

function Scan({ docId, cells, field, row, w, h }: { docId: string; cells: SheetCell[]; field: string; row: number | null; w: number; h: number }) {
  const target = cells.find((c) => c.field === field && (c.row ?? null) === row) ?? cells.find((c) => c.field === "quote_no");
  if (!target) return null;
  const xs = target.polygon.map((p) => p[0]), ys = target.polygon.map((p) => p[1]);
  const x0 = Math.max(0, Math.min(...xs) - 500), x1 = Math.min(w, Math.max(...xs) + 500);
  const y0 = Math.max(0, Math.min(...ys) - 120), y1 = Math.min(h, Math.max(...ys) + 120);
  return (
    <svg className="rv-crop" viewBox={`${x0} ${y0} ${x1 - x0} ${y1 - y0}`} preserveAspectRatio="xMidYMid meet" role="img" aria-label="The scan around this value">
      <image href={`/api/v1/documents/${docId}/image`} x={0} y={0} width={w} height={h} />
      <polygon points={target.polygon.map((p) => p.join(",")).join(" ")} className="rq-cell" strokeWidth={5} />
    </svg>
  );
}

function OrderTable({ order, terms }: { order: OrderRow[]; terms: string | null }) {
  const diff = (a: unknown, b: unknown) => (a != null && b != null && a !== b ? "diff" : "");
  return (
    <div className="table-scroll">
      <table className="ops">
        <thead><tr><th>Order line</th><th>Part</th><th>Qty (order → PO)</th><th>Price (order → PO)</th><th>Date (order → PO)</th><th>Approved qty / price / date</th><th>Status</th></tr></thead>
        <tbody>
          {order.map((r) => (
            <tr key={r.so_line}>
              <td>{r.so_line}{r.source_po_lines.length ? <span className="muted small"> ← PO line {r.source_po_lines.join(" + ")}</span> : <span className="muted small"> not on PO</span>}</td>
              <td>{r.part_no}</td>
              <td className={diff(r.so_qty, r.po_qty)}>{r.so_qty} → {num(r.po_qty) || "–"}</td>
              <td className={diff(r.so_price, r.po_price)}>{r.so_price} → {num(r.po_price) || "–"}</td>
              <td className={diff(r.so_date, r.po_date)}>{r.so_date} → {r.po_date ?? "–"}</td>
              <td><strong>{r.qty} · {r.price} · {r.date}</strong> <span className="muted small">{money2(r.line_total)}</span></td>
              <td><span className={`st ${r.status}`}>{r.status}</span></td>
            </tr>
          ))}
          {!order.length && <tr><td colSpan={7} className="muted">Nothing to compare yet: the quote is not resolved.</td></tr>}
        </tbody>
      </table>
      {terms && <p className="muted small">Payment terms on the PO: {terms}</p>}
    </div>
  );
}

/** Step 3: decide every difference between the PO and the sales order, one PO at a time. */
export default function Review() {
  const reviewer = useReviewer2();
  const [queue, setQueue] = useState<QueueRow[] | null>(null);
  const [sel, setSel] = useState<string | null>(null);
  const [po, setPo] = useState<PoState | null>(null);
  const [cells, setCells] = useState<SheetCell[]>([]);
  const [dim, setDim] = useState<{ w: number; h: number }>({ w: 1700, h: 2200 });
  const [item, setItem] = useState<string | null>(null);
  const [choice, setChoice] = useState<string>("");
  const [value, setValue] = useState("");
  const [comment, setComment] = useState("");
  const [busy, setBusy] = useState(false);
  const [view, setView] = useState<"todo" | "done" | "all">("todo");
  const [, setError] = useToastError();

  const loadQueue = useCallback(() => {
    api.get<QueueRow[]>("/po-review/queue").then((r) => setQueue(r.data)).catch((e) => setError(errText(e, "Failed to load the queue")));
  }, []);
  useEffect(loadQueue, [loadQueue]);
  const loadPo = useCallback((id: string) => {
    api.get<PoState>(`/purchase-orders/${id}/review`).then((r) => setPo(r.data)).catch((e) => setError(errText(e, "Failed to load the PO")));
  }, []);
  useEffect(() => { if (!sel && queue?.length) setSel((queue.find((q) => !q.approved_by) ?? queue[0]).document_id); }, [queue, sel]);
  useEffect(() => {
    if (!sel) return;
    setPo(null); setItem(null);
    loadPo(sel);
    api.get<SheetCells>(`/documents/${sel}/cells`).then((r) => setCells(r.data.cells)).catch(() => setCells([]));
    api.get<{ width: number; height: number }>(`/purchase-orders/${sel}`).then((r) => setDim({ w: r.data.width || 1700, h: r.data.height || 2200 })).catch(() => undefined);
  }, [sel, loadPo]);

  const current = po?.exceptions.find((e) => e.id === item) ?? null;
  useEffect(() => {  // select the first undecided finding of a PO
    if (po && (!item || !po.exceptions.some((e) => e.id === item))) {
      setItem((po.exceptions.find((e) => !e.decision && e.severity !== "INFO") ?? po.exceptions[0])?.id ?? null);
    }
  }, [po, item]);
  useEffect(() => {
    if (!current) return;
    setChoice(current.decision?.action ?? ""); setValue(current.decision?.new_value ?? current.suggested_value ?? ""); setComment("");
  }, [current?.id]);

  const refresh = () => { if (sel) loadPo(sel); loadQueue(); announce2(); };
  const confirm = async () => {
    if (!current || !choice) return;
    if (!reviewer.name) return setError("Choose your name first (Reviewer).");
    if (!comment.trim()) return setError("Write the reason for this decision.");
    setBusy(true);
    try {
      await api.post(`/po-exceptions/${current.id}/decision`, { reviewer: reviewer.name, action: choice, value: choice === "enter" ? value : null, comment });
      toast.success(`${CODE_TEXT[current.code] ?? current.code}: ${ACTION_TEXT[choice]}`);
      const nextOpen = po?.exceptions.find((e) => e.id !== current.id && !e.decision && e.severity !== "INFO");
      if (nextOpen) setItem(nextOpen.id);
      refresh();
    } catch (e) {
      setError(errText(e, "Could not save the decision"));
    } finally { setBusy(false); }
  };
  const reopen = async () => {
    if (!current || !reviewer.name) return setError("Choose your name first (Reviewer).");
    setBusy(true);
    try {
      await api.post(`/po-exceptions/${current.id}/decision`, { reviewer: reviewer.name, action: "reopen", comment: comment.trim() || "Reopened" });
      refresh();
    } catch (e) { setError(errText(e, "Could not reopen")); } finally { setBusy(false); }
  };
  const approve = async () => {
    if (!po) return;
    if (!reviewer.name) return setError("Choose your name first (Reviewer).");
    setBusy(true);
    try {
      await api.post(`/purchase-orders/${po.document_id}/approve`, { reviewer: reviewer.name, comment: comment.trim() });
      toast.success(`${po.po_id ?? po.file} approved`);
      refresh();
    } catch (e) { setError(errText(e, "Could not approve")); } finally { setBusy(false); }
  };

  const shown = useMemo(() => (queue ?? []).filter((q) => view === "all" || (view === "done") === !!q.approved_by), [queue, view]);
  const counts = useMemo(() => ({ done: queue?.filter((q) => q.approved_by).length ?? 0, todo: queue?.filter((q) => !q.approved_by).length ?? 0, all: queue?.length ?? 0 }), [queue]);
  const info = po?.exceptions.filter((e) => e.severity === "INFO") ?? [];

  return (
    <section>
      <div className="section-head"><h2>Review</h2><ReviewerPicker2 {...reviewer} /></div>
      {queue && !queue.length && <p className="muted">Nothing to review yet: import the sales orders (top bar) and add purchase orders.</p>}
      <div style={{ display: "grid", gridTemplateColumns: "minmax(190px, 240px) 1fr", gap: "1rem", alignItems: "start" }}>
        <div className="panel">
          <div className="seg" role="tablist" aria-label="Show">
            {([["todo", `To do (${counts.todo})`], ["done", `Approved (${counts.done})`], ["all", `All (${counts.all})`]] as const).map(([v, t]) => (
              <button key={v} role="tab" aria-selected={view === v} className={view === v ? "on" : ""} onClick={() => setView(v)}>{t}</button>
            ))}
          </div>
          <ul className="rv-sheets" aria-label="Purchase orders" style={{ listStyle: "none", padding: 0, margin: ".5rem 0 0" }}>
            {shown.map((q) => (
              <li key={q.document_id}>
                <button className={q.document_id === sel ? "on" : ""} onClick={() => setSel(q.document_id)} style={{ width: "100%", textAlign: "left" }}>
                  <strong>{q.po_id ?? q.file}</strong> <span className="muted small">{q.quote_id ?? "no quote"}</span><br />
                  {q.approved_by ? <span className="badge completed">approved</span>
                    : <span className={`rv-count ${q.errors ? "err" : ""}`}>{q.open} open{q.held ? ` · ${q.held} held` : ""}</span>}
                </button>
              </li>
            ))}
          </ul>
        </div>

        {po && (
          <div>
            <div className="panel">
              <div className="panel-head">
                <strong>{po.po_id ?? po.file}</strong>
                <span className="muted">{po.file} · compared with {po.quote_id ?? "no quote yet"}</span>
                <span className={`st ${po.status}`}>{po.status}</span>
                {po.approved_by && <span className="badge completed">Approved by {po.approved_by}</span>}
              </div>
              <OrderTable order={po.order} terms={po.terms} />
            </div>

            <div className="panel rv-panel">
              <div className="rv-grid" style={{ display: "grid", gridTemplateColumns: "minmax(220px, 300px) 1fr", gap: "1rem" }}>
                <ul className="rv-items" aria-label="Findings" style={{ listStyle: "none", padding: 0, margin: 0 }}>
                  {po.exceptions.filter((e) => e.severity !== "INFO").map((e) => (
                    <li key={e.id} className={`${e.id === item ? "on" : ""} sev-${e.severity}`} onClick={() => setItem(e.id)} style={{ cursor: "pointer", padding: ".3rem .4rem" }}>
                      <span className={`sev ${e.severity}`}>{e.severity}</span> {CODE_TEXT[e.code] ?? e.code}
                      <div className="muted small">{where(e)} · {FIELD_TEXT[e.field] ?? e.field}{e.decision ? ` · ${ACTION_TEXT[e.decision.action]}` : " · open"}</div>
                    </li>
                  ))}
                  {!po.exceptions.some((e) => e.severity !== "INFO") && <li className="muted">No differences to decide.</li>}
                </ul>
                {current ? (
                  <div className="rv-decide">
                    <h3>{CODE_TEXT[current.code] ?? current.code} <span className={`sev ${current.severity}`}>{current.severity}</span></h3>
                    <p className="rv-compare">
                      {where(current)} · {FIELD_TEXT[current.field] ?? current.field}: PO <strong>{current.po_value || "–"}</strong> · order <strong>{current.so_value || "–"}</strong>
                    </p>
                    <Scan docId={po.document_id} cells={cells} field={current.field === "quote_no" || current.row == null ? (current.field === "terms" ? "terms" : current.field === "po_no" ? "po_no" : "quote_no") : current.field} row={current.row} w={dim.w} h={dim.h} />
                    {current.decision && (
                      <div className="rv-decided">
                        Decided by {current.decision.reviewer}: {ACTION_TEXT[current.decision.action]}{current.decision.new_value ? ` (${current.decision.new_value})` : ""} — “{current.decision.comment}”
                        {!po.approved_by && <button onClick={reopen} disabled={busy}>Reopen</button>}
                      </div>
                    )}
                    {!current.decision && (
                      <>
                        <div className="rv-options" role="radiogroup" aria-label="Decision">
                          {current.allowed.map((a) => (
                            <label key={a} className={`rv-option ${choice === a ? "on" : ""} ${a === "hold" ? "hold" : ""}`}>
                              <input type="radio" className="sr-only" name="choice" checked={choice === a} onChange={() => setChoice(a)} />
                              <span className="rv-radio" aria-hidden />
                              <span className="rv-opt-body">
                                <span className="rv-opt-title">{label(current, a)}</span>
                                <span className="rv-opt-help">{HELP[a]}</span>
                                {a === "enter" && choice === "enter" && (
                                  <input className="rv-opt-input" value={value} maxLength={80} onChange={(e) => setValue(e.target.value)}
                                         placeholder={current.code === "QTY_CHANGED" ? "e.g. 10" : current.code === "DATE_CHANGED" ? "YYYY-MM-DD" : current.code === "TERMS_CHANGED" ? "Net 30" : "value"} />
                                )}
                              </span>
                            </label>
                          ))}
                        </div>
                        <label className="rv-reason">Reason (required)
                          <textarea value={comment} maxLength={1000} onChange={(e) => setComment(e.target.value)} rows={2}
                                    onKeyDown={(e) => { if (e.key === "Enter" && e.ctrlKey) confirm(); }} placeholder="Why this is right, e.g. customer confirmed by phone" />
                        </label>
                        <button className={`rv-confirm-btn ${choice === "hold" ? "hold" : ""}`} disabled={busy || !choice || !comment.trim() || !reviewer.name} onClick={confirm}>
                          {choice ? `Confirm: ${ACTION_TEXT[choice].toLowerCase()}` : "Choose an option"}
                        </button>
                      </>
                    )}
                  </div>
                ) : <p className="muted">Nothing selected.</p>}
              </div>
              {!!info.length && (
                <p className="muted small">
                  {info.length} information item{info.length === 1 ? "" : "s"} (never block approval): {info.map((e) => `${CODE_TEXT[e.code] ?? e.code} ${where(e)}`).join("; ")}
                </p>
              )}
            </div>

            {!po.approved_by && (
              <div className="panel rv-approve">
                <strong>Approve this PO</strong>{" "}
                <span className="muted">{po.can_approve ? "Everything is decided." : po.blocked ? "Resolve the quote first." : `${po.open} open${po.held ? `, ${po.held} on hold` : ""}.`}</span>{" "}
                <button className="primary" disabled={busy || !po.can_approve || !reviewer.name} onClick={approve}>Approve purchase order</button>
              </div>
            )}
          </div>
        )}
      </div>
    </section>
  );
}
