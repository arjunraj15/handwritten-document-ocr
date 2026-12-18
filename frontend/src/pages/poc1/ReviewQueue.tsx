import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { toast, useToastError } from "../../components/Toast";
import { Link } from "react-router-dom";
import { api } from "../../api/client";
import type { DocumentPage, SheetCells } from "../../api/types";
import { Alert, Count, Empty, Icon, Meter, PageHead, Pill, SearchBox, Seg, Sev, Spinner, Tabs } from "../../components/ui";
import { ACTION_TEXT, CODE_TEXT, Decision, QueueItem, ReviewerPicker, Sheet, errText, fmtTime, useReviewer } from "./review";
import { JobDataView, OpSummary } from "./JobDataView";
import { announceChange } from "./Wizard";

/*
 * Review, one sheet at a time:
 *   sheets (progress)  |  that sheet's exceptions (checklist)  |  the decision for the selected one
 * Buttons show the values they would approve, a comment is one click away (quick chips), the next
 * open item is selected after each decision, and a finished sheet can be approved for billing here.
 * Layout and classes follow pReview / detailPanel in mockup/docreconcile-mockup.html; styles in
 * src/styles/poc1-review.css, scoped to .rvq.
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
  held: number;
}

const isOpen = (i: QueueItem) => i.state === "open";
const fieldText = (f: string) => { const t = f.replace(/_/g, " "); return t.charAt(0).toUpperCase() + t.slice(1); };
const where = (i: QueueItem) => [i.row ? `Row ${i.row}` : "Header", i.op_seq ? `OP ${i.op_seq}` : null, fieldText(i.field)]
  .filter(Boolean).join(" · ");
const jobDataOf = (i: QueueItem) => (i.code.startsWith("JOB_") ? i.suggested_value : i.job_data_value);
const usable = (v: string | null | undefined) => !!v && !v.startsWith("(");
const plural = (n: number, w: string) => `${n} ${w}${n === 1 ? "" : "s"}`;

/**
 * Client-side check of a typed value, mirroring the backend's parsers (routing/record.py parse_hours /
 * parse_int, used by reconcile/review.py NUMERIC), so nothing the backend accepts is refused here.
 * null = nothing typed, "" = looks right, text = what is wrong.
 */
function validateValue(field: string, raw: string): string | null {
  const v = raw.trim();
  if (!v) return null;
  if (field === "hours") {
    const t = v.toLowerCase().replace(/ /g, "");
    const hm = /^(\d{1,2}):(\d{2})$/.exec(t);
    const ok = hm ? Number(hm[2]) < 60 : /^(\d*\.?\d+)(mins?|m)$/.test(t) || /^(\d*\.?\d+)(h|hr|hrs|hours?)?$/.test(t);
    return ok ? "" : "Enter hours as a number, e.g. 2.6";
  }
  if (field === "qty_good" || field === "qty_scrap") {
    return /^\d+$/.test(v.replace(/[, ]/g, "")) ? "" : "Enter a whole number of parts";
  }
  return "";
}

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
  const allSheets = useMemo<SheetGroup[]>(() => {
    const by = new Map<string, SheetGroup>();
    for (const i of items ?? []) {
      const g = by.get(i.document_id) ?? { documentId: i.document_id, file: i.file, job: i.job_no ?? "?",
        priority: false, uploaded: uploaded[i.document_id] ?? null, items: [], open: 0, errors: 0, held: 0 };
      g.items.push(i);
      g.priority ||= i.priority_customer;
      if (i.state === "held") g.held += 1;
      if (isOpen(i)) {
        g.open += 1;
        if (i.severity === "ERROR") g.errors += 1;
      }
      by.set(i.document_id, g);
    }
    return [...by.values()]
      .map((g) => ({ ...g, items: [...g.items].sort((a, b) =>
        (a.row ?? -1) - (b.row ?? -1) || SEV_ORDER[a.severity] - SEV_ORDER[b.severity]) }));
  }, [items, uploaded]);

  const sheets = useMemo<SheetGroup[]>(() => {
    const q = search.trim().toLowerCase();
    return allSheets
      // the sheet being worked on stays listed until the reviewer moves on, so its approval card can show
      .filter((g) => g.documentId === sheetId
        || (view === "todo" ? g.open > 0 : view === "decided" ? g.open === 0 : true))
      .filter((g) => !q || g.file.toLowerCase().includes(q) || g.job.toLowerCase().includes(q))
      .sort((a, b) => (b.errors > 0 ? 1 : 0) - (a.errors > 0 ? 1 : 0) || Number(b.priority) - Number(a.priority)
        || a.job.localeCompare(b.job) || (a.uploaded ?? "").localeCompare(b.uploaded ?? ""));
  }, [allSheets, view, search, sheetId]);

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
  const sheetsTodo = allSheets.filter((s) => s.open > 0).length;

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

  // a new item (picked or auto-advanced to after a decision) starts at the top of the panel, not where the last form ended
  useEffect(() => {
    const el = document.querySelector<HTMLElement>(".rvq .col-detail");
    if (!el) return;
    const header = (document.querySelector(".topnav")?.getBoundingClientRect().height ?? 0)
      + (document.querySelector(".wizard")?.getBoundingClientRect().height ?? 0) + 12;
    const top = el.getBoundingClientRect().top - header;
    if (top < 0) window.scrollBy({ top, behavior: matchMedia("(prefers-reduced-motion: reduce)").matches ? "auto" : "smooth" });
  }, [itemId]);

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

  const summary = items == null ? "Loading…" : totals.open
    ? <><b>{totals.open}</b> to decide on <b>{totals.sheets}</b> sheet{totals.sheets === 1 ? "" : "s"} · {plural(totals.errors, "error")}
      {" · "}{totals.info} information only · {totals.decided} decided</>
    : <>Everything that blocks billing is decided{totals.info ? ` (${plural(totals.info, "information item")} left)` : ""}.{" "}
      <Link className="ulink" to="/poc1/billing">Go to billing →</Link></>;

  return (
    <section className="rvq">
      <PageHead title="Review" sub={summary}
                actions={<><ReviewerPicker {...reviewer} label="Reviewing as" /><ExportMenu /></>} />

      {!reviewer.name && (
        <Alert tone="warn">Choose your name (Reviewing as, top right) to start deciding. Every decision is recorded with your
          name, the time and your comment.</Alert>
      )}

      <div className="review-bar">
        <Seg<View> value={view} onChange={setView}
                   items={[{ key: "todo", label: "To do", n: sheetsTodo }, { key: "decided", label: "Done" }, { key: "all", label: "All" }]} />
        <SearchBox value={search} onChange={setSearch} placeholder="Find a job or file…" />
        <span className="small subtle keys">
          <kbd>↑</kbd><kbd>↓</kbd> items · <kbd>1</kbd>–<kbd>4</kbd> choose · <kbd>Ctrl</kbd>+<kbd>Enter</kbd> confirm
        </span>
      </div>

      <div className="review-grid">
        <SheetList sheets={sheets} selected={sheetId} loading={items == null} view={view}
                   onPick={(id) => { setSheetId(id); setItemId(null); }} />
        {sheet ? (
          <>
            <ItemList sheet={sheet} selected={itemId} onPick={setItemId} reviewer={reviewer.name} onDone={decided} />
            <section className="panel flush col-detail">
              <div className="panel-head detail-tabs">
                <Tabs<"decide" | "job"> label="Decision or job data" value={tab} onChange={setTab}
                                        items={[{ key: "decide", label: item ? "Decide" : "Sheet" }, { key: "job", label: "Job data" }]} />
              </div>
              <div className="panel-body">
                {tab === "job" ? (
                  <JobDataView documentId={sheet.documentId} jobNo={jobNo} highlightOp={item?.op_seq ?? null}
                               issue={item ? `${CODE_TEXT[item.code] ?? item.code} · ${where(item)}` : null}
                               suggested={notFound && notFound.state === "open" ? notFound.suggested_value : null} />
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
            </section>
          </>
        ) : (
          <>
            <section className="panel flush col-items"><Empty>{items == null ? "Loading…" : "Nothing to show here."}</Empty></section>
            <section className="panel flush col-detail"><Empty>{items == null ? "Loading…" : "Nothing to show here."}</Empty></section>
          </>
        )}
      </div>
    </section>
  );
}

// -------------------------------------------------------------------------------------------
// Export ▾ (menu popover)
// -------------------------------------------------------------------------------------------
function ExportMenu() {
  const [open, setOpen] = useState(false);
  const ref = useRef<HTMLDivElement>(null);
  useEffect(() => {
    if (!open) return;
    const onDown = (e: MouseEvent) => { if (!ref.current?.contains(e.target as Node)) setOpen(false); };
    const onKey = (e: KeyboardEvent) => { if (e.key === "Escape") setOpen(false); };
    document.addEventListener("mousedown", onDown);
    document.addEventListener("keydown", onKey);
    return () => {
      document.removeEventListener("mousedown", onDown);
      document.removeEventListener("keydown", onKey);
    };
  }, [open]);
  return (
    <div className="menu" ref={ref}>
      <button type="button" className="btn" aria-haspopup="menu" aria-expanded={open} onClick={() => setOpen(!open)}>
        <Icon name="download" size={14} /> Export ▾
      </button>
      {open && (
        <div className="menu-pop" role="menu">
          <a role="menuitem" href="/api/v1/review/exceptions.csv" download onClick={() => setOpen(false)}>
            <Icon name="download" size={14} /> Exceptions + decisions (CSV)</a>
          <a role="menuitem" href="/api/v1/review/report.xlsx" download onClick={() => setOpen(false)}>
            <Icon name="download" size={14} /> Excel report</a>
        </div>
      )}
    </div>
  );
}

// -------------------------------------------------------------------------------------------
// Sheets
// -------------------------------------------------------------------------------------------
function SheetList({ sheets, selected, onPick, view, loading }: { sheets: SheetGroup[]; selected: string | null;
  onPick: (id: string) => void; view: View; loading: boolean }) {
  const files = new Map<string, number>();
  sheets.forEach((s) => files.set(s.file, (files.get(s.file) ?? 0) + 1));
  return (
    <nav className="panel flush col-sheets" aria-label="Sheets">
      <div className="panel-head"><h3>Sheets <Count n={sheets.length} /></h3></div>
      <div className="col-scroll">
        {sheets.map((s) => {
          const done = s.items.length - s.open;
          return (
            <button key={s.documentId} type="button" className={`sheetbtn ${s.documentId === selected ? "sel" : ""}`}
                    aria-current={s.documentId === selected} onClick={() => onPick(s.documentId)}>
              <span className="top">
                <b>Job {s.job}</b>
                {s.open === 0 ? <span className="opencount done" title="All decided">✓</span>
                  : <span className={`opencount ${s.errors ? "err" : ""}`} title={`${s.open} to decide`}>{s.open}</span>}
              </span>
              <span className="small muted file">
                {s.file}{(files.get(s.file) ?? 0) > 1 && s.uploaded ? ` · ${fmtTime(s.uploaded)}` : ""}
              </span>
              {s.priority && <span className="pills"><Pill tone="blue">Priority customer</Pill></span>}
              {s.held > 0 && <span className="pills"><Pill tone="amber">{s.held} on hold</Pill></span>}
              {s.items.length > 0 && <Meter value={(done / s.items.length) * 100} label={`${done} of ${s.items.length} decided`} />}
            </button>
          );
        })}
        {!sheets.length && <Empty>{loading ? "Loading…" : view === "todo" ? "No sheets waiting. 🎉" : "No sheets."}</Empty>}
      </div>
    </nav>
  );
}

// -------------------------------------------------------------------------------------------
// The selected sheet's exceptions
// -------------------------------------------------------------------------------------------
function ItemList({ sheet, selected, onPick, reviewer, onDone }: { sheet: SheetGroup; selected: string | null;
  onPick: (id: string) => void; reviewer: string; onDone: () => void }) {
  const ref = useRef<HTMLDivElement>(null);
  useEffect(() => {
    // keep the selected row visible inside the list only (scrollIntoView would also scroll the page)
    const box = ref.current, row = box?.querySelector<HTMLElement>(".sel");
    if (box && row) {
      const top = row.getBoundingClientRect().top - box.getBoundingClientRect().top + box.scrollTop, bottom = top + row.offsetHeight;
      if (top < box.scrollTop) box.scrollTop = top;
      else if (bottom > box.scrollTop + box.clientHeight) box.scrollTop = bottom - box.clientHeight;
    }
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
    toast.success(`${plural(openInfo.length, "information item")} accepted`);
    onDone();
  };
  const done = sheet.items.length - sheet.open;
  return (
    <section className="panel flush col-items" aria-label={`Job ${sheet.job} items`}>
      <div className="panel-head">
        <h3>Job {sheet.job} · {done} of {sheet.items.length} decided</h3>
        <Link to="/poc1/documents" className="ulink small">Open sheet</Link>
      </div>
      <div className="col-scroll" ref={ref}>
        {sheet.items.map((i) => (
          <button key={i.id} type="button" className={`itembtn ${i.id === selected ? "sel" : ""}`} aria-current={i.id === selected}
                  onClick={() => onPick(i.id)}>
            <span className="top">
              <span className="item-title">
                <span className={`mark ${i.state}`} aria-label={i.state} role="img">
                  {i.state === "open" ? "" : i.state === "held" ? "Ⅱ" : "✓"}
                </span>
                {CODE_TEXT[i.code] ?? i.code}
              </span>
              <Sev s={i.severity} />
            </span>
            <span className="item-loc">{where(i)}</span>
          </button>
        ))}
        {!sheet.items.length && <Empty>No differences to decide.</Empty>}
      </div>
      {openInfo.length > 0 && (
        <div className="panel-body bulk">
          <button type="button" className="btn" disabled={busy || !reviewer} onClick={acceptInfo}
                  title="Unit conversions and other information-only items, accepted as read, under your name">
            {busy ? <><Spinner /> Saving…</> : `Accept ${plural(openInfo.length, "information item")}`}
          </button>
        </div>
      )}
    </section>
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
  const [tried, setTried] = useState(false);
  const [, setError] = useToastError();
  const [history, setHistory] = useState<Decision[]>([]);
  const [wide, setWide] = useState(false);
  const commentRef = useRef<HTMLTextAreaElement>(null);
  const valueRef = useRef<HTMLInputElement>(null);
  useEffect(() => {
    api.get<Decision[]>(`/exceptions/${item.id}/history`).then((r) => setHistory(r.data)).catch(() => undefined);
  }, [item.id]);

  const sheetVal = item.sheet_value;
  const jobVal = jobDataOf(item);
  const canSheet = item.code !== "JOB_NOT_FOUND" && usable(sheetVal) && sheetVal !== "(blank)" && sheetVal !== "(row empty)";
  const canJob = usable(jobVal);
  const [choice, setChoice] = useState<Choice | null>(null);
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
  const vErr = choice === "correct" ? validateValue(item.field, value) : null;
  const missing: [string, string] | null = !reviewer ? ["name", "Choose your name first (Reviewing as, top right)."]
    : !choice ? ["choice", "Choose what to do above."]
      : choice === "correct" && !value.trim() ? ["value", "Enter the value."]
        : choice === "correct" && vErr ? ["value", vErr]
          : !comment.trim() ? ["reason", "Add the reason."] : null;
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
  const focusMissing = (what: string) => setTimeout(() => {
    if (what === "value") valueRef.current?.focus();
    else if (what === "reason") commentRef.current?.focus();
    else if (what === "name") document.querySelector<HTMLSelectElement>(".rvq .page-head select")?.focus();
    else document.querySelector<HTMLInputElement>(".rvq .choices input:not(:disabled)")?.focus();
  }, 0);

  const send = async (action: string) => {
    setError(null);
    if (!reviewer) return setError("Choose your name first (Reviewing as, top right).");
    if (!comment.trim()) {
      setTried(true);
      commentRef.current?.focus();
      return action === "reopen" ? undefined : setError("Add the reason.");
    }
    setBusy(action);
    try {
      await api.post(`/exceptions/${item.id}/decision`, { reviewer, action, comment, value: action === "correct" ? value : null });
      const text = ({ accept_sheet: "Kept the sheet value", accept_job_data: "Used the job data value", correct: "Value corrected",
        hold: "Put on hold", reopen: "Reopened" } as Record<string, string>)[action] ?? "Decision saved";
      if (action === "hold" || action === "reopen") toast.info(text);
      else toast.success(text);
      onDone();
    } catch (e) {
      setError(errText(e, "Could not save the decision"));
    } finally {
      setBusy(null);
    }
  };
  const confirm = () => {
    if (busy) return;
    if (missing) {
      setTried(true);
      focusMissing(missing[0]);
      return;
    }
    if (choice) send(choice);
  };

  // 1–4 pick an option and Ctrl/Cmd+Enter confirms, from anywhere on the page (digits not while typing)
  const keyRef = useRef<(e: KeyboardEvent) => void>(() => undefined);
  keyRef.current = (e: KeyboardEvent) => {
    if (item.state !== "open" || busy) return;
    const t = e.target as HTMLElement;
    if (e.key === "Enter" && (e.ctrlKey || e.metaKey)) {
      if (t.closest(".reopen")) return;
      e.preventDefault();
      confirm();
      return;
    }
    if (e.ctrlKey || e.metaKey || e.altKey || ["INPUT", "TEXTAREA", "SELECT"].includes(t.tagName) || t.isContentEditable) return;
    const n = Number(e.key);
    const o = n >= 1 && n <= options.length ? options[n - 1] : null;
    if (o && !o.disabledWhy) {
      e.preventDefault();
      pick(o.action);
    }
  };
  useEffect(() => {
    const on = (e: KeyboardEvent) => keyRef.current(e);
    window.addEventListener("keydown", on);
    return () => window.removeEventListener("keydown", on);
  }, []);

  const diff = !!jobVal && sheetVal !== jobVal;
  const need = tried && missing ? missing[0] : null;
  const showJob = <button type="button" className="ulink small" onClick={onShowJob}>See the whole job →</button>;

  return (
    <article className="decision">
      <div className="row">
        <Sev s={item.severity} />
        <h3>{CODE_TEXT[item.code] ?? item.code}</h3>
        <span className="small muted">{where(item)}</span>
      </div>
      <p className="msg">{item.message}</p>

      <div className="evidence">
      <div className="crop">
        <CellCrop docId={item.document_id} cellIds={item.cell_ids} wide={wide} />
        <button type="button" className="ulink small" onClick={() => setWide(!wide)}>{wide ? "Show less" : "Show more of the sheet"}</button>
      </div>

      <div className="compare">
        <div className={diff ? "diff" : ""}><span className="cap">On the sheet</span><div className="v">{sheetVal || "—"}</div></div>
        <div><span className="cap">In the job data</span><div className="v">{jobVal || "—"}</div></div>
      </div>
      </div>
      {item.code === "JOB_NOT_FOUND"
        ? <p className="small muted opline">Job {item.job_no ?? "?"} is not in the job data. {showJob}</p>
        : <OpSummary jobNo={jobNo} opSeq={item.op_seq} action={showJob} />}

      {item.state === "open" ? (
        <>
          <fieldset>
            <legend>1. What should be billed?</legend>
            <div className={`choices ${need === "choice" ? "need" : ""}`} role="radiogroup" aria-label="Decision">
              {options.map((o, n) => {
                const disabled = !!o.disabledWhy || !!busy;
                const on = choice === o.action;
                return (
                  <label key={o.action} className={`choice ${on ? "on" : ""} ${o.action === "hold" ? "hold" : ""} ${o.disabledWhy ? "dis" : ""}`}
                         title={o.disabledWhy ?? undefined}>
                    <input type="radio" name={`decision-${item.id}`} value={o.action} checked={on} disabled={disabled}
                           onChange={() => pick(o.action)} />
                    <span className="t">{o.title}</span>
                    {!o.disabledWhy && <kbd className="key" aria-hidden>{n + 1}</kbd>}
                    {o.value != null && <span className="val">{o.value}</span>}
                    {o.action === "correct" && on && (
                      <>
                        <input ref={valueRef} className={`input ${(need === "value") || vErr ? "invalid" : vErr === "" ? "valid" : ""}`}
                               value={value} maxLength={80} placeholder="e.g. 2.6" aria-label="Corrected value" aria-invalid={!!vErr}
                               onChange={(e) => setValue(e.target.value)} />
                        {vErr ? <span className="field-msg err">{vErr}</span>
                          : vErr === "" ? <span className="field-msg ok">✓ Looks right</span> : null}
                      </>
                    )}
                    <span className="help">{o.disabledWhy ?? o.help}</span>
                  </label>
                );
              })}
            </div>
          </fieldset>

          <fieldset>
            <legend>2. Reason (required, saved in the audit log)</legend>
            <textarea ref={commentRef} maxLength={1000} value={comment} className={`textarea ${need === "reason" ? "invalid" : ""}`}
                      onChange={(e) => setComment(e.target.value)} aria-label="Reason" aria-invalid={need === "reason"}
                      placeholder="e.g. Checked against the scan: the operator wrote 0" rows={2} />
            <div className="chips" aria-label="Suggested reasons">
              <span className="small muted">Suggestions:</span>
              {(choice ? REASONS[choice] : GENERIC_REASONS).map((t) => (
                <button key={t} type="button" className={`chip ${comment.trim() === t ? "on" : ""}`}
                        onClick={() => { setComment(t); commentRef.current?.focus(); }}>{t}</button>
              ))}
            </div>
          </fieldset>

          <div className="confirm-row">
            <span className={`msg ${need ? "need" : ""}`} aria-live="polite">
              {missing ? `${tried ? "⚠ " : ""}${missing[1]}` : <>Recorded as <b>{reviewer}</b>, {where(item)}</>}
            </span>
            <button type="button" className="btn" disabled={!!busy}
                    onClick={() => { setChoice(null); setComment(""); setValue(item.suggested_value ?? ""); setTried(false); }}>Clear</button>
            <button type="button" className={`btn ${choice === "hold" ? "danger" : "primary"} ${missing ? "soft" : ""}`}
                    disabled={!!busy} onClick={confirm} aria-label={busy ? "Saving" : confirmLabel}
                    title="Ctrl+Enter also confirms">
              {busy ? <><Spinner /> Saving…</> : confirmLabel}
            </button>
          </div>
        </>
      ) : (
        <div className="decided">
          <div className="row">
            <Pill tone={item.state === "held" ? "amber" : "green"}>{item.state}</Pill>
            {item.decision && <b>{ACTION_TEXT[item.decision.action] ?? item.decision.action}
              {item.decision.new_value && item.decision.action !== "hold" ? `: ${item.decision.new_value}` : ""}</b>}
          </div>
          {item.decision && (
            <p className="small muted by">
              by <b>{item.decision.reviewer}</b>, {fmtTime(item.decision.decided_at)}
              {item.decision.comment ? <> · <i>{item.decision.comment}</i></> : null}
            </p>
          )}
          <div className="reopen">
            <textarea ref={commentRef} maxLength={1000} value={comment} onChange={(e) => setComment(e.target.value)}
                      className={`textarea ${tried && !comment.trim() ? "invalid" : ""}`} aria-invalid={tried && !comment.trim()}
                      placeholder="Reason to reopen (required)" aria-label="Reason to reopen" />
            {tried && !comment.trim() && <p className="field-msg err">Add the reason for reopening.</p>}
            <div className="row">
              <button type="button" className="btn" disabled={!!busy} onClick={() => send("reopen")}>
                {busy ? <><Spinner /> Saving…</> : "Reopen"}
              </button>
            </div>
          </div>
        </div>
      )}

      {history.length > 0 && (
        <details className="hist">
          <summary>History ({history.length})</summary>
          <ul>
            {history.map((h) => (
              <li key={h.id}>
                {fmtTime(h.decided_at)} · {h.reviewer} · {ACTION_TEXT[h.action] ?? h.action}
                {h.new_value != null ? ` (${h.old_value || "—"} → ${h.new_value})` : ""} · {h.comment}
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
  if (sheet.open > 0) return <Empty>Pick an item on the left.</Empty>;
  return (
    <div className="unit-done">
      <h3 className="done-title">✓ Every item on job {sheet.job} is decided</h3>
      {state && (
        <p className="muted">
          {plural(state.lines.length, "billing line")} · {state.held} on hold ·{" "}
          <b className="fg">{amount.toLocaleString(undefined, { style: "currency", currency: "USD" })}</b>
        </p>
      )}
      {state && (
        <div className="approve">
          {state.approved_by ? (
            <><Pill tone="green">Approved for billing</Pill> <span className="small muted">by {state.approved_by}, {fmtTime(state.approved_at)}</span></>
          ) : state.held > 0 ? (
            <Alert tone="warn">Items on hold keep this sheet out of billing until they are decided.</Alert>
          ) : (
            <div className="row">
              <input className="input note" value={note} onChange={(e) => setNote(e.target.value)} placeholder="Approval note (optional)"
                     maxLength={1000} aria-label="Approval note (optional)" />
              <button type="button" className="btn primary" disabled={busy || !reviewer || !state.can_approve} onClick={approve}>
                {busy ? <><Spinner /> Saving…</> : "Approve for billing"}
              </button>
            </div>
          )}
        </div>
      )}
      <div className="row next">
        <button type="button" className="btn" onClick={onNext}>Next sheet →</button>
        <Link className="ulink" to="/poc1/billing">See billing</Link>
      </div>
    </div>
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
  if (!data) return <div className={`scan-crop placeholder ${wide ? "wide" : ""}`} />;
  const cells = data.cells.cells.filter((c) => cellIds.includes(c.id));
  const pts = (cells.length ? cells : data.cells.cells.filter((c) => c.field === "job_no")).flatMap((c) => c.polygon);
  if (!pts.length) return null;
  const xs = pts.map((p) => p[0]);
  const ys = pts.map((p) => p[1]);
  const padX = wide ? 900 : 380, padY = wide ? 420 : 70;
  const x0 = Math.max(0, Math.min(...xs) - padX), x1 = Math.min(data.w, Math.max(...xs) + padX);
  const y0 = Math.max(0, Math.min(...ys) - padY), y1 = Math.min(data.h, Math.max(...ys) + padY);
  return (
    <svg className={`scan-crop ${wide ? "wide" : ""}`} viewBox={`${x0} ${y0} ${x1 - x0} ${y1 - y0}`} preserveAspectRatio="xMidYMid meet"
         role="img" aria-label="The scan around this value">
      <image href={`/api/v1/documents/${docId}/image`} x={0} y={0} width={data.w} height={data.h} />
      {cells.map((c) => (
        <polygon key={c.id} points={c.polygon.map((p) => p.join(",")).join(" ")} className="rq-cell" strokeWidth={wide ? 6 : 4} />
      ))}
    </svg>
  );
}
