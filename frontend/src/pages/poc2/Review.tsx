import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { Link } from "react-router-dom";
import { api } from "../../api/client";
import type { SheetCell, SheetCells } from "../../api/types";
import { toast, useToastError } from "../../components/Toast";
import { Alert, Count, Empty, Icon, PageHead, Pill, SearchBox, Seg, Sev, Spinner, StatusTag, Tabs, Tag } from "../../components/ui";
import { errText, fmtTime } from "../poc1/review";
import {
  ACTION_TEXT, CODE_TEXT, Decision, FIELD_TEXT, OrderRow, PoFinding, PoState, QueueRow, ReviewerPicker2, announce2, money2, num, useReviewer2,
} from "./shared";

const HELP: Record<string, string> = {
  use_po: "The customer's value goes on the order", keep_order: "The order stays as it is", enter: "Type the value that is correct",
  reject_line: "Leave this PO line out; the order stays as it is", hold: "Not decided: this PO cannot be approved until reopened",
  accept_sheet: "The reading is right as it is",
};
const SEV_ORDER = { ERROR: 0, WARN: 1, INFO: 2 } as const;
const GENERIC_REASONS = ["Checked against the scan", "Customer confirmed by phone", "Needs a supervisor to confirm"];
const REASONS: Record<string, string[]> = {
  use_po: ["Checked against the scan: the customer changed this", "Customer confirmed the new value"],
  keep_order: ["Checked against the scan: the PO was misread", "The order is right; the PO value is a typo"],
  enter: ["Checked against the scan: the customer typed this value", "Read from the scan; OCR misread the text"],
  reject_line: ["This line is not part of the order", "Customer confirmed the line was sent by mistake"],
  hold: ["Needs a supervisor to confirm", "Scan is unreadable; asked for a rescan", "Waiting for the customer"],
  accept_sheet: ["Checked against the scan: the reading is correct"],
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
/** "line 2 · Quantity", "order line 3 · Quantity", "the PO · Payment terms" or "the PO". */
const where = (f: PoFinding) => {
  const field = FIELD_TEXT[f.field] ?? f.field;
  if (f.row) return `line ${f.row} · ${field}`;
  if (f.so_line) return `order line ${f.so_line} · ${field}`;
  return f.field === "terms" ? `the PO · ${field}` : "the PO";
};
/** "Enter a different value" types a value (the part-number match and its fixed value do not). */
const typesValue = (f: PoFinding) => f.code !== "PART_NO_NEAR_MATCH";
const PLACEHOLDER: Record<string, string> = {
  QTY_CHANGED: "e.g. 10", PRICE_CHANGED: "e.g. 1250", DATE_CHANGED: "YYYY-MM-DD", TERMS_CHANGED: "Net 30",
  QUOTE_NOT_FOUND: "Quote number", QUOTE_NOT_REFERENCED: "Quote number",
};
/**
 * Live check of a typed value: null = nothing to say, "" = looks right, text = the problem.
 * `block` is true only where the server rejects the value for certain (dates in other formats are still read by the server).
 */
function checkValue(f: PoFinding, raw: string): { msg: string | null; block: boolean } {
  const v = raw.trim();
  if (!v) return { msg: null, block: false };
  switch (f.code) {
    case "QTY_CHANGED": return /^\d+$/.test(v) && Number(v) > 0 ? { msg: "", block: false } : { msg: "Enter a whole number, e.g. 10", block: true };
    case "PRICE_CHANGED": return /^\d+(\.\d{1,2})?$/.test(v) ? { msg: "", block: false } : { msg: "Enter a price, e.g. 1250 or 1250.00", block: true };
    case "DATE_CHANGED": return /^\d{4}-\d{2}-\d{2}$/.test(v) ? { msg: "", block: false } : { msg: "Use the format YYYY-MM-DD", block: false };
    case "TERMS_CHANGED": return /^net\s*\d{1,3}$/i.test(v) ? { msg: "", block: false } : { msg: "Write the terms like Net 30", block: true };
    default: return { msg: null, block: false };
  }
}
const LINE_STATUS: Record<string, [string, "green" | "amber" | "red"]> = { READY: ["Ready", "green"], REVIEW: ["To review", "amber"], HOLD: ["On hold", "red"] };

function Scan({ docId, cells, field, row, w, h, wide }: { docId: string; cells: SheetCell[]; field: string; row: number | null; w: number; h: number; wide: boolean }) {
  const target = cells.find((c) => c.field === field && (c.row ?? null) === row) ?? cells.find((c) => c.field === "quote_no");
  if (!target) return null;
  const xs = target.polygon.map((p) => p[0]), ys = target.polygon.map((p) => p[1]);
  const x0 = Math.max(0, Math.min(...xs) - (wide ? 900 : 380)), x1 = Math.min(w, Math.max(...xs) + (wide ? 900 : 380));
  const y0 = Math.max(0, Math.min(...ys) - (wide ? 420 : 70)), y1 = Math.min(h, Math.max(...ys) + (wide ? 420 : 70));
  return (
    <div className={`scan ${wide ? "wide" : ""}`}>
      <svg viewBox={`${x0} ${y0} ${x1 - x0} ${y1 - y0}`} preserveAspectRatio="xMidYMid meet" role="img" aria-label="The scan around this value">
        <image href={`/api/v1/documents/${docId}/image`} x={0} y={0} width={w} height={h} />
        <polygon points={target.polygon.map((p) => p.join(",")).join(" ")} className="rq-cell" strokeWidth={5} />
      </svg>
    </div>
  );
}

function SalesOrder({ po }: { po: PoState }) {
  const order: OrderRow[] = po.order;
  const chg = (a: unknown, b: unknown) => (a != null && b != null && a !== b ? "chg" : undefined);
  return (
    <>
      <div className="row">
        <h3>{po.po_id ?? po.file}</h3>
        <span className="muted small">{po.quote_id ? `compared with ${po.quote_id}` : "no quote yet"}</span>
        <span className="spacer" />
        <StatusTag status={po.status} />
      </div>
      {order.length ? (
        <div className="so-table">
          <div className="tbl-wrap">
            <table className="tbl">
              <thead><tr><th>Order line</th><th>Part</th><th>Qty</th><th>Price</th><th>Date</th><th>Approved</th><th>Status</th></tr></thead>
              <tbody>
                {order.map((r) => {
                  const [txt, tone] = LINE_STATUS[r.status] ?? [r.status, "amber"];
                  return (
                    <tr key={r.so_line}>
                      <td className="nowrap">{r.so_line}{" "}
                        {r.source_po_lines.length ? <span className="small muted">← PO line {r.source_po_lines.join(" + ")}</span> : <span className="small red">not on PO</span>}
                      </td>
                      <td className="mono nowrap">{r.part_no}</td>
                      <td className="num nowrap"><span className={chg(r.so_qty, r.po_qty)}>{r.so_qty} → {num(r.po_qty) || "—"}</span></td>
                      <td className="num nowrap"><span className={chg(r.so_price, r.po_price)}>{money2(r.so_price)} → {r.po_price != null ? money2(r.po_price) : "—"}</span></td>
                      <td className="nowrap"><span className={chg(r.so_date, r.po_date)}>{r.so_date ?? "—"} → {r.po_date ?? "—"}</span></td>
                      <td className="nowrap"><b>{r.qty} × {money2(r.price)} · {r.date ?? "—"}</b><div className="small muted">{money2(r.line_total)}</div></td>
                      <td><Tag tone={tone}>{txt}</Tag></td>
                    </tr>
                  );
                })}
              </tbody>
            </table>
          </div>
        </div>
      ) : <Empty>Nothing to compare yet: the quote is not resolved.</Empty>}
      {po.terms && <p className="small muted so-terms">Payment terms on the PO: {po.terms}</p>}
    </>
  );
}

type Saving = "one" | "bulk" | "reopen" | "approve" | null;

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
  const [reopenText, setReopenText] = useState("");
  const [approveNote, setApproveNote] = useState("");
  const [tried, setTried] = useState(false);
  const [saving, setSaving] = useState<Saving>(null);
  const [view, setView] = useState<"todo" | "done" | "all">("todo");
  const [search, setSearch] = useState("");
  const [tab, setTab] = useState<"decide" | "order">("decide");
  const [wide, setWide] = useState(false);
  const [menu, setMenu] = useState(false);
  const [history, setHistory] = useState<Decision[]>([]);
  const [, setError] = useToastError();
  const busy = saving !== null;
  const rootRef = useRef<HTMLElement>(null);
  const valueRef = useRef<HTMLInputElement>(null);
  const reasonRef = useRef<HTMLTextAreaElement>(null);
  const reopenRef = useRef<HTMLTextAreaElement>(null);
  const menuRef = useRef<HTMLDivElement>(null);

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
    setPo(null); setItem(null); setApproveNote("");
    loadPo(sel);
    api.get<SheetCells>(`/documents/${sel}/cells`).then((r) => setCells(r.data.cells)).catch(() => setCells([]));
    api.get<{ width: number; height: number }>(`/purchase-orders/${sel}`).then((r) => setDim({ w: r.data.width || 1700, h: r.data.height || 2200 })).catch(() => undefined);
  }, [sel, loadPo]);

  const current = po?.exceptions.find((e) => e.id === item) ?? null;
  useEffect(() => {  // select the first undecided finding of a PO
    if (po && (!item || !po.exceptions.some((e) => e.id === item))) {
      setItem(po.exceptions.find((e) => !e.decision && e.severity !== "INFO")?.id ?? null);
    }
  }, [po, item]);
  useEffect(() => {
    setTab("decide"); setWide(false); setTried(false); setReopenText("");
    if (!current) return;
    setChoice(current.decision?.action ?? ""); setValue(current.decision?.new_value ?? current.suggested_value ?? ""); setComment("");
    api.get<Decision[]>(`/po-exceptions/${current.id}/history`).then((r) => setHistory(r.data)).catch(() => setHistory([]));
  }, [current?.id]);

  // Export menu: close on outside click or Escape
  useEffect(() => {
    if (!menu) return;
    const onDown = (e: MouseEvent) => { if (!menuRef.current?.contains(e.target as Node)) setMenu(false); };
    const onKey = (e: KeyboardEvent) => { if (e.key === "Escape") setMenu(false); };
    document.addEventListener("mousedown", onDown);
    document.addEventListener("keydown", onKey);
    return () => { document.removeEventListener("mousedown", onDown); document.removeEventListener("keydown", onKey); };
  }, [menu]);

  const nextPo = () => {
    const open = (queue ?? []).filter((r) => !r.approved_by && r.document_id !== sel);
    if (open[0]) setSel(open[0].document_id);
  };
  const refresh = () => { if (sel) loadPo(sel); loadQueue(); announce2(); };

  const needsInput = !!current && choice === "enter" && typesValue(current);
  const check = current && needsInput ? checkValue(current, value) : { msg: null, block: false };
  type MissKind = "name" | "choice" | "value" | "reason";
  const missing: [MissKind, string] | null = !reviewer.name ? ["name", "Choose your name first (Reviewing as, top right)."]
    : !choice ? ["choice", "Choose what to do above."]
    : needsInput && !value.trim() ? ["value", "Enter the value."]
    : needsInput && check.block && check.msg ? ["value", check.msg]
    : !comment.trim() ? ["reason", "Add the reason."] : null;
  const focusMissing = (what: MissKind) => setTimeout(() => {
    const root = rootRef.current;
    const el = what === "name" ? root?.querySelector<HTMLElement>(".page-head select")
      : what === "choice" ? root?.querySelector<HTMLElement>(".choices input[type=radio]:not(:disabled)")
      : what === "value" ? valueRef.current : reasonRef.current;
    el?.focus();
  }, 0);

  const confirm = async () => {
    if (!current || busy) return;
    if (missing) { setTried(true); focusMissing(missing[0]); return; }
    setSaving("one");
    try {
      await api.post(`/po-exceptions/${current.id}/decision`, { reviewer: reviewer.name, action: choice, value: choice === "enter" ? value : null, comment });
      const text = `${CODE_TEXT[current.code] ?? current.code}: ${ACTION_TEXT[choice]}`;
      if (choice === "hold") toast.info(text); else toast.success(text);
      const nextOpen = po?.exceptions.find((e) => e.id !== current.id && !e.decision && e.severity !== "INFO");
      if (nextOpen) setItem(nextOpen.id);
      refresh();
    } catch (e) {
      setError(errText(e, "Could not save the decision"));
    } finally { setSaving(null); }
  };
  const clear = () => { setChoice(""); setValue(current?.suggested_value ?? ""); setComment(""); setTried(false); };
  const reopen = async () => {
    if (!current || busy) return;
    if (!reviewer.name) { setError("Choose your name first."); focusMissing("name"); return; }
    if (!reopenText.trim()) { setTried(true); setTimeout(() => reopenRef.current?.focus(), 0); return; }
    setSaving("reopen");
    try {
      await api.post(`/po-exceptions/${current.id}/decision`, { reviewer: reviewer.name, action: "reopen", comment: reopenText.trim() });
      toast.info("Reopened");
      refresh();
    } catch (e) { setError(errText(e, "Could not reopen")); } finally { setSaving(null); }
  };
  const approve = async () => {
    if (!po) return;
    if (!reviewer.name) { setError("Choose your name first (Reviewing as)."); focusMissing("name"); return; }
    setSaving("approve");
    try {
      await api.post(`/purchase-orders/${po.document_id}/approve`, { reviewer: reviewer.name, comment: approveNote.trim() });
      toast.success(`${po.po_id ?? po.file} approved`);
      setApproveNote("");
      refresh();
    } catch (e) { setError(errText(e, "Could not approve")); } finally { setSaving(null); }
  };

  const q = search.trim().toLowerCase();
  const shown = useMemo(() => (queue ?? [])
    .filter((r) => r.document_id === sel || view === "all" || (view === "done") === !!r.approved_by)
    .filter((r) => r.document_id === sel || !q || (r.po_id ?? "").toLowerCase().includes(q) || r.file.toLowerCase().includes(q) || (r.quote_id ?? "").toLowerCase().includes(q))
    .sort((a, b) => (b.errors > 0 ? 1 : 0) - (a.errors > 0 ? 1 : 0) || (a.po_id ?? a.file).localeCompare(b.po_id ?? b.file)),
  [queue, view, q, sel]);
  const counts = useMemo(() => ({ done: queue?.filter((r) => r.approved_by).length ?? 0, todo: queue?.filter((r) => !r.approved_by).length ?? 0, all: queue?.length ?? 0 }), [queue]);
  const totals = useMemo(() => {
    const todo = (queue ?? []).filter((r) => !r.approved_by);
    return { open: todo.reduce((a, r) => a + r.open, 0), errors: todo.reduce((a, r) => a + r.errors, 0), pos: todo.filter((r) => r.open > 0).length };
  }, [queue]);
  const items = useMemo(() => [...(po?.exceptions ?? [])].sort((a, b) => (a.row ?? -1) - (b.row ?? -1) || SEV_ORDER[a.severity] - SEV_ORDER[b.severity]), [po]);
  const openInfo = items.filter((e) => e.severity === "INFO" && !e.decision);
  const decidedCount = items.filter((e) => e.decision).length;
  const state = (e: PoFinding) => (!e.decision ? "open" : e.decision.action === "hold" ? "held" : "accepted");

  const acceptInfo = async () => {
    if (!reviewer.name) return setError("Choose your name first (Reviewing as).");
    setSaving("bulk");
    for (const e of openInfo) {
      await api.post(`/po-exceptions/${e.id}/decision`, { reviewer: reviewer.name, action: "accept_sheet", comment: "Information only: accepted as read" }).catch(() => undefined);
    }
    setSaving(null);
    toast.success(`${openInfo.length} information item${openInfo.length === 1 ? "" : "s"} accepted`);
    refresh();
  };

  // ↑ / ↓ move through the PO's findings (not while typing)
  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      const t = e.target as HTMLElement;
      if (["INPUT", "TEXTAREA", "SELECT"].includes(t.tagName) || (e.key !== "ArrowDown" && e.key !== "ArrowUp")) return;
      e.preventDefault();
      const at = items.findIndex((i) => i.id === item);
      const to = items[Math.min(items.length - 1, Math.max(0, at + (e.key === "ArrowDown" ? 1 : -1)))];
      if (to) setItem(to.id);
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [items, item]);

  const reasons = choice ? REASONS[choice] ?? GENERIC_REASONS : GENERIC_REASONS;
  const showMiss = (k: MissKind) => tried && missing?.[0] === k;
  const orderTotal = po ? po.order.reduce((a, r) => a + r.line_total, 0) : 0;

  const summary = queue == null ? "Loading…" : totals.open
    ? <><b>{totals.open}</b> to decide on <b>{totals.pos}</b> PO{totals.pos === 1 ? "" : "s"} · {totals.errors} error{totals.errors === 1 ? "" : "s"}</>
    : <>Everything is decided. <Link className="ulink" to="/poc2/approved">Go to approved orders →</Link></>;

  const decidePanel = current && po && (
    <div className="panel-body" key={current.id + (current.decision?.id ?? "")}>
      <div className="row">
        <Sev s={current.severity} />
        <h3>{CODE_TEXT[current.code] ?? current.code}</h3>
        <span className="small muted">{where(current)}</span>
      </div>
      <p className="msg">{current.message}</p>
      <div className="crop">
        <Scan docId={po.document_id} cells={cells} wide={wide} w={dim.w} h={dim.h}
              field={current.field === "quote_no" || current.row == null ? (current.field === "terms" ? "terms" : current.field === "po_no" ? "po_no" : "quote_no") : current.field} row={current.row} />
        <button type="button" className="ulink small" onClick={() => setWide(!wide)} aria-expanded={wide}>{wide ? "Show less" : "Show more of the PO"}</button>
      </div>
      <div className="compare">
        <div className={current.so_value && current.po_value !== current.so_value ? "diff" : ""}><span className="cap">On the PO</span><div className="v">{current.po_value || "—"}</div></div>
        <div><span className="cap">In the sales order</span><div className="v">{current.so_value || "—"}</div></div>
      </div>

      {!current.decision ? (
        <>
          <fieldset>
            <legend>1. What should go on the order?</legend>
            <div className={`choices ${showMiss("choice") ? "need" : ""}`} role="radiogroup" aria-label="Decision">
              {current.allowed.map((a) => {
                const on = choice === a;
                return (
                  <label key={a} className={`choice ${on ? "on" : ""} ${a === "hold" ? "hold" : ""}`}>
                    <input type="radio" name={`decision-${current.id}`} value={a} checked={on} disabled={busy} onChange={() => setChoice(a)} />
                    <span className="t">{label(current, a)}</span>
                    {a === "enter" && on && typesValue(current) && (
                      <>
                        <input ref={valueRef} className={`input ${(showMiss("value") && !value.trim()) || check.msg ? "invalid" : check.msg === "" ? "valid" : ""}`}
                               value={value} maxLength={80} onChange={(e) => setValue(e.target.value)} aria-label="Value" aria-invalid={!!check.msg || (showMiss("value") && !value.trim())}
                               aria-describedby={check.msg != null ? `p2rv-val-${current.id}` : undefined}
                               placeholder={PLACEHOLDER[current.code] ?? "value"} />
                        {check.msg ? <span className="field-msg err" id={`p2rv-val-${current.id}`}>{check.msg}</span>
                          : check.msg === "" ? <span className="field-msg ok" id={`p2rv-val-${current.id}`}>✓ Looks right</span> : null}
                      </>
                    )}
                    <span className="help">{HELP[a]}</span>
                  </label>
                );
              })}
            </div>
          </fieldset>

          <fieldset>
            <legend>2. Reason (required, saved in the audit log)</legend>
            <textarea ref={reasonRef} className={`textarea ${showMiss("reason") ? "invalid" : ""}`} rows={2} maxLength={1000} value={comment}
                      onChange={(e) => setComment(e.target.value)} aria-label="Reason" aria-invalid={showMiss("reason")}
                      onKeyDown={(e) => { if (e.key === "Enter" && (e.ctrlKey || e.metaKey)) { e.preventDefault(); confirm(); } }}
                      placeholder="e.g. Customer confirmed by phone" />
            <div className="chips" aria-label="Suggested reasons">
              <span className="small muted">Suggestions:</span>
              {reasons.map((t) => (
                <button key={t} type="button" className={`chip ${comment.trim() === t ? "on" : ""}`} onClick={() => { setComment(t); reasonRef.current?.focus(); }}>{t}</button>
              ))}
            </div>
          </fieldset>

          <div className="confirm-row">
            <span className={`msg ${missing && tried ? "need" : ""}`} role={missing && tried ? "alert" : undefined}>
              {missing ? <>{tried ? "⚠ " : ""}{missing[1]}</> : <>Recorded as <b>{reviewer.name}</b>, {where(current)}</>}
            </span>
            <button type="button" className="btn" onClick={clear} disabled={busy}>Clear</button>
            <button type="button" className={`btn ${choice === "hold" ? "danger" : "primary"} ${missing ? "soft" : ""}`} disabled={busy} onClick={confirm}
                    title="Ctrl+Enter in the reason box also confirms">
              {saving === "one" ? <><Spinner /> Saving…</> : choice ? `Confirm: ${ACTION_TEXT[choice].toLowerCase()}` : "Confirm"}
            </button>
          </div>
        </>
      ) : (
        <div className="decided">
          <div className="row">
            <Pill tone={state(current) === "held" ? "amber" : "green"}>{state(current)}</Pill>
            <b>{ACTION_TEXT[current.decision.action] ?? current.decision.action}{current.decision.new_value && current.decision.action !== "hold" ? `: ${current.decision.new_value}` : ""}</b>
          </div>
          <p className="small muted by">by <b>{current.decision.reviewer}</b>, {fmtTime(current.decision.decided_at)}{current.decision.comment ? <> · <i>{current.decision.comment}</i></> : null}</p>
          {po.approved_by ? (
            <p className="small muted by">This PO is approved, so its decisions can't be reopened.</p>
          ) : (
            <div className="reopen">
              <textarea ref={reopenRef} className={`textarea ${tried && !reopenText.trim() ? "invalid" : ""}`} maxLength={1000} value={reopenText}
                        onChange={(e) => setReopenText(e.target.value)} placeholder="Reason to reopen (required)" aria-label="Reason to reopen"
                        aria-invalid={tried && !reopenText.trim()} />
              {tried && !reopenText.trim() && <p className="field-msg err">Add the reason for reopening.</p>}
              <div className="row"><button type="button" className="btn" disabled={busy} onClick={reopen}>{saving === "reopen" ? <><Spinner /> Saving…</> : "Reopen"}</button></div>
            </div>
          )}
        </div>
      )}

      {history.length > 0 && (
        <details className="hist">
          <summary>History ({history.length})</summary>
          <ul>
            {history.map((h) => (
              <li key={h.id}>{fmtTime(h.decided_at)} · {h.reviewer} · {ACTION_TEXT[h.action] ?? h.action}
                {h.new_value != null ? ` (${h.old_value || "—"} → ${h.new_value})` : ""} · {h.comment}</li>
            ))}
          </ul>
        </details>
      )}
    </div>
  );

  const donePanel = po && (
    <div className="panel-body">
      {po.open ? <Empty>Pick an item on the left.</Empty> : (
        <>
          <h3 className="done-title">✓ Every item on {po.po_id ?? po.file} is decided</h3>
          <p className="muted done-sub">{po.order.length} order line{po.order.length === 1 ? "" : "s"} · {po.held} on hold · <b>{money2(orderTotal)}</b></p>
          <div className="done-act">
            {po.approved_by ? (
              <><Pill tone="green">Approved</Pill> <span className="small muted">by {po.approved_by}{po.approved_at ? `, ${fmtTime(po.approved_at)}` : ""}</span></>
            ) : po.held ? (
              <Alert tone="warn">Items on hold keep this PO from being approved until they are decided.</Alert>
            ) : po.blocked || !po.quote_id ? (
              <Alert tone="warn">Resolve the quote first.</Alert>
            ) : (
              <div className="row">
                <input className="input note" value={approveNote} onChange={(e) => setApproveNote(e.target.value)} placeholder="Approval note (optional)" maxLength={1000} aria-label="Approval note" />
                <button type="button" className="btn primary" disabled={busy || !po.can_approve || !reviewer.name} onClick={approve}
                        title={!reviewer.name ? "Choose your name first (Reviewing as)" : undefined}>
                  {saving === "approve" ? <><Spinner /> Approving…</> : "Approve purchase order"}
                </button>
              </div>
            )}
          </div>
          <div className="row done-nav">
            <button type="button" className="btn" onClick={nextPo}>Next PO →</button>
            <Link className="ulink" to="/poc2/approved">See approved orders</Link>
          </div>
        </>
      )}
    </div>
  );

  return (
    <section className="p2rv" ref={rootRef}>
      <PageHead title="Review" sub={summary} actions={<>
        <ReviewerPicker2 {...reviewer} label="Reviewing as" />
        <div className="menu" ref={menuRef}>
          <button type="button" className="btn" aria-haspopup="menu" aria-expanded={menu} onClick={() => setMenu(!menu)}>
            <Icon name="download" size={14} /> Export ▾
          </button>
          {menu && (
            <div className="menu-pop" role="menu">
              <a role="menuitem" href="/api/v1/po-review/report.csv" download onClick={() => setMenu(false)}><Icon name="download" size={14} /> Findings + decisions (CSV)</a>
              <a role="menuitem" href="/api/v1/po-review/report.xlsx" download onClick={() => setMenu(false)}><Icon name="download" size={14} /> Excel report</a>
            </div>
          )}
        </div>
      </>} />

      {!reviewer.name && (
        <Alert tone="warn">Choose your name (Reviewing as, top right) to start deciding. Every decision is recorded with your name, the time and your comment.</Alert>
      )}
      {queue && !queue.length && (
        <Alert tone="bad">Nothing to review yet: import the sales orders (<Link to="/sales-orders">top bar</Link>) and add purchase orders.</Alert>
      )}

      <div className="review-bar">
        <Seg value={view} onChange={setView} items={[
          { key: "todo", label: "To do", n: counts.todo }, { key: "done", label: "Approved", n: counts.done }, { key: "all", label: "All", n: counts.all },
        ]} />
        <SearchBox value={search} onChange={setSearch} placeholder="Find a PO or quote…" />
        <span className="small subtle">↑ ↓ move between items</span>
      </div>

      <div className="review-grid">
        <nav className="panel flush col-sheets" aria-label="Purchase orders">
          <div className="panel-head"><h3>Purchase orders <Count n={shown.length} /></h3></div>
          <div className="col-scroll">
            {shown.length ? shown.map((r) => (
              <button type="button" key={r.document_id} className={`sheetbtn ${r.document_id === sel ? "sel" : ""}`} aria-current={r.document_id === sel}
                      onClick={() => setSel(r.document_id)}>
                <span className="top">
                  <b>{r.po_id ?? r.file}</b>
                  {r.open ? <span className={`opencount ${r.errors ? "err" : ""}`} title={`${r.open} to decide${r.errors ? `, ${r.errors} errors` : ""}`}>{r.open}</span>
                    : <span className="opencount done" title={r.approved_by ? "Approved" : "All decided"}>✓</span>}
                </span>
                <span className="small muted">{r.quote_id ?? "no quote"} · {r.file}</span>
                {r.held > 0 && <span className="pill amber">{r.held} on hold</span>}
              </button>
            )) : <Empty>{view === "todo" ? "No POs waiting. 🎉" : "No POs."}</Empty>}
          </div>
        </nav>

        <section className="panel flush col-items" aria-label="Differences">
          {po ? (
            <>
              <div className="panel-head">
                <h3>{po.po_id ?? po.file} · {decidedCount} of {items.length} decided</h3>
                <Link to="/poc2/reading" className="ulink small">Open PO</Link>
              </div>
              <div className="col-scroll">
                {items.length ? items.map((e) => (
                  <button type="button" key={e.id} className={`itembtn ${e.id === item ? "sel" : ""}`} aria-current={e.id === item} onClick={() => setItem(e.id)}>
                    <span className="top">
                      <span className="item-title">
                        <span className={`mark ${state(e)}`} aria-label={state(e)}>{state(e) === "held" ? "Ⅱ" : state(e) === "open" ? "" : "✓"}</span>
                        {CODE_TEXT[e.code] ?? e.code}
                      </span>
                      <Sev s={e.severity} />
                    </span>
                    <span className="item-loc">{where(e)}</span>
                  </button>
                )) : <Empty>No differences to decide.</Empty>}
              </div>
              {openInfo.length > 0 && (
                <div className="panel-body bulk">
                  <button type="button" className="btn" disabled={busy || !reviewer.name} onClick={acceptInfo}
                          title="Information-only items, accepted as read, under your name">
                    {saving === "bulk" ? <><Spinner /> Saving…</> : `Accept ${openInfo.length} information item${openInfo.length === 1 ? "" : "s"}`}
                  </button>
                </div>
              )}
            </>
          ) : <Empty>{queue == null ? "Loading…" : "Nothing to show here."}</Empty>}
        </section>

        <section className="panel flush col-detail" aria-label="Decision">
          {po ? (
            <>
              <div className="panel-head tabs-head">
                <Tabs value={tab} onChange={setTab} label="Decision or order" items={[
                  { key: "decide", label: current ? "Decide" : "PO" }, { key: "order", label: "Sales order" },
                ]} />
              </div>
              {tab === "order" ? <div className="panel-body"><SalesOrder po={po} /></div> : current ? decidePanel : donePanel}
            </>
          ) : <Empty>{queue == null ? "Loading…" : "Nothing to show here."}</Empty>}
        </section>
      </div>
    </section>
  );
}
