import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { toast, useToastError } from "../../components/Toast";
import { Link } from "react-router-dom";
import { api } from "../../api/client";
import type { DocumentPage, SheetCells } from "../../api/types";
import { ACTION_TEXT, CODE_TEXT, Decision, QueueItem, Sheet, errText, fmtTime, useReviewer } from "./review";
import { JobDataView, OpSummary } from "./JobDataView";
import { announceChange } from "./Wizard";

/*
 * Review, one sheet at a time:
 *   sheets (progress)  |  that sheet's exceptions (checklist)  |  the decision for the selected one
 * Buttons show the values they would approve, a comment is one click away (quick chips), the next
 * open item is selected after each decision, and a finished sheet can be approved for billing here.
 */

type View = "todo" | "decided" | "all";
const SEV_ORDER = { ERROR: 0, WARN: 1, INFO: 2 } as const;
type Choice = "accept_sheet" | "accept_job_data" | "correct" | "hold";
interface Option { action: Choice; title: string; value: string | null; help: string; disabledWhy: string | null }

interface SheetGroup {
  documentId: string;
  file: string;
  job: string;
  priority: boolean;
  uploaded: string | null;
  items: QueueItem[];
  open: number;
  errors: number;
}

const isOpen = (i: QueueItem) => i.state === "open";
const where = (i: QueueItem) => [i.row ? `Row ${i.row}` : "Header", i.op_seq ? `OP ${i.op_seq}` : null, i.field.replace("_", " ")]
  .filter(Boolean).join(" · ");
const jobDataOf = (i: QueueItem) => (i.code.startsWith("JOB_") ? i.suggested_value : i.job_data_value);
const usable = (v: string | null | undefined) => !!v && !v.startsWith("(");

export default function ReviewQueue() {
  const reviewer = useReviewer();
  const [items, setItems] = useState<QueueItem[] | null>(null);
  const [uploaded, setUploaded] = useState<Record<string, string>>({});
  const [view, setView] = useState<View>("todo");
  const [search, setSearch] = useState("");
  const [sheetId, setSheetId] = useState<string | null>(null);
  const [itemId, setItemId] = useState<string | null>(null);
  const [, setError] = useToastError();
  const [tab, setTab] = useState<"decide" | "job">("decide");

  const load = useCallback(() => {
    api.get<QueueItem[]>("/review/queue", { params: { state: "all" } })
      .then((r) => setItems(r.data))
      .catch((e) => setError(errText(e, "Failed to load the review queue")));
  }, []);
  useEffect(load, [load]);
  useEffect(() => {
    api.get<DocumentPage>("/documents", { params: { limit: 100 } })
      .then((r) => setUploaded(Object.fromEntries(r.data.items.map((d) => [d.id, d.created_at]))))
      .catch(() => undefined);
  }, []);

  // group by sheet; sheets with open errors first, then priority customers, then job
  const sheets = useMemo<SheetGroup[]>(() => {
    const by = new Map<string, SheetGroup>();
    for (const i of items ?? []) {
      const g = by.get(i.document_id) ?? { documentId: i.document_id, file: i.file, job: i.job_no ?? "?",
        priority: false, uploaded: uploaded[i.document_id] ?? null, items: [], open: 0, errors: 0 };
      g.items.push(i);
      g.priority ||= i.priority_customer;
      if (isOpen(i)) {
        g.open += 1;
        if (i.severity === "ERROR") g.errors += 1;
      }
      by.set(i.document_id, g);
    }
    const q = search.trim().toLowerCase();
    return [...by.values()]
      .map((g) => ({ ...g, items: [...g.items].sort((a, b) =>
        (a.row ?? -1) - (b.row ?? -1) || SEV_ORDER[a.severity] - SEV_ORDER[b.severity]) }))
      // the sheet being worked on stays listed until the reviewer moves on, so its approval card can show
      .filter((g) => g.documentId === sheetId
        || (view === "todo" ? g.open > 0 : view === "decided" ? g.open === 0 : true))
      .filter((g) => !q || g.file.toLowerCase().includes(q) || g.job.toLowerCase().includes(q))
      .sort((a, b) => (b.errors > 0 ? 1 : 0) - (a.errors > 0 ? 1 : 0) || Number(b.priority) - Number(a.priority)
        || a.job.localeCompare(b.job) || (a.uploaded ?? "").localeCompare(b.uploaded ?? ""));
  }, [items, uploaded, view, search, sheetId]);

  const sheet = sheets.find((s) => s.documentId === sheetId) ?? null;
  const item = sheet?.items.find((i) => i.id === itemId) ?? null;
  // the job the sheet is reconciled against (the reviewer's pick if the sheet's number was not found)
  const notFound = sheet?.items.find((i) => i.code === "JOB_NOT_FOUND") ?? null;
  const jobNo = sheet ? (sheet.items.find((i) => i.code !== "JOB_NOT_FOUND")?.job_no ?? notFound?.job_no ?? null) : null;
  // keep a sheet and an item selected
  useEffect(() => {
    if (!sheets.length) return;
    if (!sheet) setSheetId(sheets[0].documentId);
  }, [sheets, sheet]);
  useEffect(() => {  // a finished sheet opens on its approval card; click an item to look at it again
    if (sheet && !item && sheet.open > 0) setItemId(sheet.items.find(isOpen)?.id ?? null);
  }, [sheet, item]);

  const totals = useMemo(() => {
    const all = items ?? [];
    const open = all.filter(isOpen);
    const info = open.filter((i) => i.severity === "INFO").length;  // information only: never blocks billing
    return { open: open.length - info, info, errors: open.filter((i) => i.severity === "ERROR").length,
      sheets: new Set(open.map((i) => i.document_id)).size, decided: all.length - open.length, all: all.length };
  }, [items]);

  // after a decision: reload, then go to the next open item on this sheet
  const decided = async () => {
    announceChange();
    const r = await api.get<QueueItem[]>("/review/queue", { params: { state: "all" } }).catch(() => null);
    if (!r) return load();
    setItems(r.data);
    const mine = r.data.filter((i) => i.document_id === sheetId)
      .sort((a, b) => (a.row ?? -1) - (b.row ?? -1) || SEV_ORDER[a.severity] - SEV_ORDER[b.severity]);
    const at = mine.findIndex((i) => i.id === itemId);
    const next = [...mine.slice(at + 1), ...mine.slice(0, Math.max(at, 0))].find(isOpen);
    setItemId(next?.id ?? null);
  };

  // ↑ / ↓ move through the sheet's exceptions (not while typing)
  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      const t = e.target as HTMLElement;
      if (!sheet || ["INPUT", "TEXTAREA", "SELECT"].includes(t.tagName)) return;
      if (e.key !== "ArrowDown" && e.key !== "ArrowUp") return;
      e.preventDefault();
      const at = sheet.items.findIndex((i) => i.id === itemId);
      const to = sheet.items[Math.min(sheet.items.length - 1, Math.max(0, at + (e.key === "ArrowDown" ? 1 : -1)))];
      if (to) setItemId(to.id);
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [sheet, itemId]);

  return (
    <section className="rv">
      <header className="rv-head">
        <div>
          <h2>Review</h2>
          <p className="muted">
            {items == null ? "Loading…" : totals.open
              ? <><strong>{totals.open}</strong> to decide on <strong>{totals.sheets}</strong> sheet{totals.sheets === 1 ? "" : "s"}
                {totals.errors ? <> · <span className="rv-err">{totals.errors} errors</span></> : null}
                {totals.info ? <> · {totals.info} information only</> : null} · {totals.decided} decided</>
              : <>Everything that blocks billing is decided{totals.info ? ` (${totals.info} information items left)` : ""}.{" "}
                <Link to="/poc1/billing">Go to billing →</Link></>}
          </p>
        </div>
        <label className={`rv-who ${reviewer.name ? "" : "missing"}`}>
          <span>Reviewing as</span>
          <select value={reviewer.name} onChange={(e) => reviewer.choose(e.target.value)}>
            <option value="">Choose your name…</option>
            {reviewer.names.map((n) => <option key={n} value={n}>{n}</option>)}
          </select>
        </label>
        <details className="rv-export">
          <summary>Export</summary>
          <a href="/api/v1/review/exceptions.csv" download>Exceptions + decisions (CSV)</a>
          <a href="/api/v1/review/report.xlsx" download>Excel report</a>
        </details>
      </header>

      {!reviewer.name && (
        <div className="rv-banner">Choose your name (Reviewing as, top right) to start deciding. Every decision is
          recorded with your name, the time and your comment.</div>
      )}

      <div className="rv-tools">
        <div className="seg" role="tablist" aria-label="Show">
          {([["todo", `To do (${totals.open + totals.info})`], ["decided", "Done"], ["all", "All"]] as [View, string][]).map(([v, label]) => (
            <button key={v} role="tab" aria-selected={view === v} className={view === v ? "on" : ""} onClick={() => setView(v)}>
              {label}
            </button>
          ))}
        </div>
        <input type="search" value={search} onChange={(e) => setSearch(e.target.value)} placeholder="Find a job or file…"
               aria-label="Find a job or file" />
        <span className="muted rv-keys">↑ ↓ move between items</span>
      </div>

      <div className="rv-grid">
        <SheetList sheets={sheets} selected={sheetId} onPick={(id) => { setSheetId(id); setItemId(null); }} view={view} />
        {sheet ? (
          <>
            <ItemList sheet={sheet} selected={itemId} onPick={setItemId} reviewer={reviewer.name} onDone={decided} />
            <div className="rv-right">
              <div className="rv-tabs" role="tablist" aria-label="Decision or job data">
                <button role="tab" aria-selected={tab === "decide"} className={tab === "decide" ? "on" : ""}
                        onClick={() => setTab("decide")}>{item ? "Decide" : "Sheet"}</button>
                <button role="tab" aria-selected={tab === "job"} className={tab === "job" ? "on" : ""}
                        onClick={() => setTab("job")}>Job data</button>
              </div>
              {tab === "job" ? (
                <article className="rv-panel">
                  <JobDataView documentId={sheet.documentId} jobNo={jobNo} highlightOp={item?.op_seq ?? null}
                               issue={item ? `${CODE_TEXT[item.code] ?? item.code} · ${where(item)}` : null}
                               suggested={notFound && notFound.state === "open" ? notFound.suggested_value : null} />
                </article>
              ) : item ? (
                <DecisionPanel key={item.id + (item.decision?.id ?? "")} item={item} reviewer={reviewer.name} onDone={decided}
                               jobNo={jobNo} onShowJob={() => setTab("job")} />
              ) : (
                <SheetDone sheet={sheet} reviewer={reviewer.name} onApproved={load}
                           onNext={() => {
                             const i = sheets.findIndex((s) => s.documentId === sheet.documentId);
                             const nxt = sheets.slice(i + 1).find((s) => s.open > 0) ?? sheets.find((s) => s.open > 0 && s !== sheet);
                             if (nxt) { setSheetId(nxt.documentId); setItemId(null); }
                           }} />
              )}
            </div>
          </>
        ) : (
          <div className="rv-empty">{items == null ? "Loading…" : "Nothing to show here."}</div>
        )}
      </div>
    </section>
  );
}

// -------------------------------------------------------------------------------------------
// Sheets
// -------------------------------------------------------------------------------------------
function SheetList({ sheets, selected, onPick, view }: { sheets: SheetGroup[]; selected: string | null;
  onPick: (id: string) => void; view: View }) {
  const files = new Map<string, number>();
  sheets.forEach((s) => files.set(s.file, (files.get(s.file) ?? 0) + 1));
  return (
    <nav className="rv-sheets" aria-label="Sheets">
      <div className="rv-col-head">Sheets <span className="muted">({sheets.length})</span></div>
      <ul>
        {sheets.map((s) => {
          const done = s.items.length - s.open;
          return (
            <li key={s.documentId}>
              <button className={s.documentId === selected ? "on" : ""} onClick={() => onPick(s.documentId)}>
                <span className="rv-sheet-top">
                  <strong>Job {s.job}</strong>
                  {s.open === 0 ? <span className="rv-tick" title="All decided">✓</span>
                    : <span className={`rv-count ${s.errors ? "err" : ""}`}>{s.open}</span>}
                </span>
                <span className="muted rv-file">
                  {s.file}{(files.get(s.file) ?? 0) > 1 && s.uploaded ? ` · ${fmtTime(s.uploaded)}` : ""}
                </span>
                {s.priority && <span className="rv-prio">Priority customer</span>}
                <span className="rv-progress" aria-label={`${done} of ${s.items.length} decided`}>
                  <span style={{ width: `${(done / s.items.length) * 100}%` }} />
                </span>
              </button>
            </li>
          );
        })}
        {!sheets.length && <li className="muted rv-none">{view === "todo" ? "No sheets waiting. 🎉" : "No sheets."}</li>}
      </ul>
    </nav>
  );
}

// -------------------------------------------------------------------------------------------
// The selected sheet's exceptions
// -------------------------------------------------------------------------------------------
function ItemList({ sheet, selected, onPick, reviewer, onDone }: { sheet: SheetGroup; selected: string | null;
  onPick: (id: string) => void; reviewer: string; onDone: () => void }) {
  const ref = useRef<HTMLUListElement>(null);
  useEffect(() => {
    ref.current?.querySelector(".on")?.scrollIntoView({ block: "nearest" });
  }, [selected]);
  const openInfo = sheet.items.filter((i) => isOpen(i) && i.severity === "INFO");
  const [busy, setBusy] = useState(false);
  const acceptInfo = async () => {
    if (!reviewer) return;
    setBusy(true);
    for (const i of openInfo) {
      await api.post(`/exceptions/${i.id}/decision`, { reviewer, action: "accept_sheet",
        comment: "Information only: accepted as read" }).catch(() => undefined);
    }
    setBusy(false);
    toast.success(`${openInfo.length} information item${openInfo.length === 1 ? "" : "s"} accepted`);
    onDone();
  };
  const done = sheet.items.length - sheet.open;
  return (
    <div className="rv-items">
      <div className="rv-col-head">
        <span>Job {sheet.job} <span className="muted">· {done} of {sheet.items.length} decided</span></span>
        <Link to="/poc1/documents" className="muted">Open sheet</Link>
      </div>
      <ul ref={ref}>
        {sheet.items.map((i) => (
          <li key={i.id}>
            <button className={`${i.id === selected ? "on" : ""} sev-${i.severity}`} onClick={() => onPick(i.id)}>
              <span className={`rv-state ${i.state}`} aria-label={i.state}>
                {i.state === "open" ? "" : i.state === "held" ? "Ⅱ" : "✓"}
              </span>
              <span className="rv-item-text">
                <span className="rv-item-title">{CODE_TEXT[i.code] ?? i.code}</span>
                <span className="muted">{where(i)}</span>
              </span>
              <span className={`sev ${i.severity}`}>{i.severity === "WARN" ? "CHECK" : i.severity}</span>
            </button>
          </li>
        ))}
      </ul>
      {openInfo.length > 0 && (
        <button className="rv-bulk" disabled={busy || !reviewer} onClick={acceptInfo}
                title="Unit conversions and other information-only items, accepted as read, under your name">
          {busy ? "Saving…" : `Accept ${openInfo.length} information item${openInfo.length === 1 ? "" : "s"}`}
        </button>
      )}
    </div>
  );
}

// -------------------------------------------------------------------------------------------
// One decision
// -------------------------------------------------------------------------------------------
const REASONS: Record<string, string[]> = {
  accept_sheet: ["Checked against the scan: the sheet value is correct", "Operator wrote it clearly; the job data is out of date", "Confirmed with the shop floor"],
  accept_job_data: ["Checked against the scan: the sheet value was misread", "Sheet value is a typo; the time scans are right", "Confirmed against the time scans"],
  correct: ["Checked against the scan: the operator wrote this value", "Read from the scan; OCR misread the handwriting", "Crossed-out value replaced by the one next to it"],
  hold: ["Needs a supervisor to confirm", "Scan is unreadable; asked for a rescan", "Waiting for the job data to be updated"],
};
const GENERIC_REASONS = ["Checked against the scan", "Confirmed with the operator", "Needs a supervisor to confirm"];

function DecisionPanel({ item, reviewer, onDone, jobNo, onShowJob }: { item: QueueItem; reviewer: string; onDone: () => void;
  jobNo: string | null; onShowJob: () => void }) {
  const [comment, setComment] = useState("");
  const [value, setValue] = useState(item.suggested_value ?? "");
  const [busy, setBusy] = useState<string | null>(null);
  const [, setError] = useToastError();
  const [history, setHistory] = useState<Decision[]>([]);
  const [wide, setWide] = useState(false);
  const commentRef = useRef<HTMLTextAreaElement>(null);
  useEffect(() => {
    api.get<Decision[]>(`/exceptions/${item.id}/history`).then((r) => setHistory(r.data)).catch(() => undefined);
  }, [item.id]);

  const sheetVal = item.sheet_value;
  const jobVal = jobDataOf(item);
  const canSheet = item.code !== "JOB_NOT_FOUND" && usable(sheetVal) && sheetVal !== "(blank)" && sheetVal !== "(row empty)";
  const canJob = usable(jobVal);
  const [choice, setChoice] = useState<Choice | null>(null);
  const valueRef = useRef<HTMLInputElement>(null);
  const options: Option[] = [
    { action: "accept_sheet", title: "Keep the sheet value", value: canSheet ? sheetVal : "—",
      help: "What was written on the routing sheet",
      disabledWhy: canSheet ? null : item.code === "JOB_NOT_FOUND" ? "This job number is not in the job data" : "Nothing usable was read on the sheet" },
    { action: "accept_job_data", title: "Use the job data value", value: canJob ? jobVal! : "—",
      help: item.code.startsWith("JOB_") ? "The suggested job from the job data" : "From the job's time scans",
      disabledWhy: canJob ? null : "The job data has no value for this" },
    { action: "correct", title: "Enter a different value", value: null, help: "Type the value you read on the scan", disabledWhy: null },
    { action: "hold", title: "Put on hold", value: "Hold", help: "Keep it out of billing until someone decides", disabledWhy: null },
  ];
  const chosen = options.find((o) => o.action === choice) ?? null;
  const missing = !reviewer ? "Choose your name first (Reviewing as, top right)."
    : !choice ? "Choose what to do above."
      : choice === "correct" && !value.trim() ? "Enter the value."
        : !comment.trim() ? "Add the reason." : null;
  const confirmLabel = !chosen ? "Confirm"
    : chosen.action === "accept_sheet" ? `Confirm: keep ${sheetVal}`
      : chosen.action === "accept_job_data" ? `Confirm: use ${jobVal}`
        : chosen.action === "correct" ? (value.trim() ? `Confirm: set to ${value.trim()}` : "Confirm: set value")
          : "Confirm: put on hold";
  const pick = (c: Choice) => {
    setChoice(c);
    setError(null);
    if (c === "correct") setTimeout(() => valueRef.current?.focus(), 0);
    else setTimeout(() => commentRef.current?.focus(), 0);
  };

  const send = async (action: string) => {
    setError(null);
    if (!reviewer) return setError("Choose your name first (Reviewing as, top right).");
    if (!comment.trim()) {
      commentRef.current?.focus();
      return setError(action === "reopen" ? "Add the reason for reopening." : "Add the reason.");
    }
    setBusy(action);
    try {
      await api.post(`/exceptions/${item.id}/decision`, { reviewer, action, comment, value: action === "correct" ? value : null });
      toast.success(({ accept_sheet: "Kept the sheet value", accept_job_data: "Used the job data value", correct: "Value corrected",
        hold: "Put on hold", reopen: "Reopened" } as Record<string, string>)[action] ?? "Decision saved");
      onDone();
    } catch (e) {
      setError(errText(e, "Could not save the decision"));
    } finally {
      setBusy(null);
    }
  };

  return (
    <article className="rv-panel">
      <div className="rv-panel-head">
        <span className={`sev ${item.severity}`}>{item.severity === "WARN" ? "CHECK" : item.severity}</span>
        <h3>{CODE_TEXT[item.code] ?? item.code}</h3>
        <span className="muted">{where(item)}</span>
      </div>
      <p className="rv-msg">{item.message}</p>

      <div className={`rv-crop-wrap ${wide ? "wide" : ""}`}>
        <CellCrop docId={item.document_id} cellIds={item.cell_ids} wide={wide} />
        <button className="rv-link" onClick={() => setWide(!wide)}>{wide ? "Show less" : "Show more of the sheet"}</button>
      </div>

      <div className="rv-compare">
        <div><span className="muted">On the sheet</span><strong>{sheetVal || "—"}</strong></div>
        <div><span className="muted">In the job data</span><strong>{jobVal || "—"}</strong></div>
      </div>
      <div className="rv-opwrap">
        <OpSummary jobNo={item.code === "JOB_NOT_FOUND" ? null : jobNo} opSeq={item.op_seq} />
        <button className="rv-link inline" onClick={onShowJob}>See the whole job →</button>
      </div>

      {item.state === "open" ? (
        <>
          <fieldset className="rv-decide">
            <legend>1. What should be billed?</legend>
            <div className="rv-options" role="radiogroup" aria-label="Decision">
              {options.map((o) => {
                const disabled = !!o.disabledWhy || !!busy;
                const on = choice === o.action;
                return (
                  <label key={o.action} className={`rv-option ${on ? "on" : ""} ${o.disabledWhy ? "off" : ""} ${o.action === "hold" ? "hold" : ""}`}
                         title={o.disabledWhy ?? undefined}>
                    <input type="radio" name={`decision-${item.id}`} className="sr-only" checked={on} disabled={disabled}
                           onChange={() => pick(o.action)} />
                    <span className="rv-radio" aria-hidden />
                    <span className="rv-opt-body">
                      <span className="rv-opt-title">{o.title}</span>
                      {o.action === "correct" ? (
                        <input ref={valueRef} className="rv-opt-input" value={value} maxLength={80} placeholder="e.g. 2.6"
                               aria-label="Corrected value" onFocus={() => setChoice("correct")}
                               onChange={(e) => { setValue(e.target.value); setChoice("correct"); }} />
                      ) : (
                        <strong className="rv-opt-value">{o.value}</strong>
                      )}
                      <span className="rv-opt-help">{o.disabledWhy ?? o.help}</span>
                    </span>
                  </label>
                );
              })}
            </div>
          </fieldset>

          <fieldset className="rv-decide">
            <legend>2. Reason <span className="muted">(required, saved in the audit log)</span></legend>
            <textarea ref={commentRef} rows={2} maxLength={1000} value={comment} className="rv-reason"
                      onChange={(e) => setComment(e.target.value)} aria-label="Reason"
                      placeholder="e.g. Checked against the scan: the operator wrote 0"
                      onKeyDown={(e) => { if (e.key === "Enter" && (e.ctrlKey || e.metaKey) && !missing && choice) send(choice); }} />
            <div className="rv-chips rv-suggest" aria-label="Suggested reasons">
              <span className="muted">Suggestions:</span>
              {(choice ? REASONS[choice] : GENERIC_REASONS).map((t) => (
                <button key={t} type="button" className={comment.trim() === t ? "on" : ""}
                        onClick={() => { setComment(t); commentRef.current?.focus(); }}>{t}</button>
              ))}
            </div>
          </fieldset>

          <div className="rv-confirm">
            <span className="rv-confirm-what">
              {missing ?? <>Recorded as <strong>{reviewer}</strong>, {where(item)}</>}
            </span>
            {choice && <button type="button" className="rv-clear" onClick={() => setChoice(null)} disabled={!!busy}>Clear</button>}
            <button type="button" className={`rv-confirm-btn ${choice === "hold" ? "hold" : ""}`}
                    disabled={!!missing || !!busy} onClick={() => choice && send(choice)}
                    aria-label={busy ? "Saving" : confirmLabel} title={missing ?? "Ctrl+Enter in the reason box also confirms"}>
              {busy ? "Saving…" : confirmLabel}
            </button>
          </div>
        </>
      ) : (
        <div className="rv-decided">
          <p>
            <span className={`badge st-${item.state}`}>{item.state}</span>{" "}
            {item.decision && <>{ACTION_TEXT[item.decision.action]}{item.decision.new_value ? `: ${item.decision.new_value}` : ""}
              {" "}by <strong>{item.decision.reviewer}</strong>, {fmtTime(item.decision.decided_at)}
              {item.decision.comment ? <> · <em>{item.decision.comment}</em></> : null}</>}
          </p>
          <div className="rv-comment">
            <textarea ref={commentRef} rows={1} maxLength={1000} value={comment} onChange={(e) => setComment(e.target.value)}
                      placeholder="Reason to reopen (required)" aria-label="Reason to reopen" />
          </div>
          <button disabled={!!busy} onClick={() => send("reopen")}>Reopen</button>
        </div>
      )}

      {history.length > 0 && (
        <details className="rv-history">
          <summary>History ({history.length})</summary>
          <ul>
            {history.map((h) => (
              <li key={h.id}>
                {fmtTime(h.decided_at)} · <strong>{h.reviewer}</strong> · {ACTION_TEXT[h.action] ?? h.action}
                {h.new_value != null ? ` (${h.old_value || "—"} → ${h.new_value})` : ""} · <em>{h.comment}</em>
              </li>
            ))}
          </ul>
        </details>
      )}
    </article>
  );
}

// -------------------------------------------------------------------------------------------
// A finished sheet: approve it for billing here
// -------------------------------------------------------------------------------------------
function SheetDone({ sheet, reviewer, onApproved, onNext }: { sheet: SheetGroup; reviewer: string; onApproved: () => void;
  onNext: () => void }) {
  const [state, setState] = useState<Sheet | null>(null);
  const [note, setNote] = useState("");
  const [busy, setBusy] = useState(false);
  const [, setError] = useToastError();
  const load = useCallback(() => {
    api.get<Sheet>(`/documents/${sheet.documentId}/review`).then((r) => setState(r.data)).catch(() => undefined);
  }, [sheet.documentId]);
  useEffect(load, [load, sheet.open]);
  const approve = async () => {
    setError(null);
    if (!reviewer) return setError("Choose your name first.");
    setBusy(true);
    try {
      const r = await api.post<Sheet>(`/documents/${sheet.documentId}/approve`, { reviewer, comment: note });
      setState(r.data);
      toast.success("Sheet approved for billing");
      onApproved();
      announceChange();
    } catch (e) {
      setError(errText(e, "Could not approve"));
    } finally {
      setBusy(false);
    }
  };
  const amount = state?.lines.reduce((a, l) => a + (l.amount ?? 0), 0) ?? 0;
  return (
    <article className="rv-panel rv-done">
      {sheet.open > 0 ? (
        <p className="muted">Pick an item on the left.</p>
      ) : (
        <>
          <h3>✓ Every item on job {sheet.job} is decided</h3>
          {state && (
            <p className="muted">
              {state.lines.length} billing line{state.lines.length === 1 ? "" : "s"}
              {state.held ? ` · ${state.held} on hold` : ""} · {amount.toLocaleString(undefined, { style: "currency", currency: "USD" })}
            </p>
          )}
          {state?.approved_by ? (
            <p><span className="badge completed">Approved for billing</span> by {state.approved_by}, {fmtTime(state.approved_at)}</p>
          ) : state?.can_approve ? (
            <div className="rv-approve">
              <input value={note} onChange={(e) => setNote(e.target.value)} placeholder="Approval note (optional)" maxLength={1000} />
              <button className="primary" disabled={busy || !reviewer} onClick={approve}>Approve for billing</button>
            </div>
          ) : state && state.held > 0 ? (
            <p className="muted">Items on hold keep this sheet out of billing until they are decided.</p>
          ) : null}
          <div className="rv-done-nav">
            <button onClick={onNext}>Next sheet →</button>
            <Link to="/poc1/billing">See billing</Link>
          </div>
        </>
      )}
    </article>
  );
}

// -------------------------------------------------------------------------------------------
// The part of the scan the exception is about, with its cell outlined
// -------------------------------------------------------------------------------------------
const cellCache = new Map<string, Promise<{ cells: SheetCells; w: number; h: number }>>();

function CellCrop({ docId, cellIds, wide }: { docId: string; cellIds: string[]; wide: boolean }) {
  const [data, setData] = useState<{ cells: SheetCells; w: number; h: number } | null>(null);
  useEffect(() => {
    let live = true;
    if (!cellCache.has(docId)) {
      cellCache.set(docId, Promise.all([api.get<SheetCells>(`/documents/${docId}/cells`),
        api.get<{ width: number; height: number }>(`/documents/${docId}`)])
        .then(([c, d]) => ({ cells: c.data, w: d.data.width, h: d.data.height })));
    }
    cellCache.get(docId)!.then((d) => live && setData(d)).catch(() => cellCache.delete(docId));
    return () => {
      live = false;
    };
  }, [docId]);
  if (!data) return <div className="rv-crop placeholder" />;
  const cells = data.cells.cells.filter((c) => cellIds.includes(c.id));
  const pts = (cells.length ? cells : data.cells.cells.filter((c) => c.field === "job_no")).flatMap((c) => c.polygon);
  if (!pts.length) return null;
  const xs = pts.map((p) => p[0]);
  const ys = pts.map((p) => p[1]);
  const padX = wide ? 900 : 380, padY = wide ? 420 : 70;
  const x0 = Math.max(0, Math.min(...xs) - padX), x1 = Math.min(data.w, Math.max(...xs) + padX);
  const y0 = Math.max(0, Math.min(...ys) - padY), y1 = Math.min(data.h, Math.max(...ys) + padY);
  return (
    <svg className="rv-crop" viewBox={`${x0} ${y0} ${x1 - x0} ${y1 - y0}`} preserveAspectRatio="xMidYMid meet" role="img"
         aria-label="The scan around this value">
      <image href={`/api/v1/documents/${docId}/image`} x={0} y={0} width={data.w} height={data.h} />
      {cells.map((c) => (
        <polygon key={c.id} points={c.polygon.map((p) => p.join(",")).join(" ")} className="rq-cell" strokeWidth={wide ? 6 : 4} />
      ))}
    </svg>
  );
}
