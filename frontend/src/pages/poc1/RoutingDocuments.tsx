import { Fragment, useEffect, useMemo, useState, type ReactNode } from "react";
import { useDocumentsErrorToast } from "../../hooks/useDocumentsErrorToast";
import { ApiError, api } from "../../api/client";
import type { DocumentSummary, EngineId, EngineInfo, EnginesOut, SheetCell, SheetCells } from "../../api/types";
import { Link } from "react-router-dom";
import { useDocumentPolling } from "../../hooks/useDocumentPolling";
import { reprocessDocument, select } from "../../store/documentsSlice";
import { useAppDispatch, useAppSelector } from "../../store";
import { Icon, StatusTag, Tag } from "../../components/ui";

const COLUMNS: [string, string][] = [
  ["op_seq", "OP"], ["operation", "Description"], ["work_center", "Work ctr"], ["date", "Date"],
  ["operator", "Operator"], ["hours", "Hours"], ["qty_good", "Qty good"], ["qty_scrap", "Qty scrap"],
  ["inspector", "Insp."], ["notes", "Notes"],
];
const HEADER: [string, string][] = [
  ["job_no", "Job no."], ["part_no", "Part no."], ["rev", "Rev"], ["customer", "Customer"],
  ["qty_ordered", "Qty ordered"], ["date_started", "Date started"], ["due_date", "Due date"],
  ["supervisor", "Supervisor"], ["date_completed", "Date completed"], ["total_hours", "Total hours"],
];
const FLAG_TEXT: Record<string, string> = {
  struck_through: "crossed out",
  low_contrast: "faint ink",
  smudged: "smudged",
  readings_disagree: "two readings differ",
  low_confidence: "low confidence",
  unread_ink: "writing not read",
  spans_cells: "text crosses a cell border",
  vlm_unclear: "model unsure of a character",
  correction: "value corrected on the sheet",
  vlm_only: "model read a value where no ink was measured",
  vlm_row_mismatch: "row numbering had to be matched by order",
  lookalike_fixed: "a character was changed to fit the field",
  format_fixed: "fitted to the field's format",
  unexpected_format: "does not look like this field's format",
  unparsed: "could not be read as a number or date",
  job_not_found: "job number not in the job data",
  unknown_operator: "initials not on the staff list",
};

interface RecordValue { value: unknown; text: string; needs_review: boolean; flags: string[]; suggestions?: { job_no: string; reason: string }[] }
interface SheetRecord {
  job: Record<string, RecordValue>;
  operations: ({ row: number } & Record<string, RecordValue | number | boolean>)[];
  checks: { code: string; message: string }[];
  job_data: { imported_at: string; job_found: boolean; date_opened: string | null } | null;
}

/** The sheet as a record, checked against the current job data snapshot. */
function useRecord(docId: string | undefined, version: unknown) {
  const [rec, setRec] = useState<SheetRecord | null>(null);
  useEffect(() => {
    setRec(null);
    if (!docId || !version) return;
    let live = true;
    api.get<SheetRecord>(`/documents/${docId}/record`).then((r) => live && setRec(r.data)).catch(() => undefined);
    return () => {
      live = false;
    };
  }, [docId, version]);
  return rec;
}

function JobDataStatus({ rec }: { rec: SheetRecord | null }) {
  if (!rec) return null;
  if (!rec.job_data) {
    return <div className="alert warn">No job data imported yet, so the job number and initials are not checked (POC 1 → Job data).</div>;
  }
  const job = rec.job.job_no;
  const unknown = rec.operations.flatMap((op) =>
    (["operator", "inspector"] as const)
      .map((f) => op[f] as RecordValue | undefined)
      .filter((v): v is RecordValue => !!v && v.flags.includes("unknown_operator"))
      .map((v) => `${v.text} (row ${op.row})`),
  );
  return (
    <div className={`alert ${rec.job_data.job_found && !unknown.length && !rec.checks.length ? "ok" : "warn"}`}>
      <div className="p1d-alert-lines">
        <div>
          {rec.job_data.job_found
            ? <>Job {String(job.value)} found in the job data (opened {rec.job_data.date_opened ?? "?"}).</>
            : <>Job {job.text || "?"} is <b>not in the job data</b>
                {job.suggestions?.length ? <>. Did you mean {job.suggestions.map((s) => `${s.job_no} (${s.reason})`).join(", ")}?</> : "."}</>}
          {" "}Snapshot of {new Date(rec.job_data.imported_at).toLocaleString()}.
        </div>
        {unknown.length > 0 && <div>Initials not on the staff list: {unknown.join(", ")}.</div>}
        {rec.checks.map((c) => <div key={c.code + c.message}>{c.message}</div>)}
      </div>
    </div>
  );
}
// An option = engine + model; "ocr" or "vlm:<model>".
export const keyOf = (e: { id: EngineId; model?: string | null }) => (e.id === "vlm" ? `vlm:${e.model ?? ""}` : "ocr");
export const shortModel = (model?: string | null) => {
  const size = model?.split(":")[1]?.split("-")[0];
  return size ? `VLM ${size.toUpperCase()}` : "VLM";
};
export const docLabel = (d: { engine: EngineId; vlm_model?: string | null }) => (d.engine === "vlm" ? shortModel(d.vlm_model) : "OCR");

const describe = (c: SheetCell, engine: EngineId = "ocr") => {
  const parts = c.flags.filter((f) => f !== "blank").map((f) => FLAG_TEXT[f] ?? f);
  const reads = [`${engine === "vlm" ? "VLM" : "page OCR"}: "${c.ocr_text}"`];
  if (c.reread_text !== null) reads.push(`cell re-read: "${c.reread_text}"`);
  return [...parts, ...reads, `confidence ${(c.confidence * 100).toFixed(0)}%`].join(" · ");
};

function useCells(doc: DocumentSummary | undefined) {
  const [data, setData] = useState<SheetCells | null>(null);
  const [error, setError] = useState<string | null>(null);
  const ready = doc?.status === "completed";
  useEffect(() => {
    setData(null);
    setError(null);
    if (!doc || !ready) return;
    let live = true;
    api
      .get<SheetCells>(`/documents/${doc.id}/cells`)
      .then((r) => live && setData(r.data))
      .catch((e) => live && setError(e instanceof ApiError ? e.message : "Failed to load cells"));
    return () => {
      live = false;
    };
  }, [doc?.id, ready]);
  return { data, error };
}

export function useEngines() {
  const [data, setData] = useState<EnginesOut | null>(null);
  useEffect(() => {
    api.get<EnginesOut>("/engines").then((r) => setData(r.data)).catch(() => setData(null));
  }, []);
  return data;
}

export function EngineSwitch({ value, onChange, engines }: { value: string; onChange: (e: EngineInfo) => void; engines: EnginesOut | null }) {
  const list: EngineInfo[] = engines?.engines ?? [{ id: "ocr", model: null, label: "OCR", available: true, detail: "" }];
  return (
    <div className="engine-switch" role="radiogroup" aria-label="Extraction engine">
      <span className="muted">Extraction engine</span>
      {list.map((e) => (
        <button
          key={keyOf(e)}
          role="radio"
          aria-checked={value === keyOf(e)}
          className={value === keyOf(e) ? "on" : ""}
          title={e.available ? e.label : `${e.label}: ${e.detail}`}
          onClick={() => onChange(e)}
        >
          {e.id === "vlm" ? "VLM" : "OCR"}
          {!e.available && <span className="warn"> (offline)</span>}
        </button>
      ))}
    </div>
  );
}

function Value({ cell, active, onPick, engine, num }: { cell?: SheetCell; active: boolean; onPick: (id: string) => void; engine: EngineId; num?: boolean }) {
  if (!cell || cell.blank) return <td className={num ? "num" : undefined}>{cell ? "" : <span className="subtle">–</span>}</td>;
  const cls = [cell.needs_review ? "v-review" : "v-click", active ? "v-sel" : ""].join(" ");
  return (
    <td className={num ? "num" : undefined}>
      <span className={cls} title={describe(cell, engine)} role="button" tabIndex={0} aria-pressed={active}
            onClick={() => onPick(cell.id)}
            onKeyDown={(e) => { if (e.key === "Enter" || e.key === " ") { e.preventDefault(); onPick(cell.id); } }}>
        {cell.flags.includes("struck_through") ? <span className="v-struck">{cell.text}</span> : cell.text || "?"}
      </span>
    </td>
  );
}

/** Smooth expand/collapse: mounts closed, then opens on the next frame so the height transition runs. */
function Accordion({ open, children }: { open: boolean; children: ReactNode }) {
  const [shown, setShown] = useState(false);
  useEffect(() => {
    const id = requestAnimationFrame(() => setShown(open));
    return () => cancelAnimationFrame(id);
  }, [open]);
  return (
    <div className={`acc ${shown ? "open" : ""}`}>
      <div className="acc-clip"><div className="acc-inner">{children}</div></div>
    </div>
  );
}

export default function RoutingDocuments() {
  const dispatch = useAppDispatch();
  const { items, selectedId } = useAppSelector((s) => s.documents);
  useDocumentsErrorToast();
  const [billed, setBilled] = useState<Record<string, boolean>>({});
  const doneCount = items.filter((d) => d.status === "completed").length;
  useEffect(() => {
    api.get<{ document_id: string; approved_by: string | null }[]>("/billing")
      .then((r) => setBilled(Object.fromEntries(r.data.map((s) => [s.document_id, !!s.approved_by]))))
      .catch(() => undefined);
  }, [doneCount]);
  useDocumentPolling();
  const doc = items.find((d) => d.id === selectedId);
  const { data, error: cellsError } = useCells(doc);
  const rec = useRecord(doc?.id, data);
  const [activeId, setActiveId] = useState<string | null>(null);
  const [open, setOpen] = useState(true);
  const toggle = (id: string) => {
    if (id === selectedId) return setOpen((o) => !o);
    setActiveId(null);
    setOpen(true);
    dispatch(select(id));
  };
  const engines = useEngines();
  const docEngine: EngineId = (data?.extraction?.engine ?? doc?.engine ?? "ocr") as EngineId;
  const docKey = doc ? keyOf({ id: doc.engine, model: doc.vlm_model }) : "";
  const rerunOptions = (engines?.engines ?? []).filter((e) => keyOf(e) !== docKey);

  const byKey = useMemo(() => {
    const m = new Map<string, SheetCell>();
    data?.cells.forEach((c) => m.set(`${c.field}:${c.row ?? ""}`, c));
    return m;
  }, [data]);
  const rows = useMemo(() => {
    const filled = new Set(data?.cells.filter((c) => c.section === "table" && !c.blank).map((c) => c.row));
    return Array.from({ length: data?.extraction?.table_rows ?? 0 }, (_, i) => i + 1).filter((r) => filled.has(r));
  }, [data]);
  const active = data?.cells.find((c) => c.id === activeId) ?? null;
  const w = doc?.width ?? 1;
  const h = doc?.height ?? 1;

  const NUM_COLS = new Set(["hours", "qty_good", "qty_scrap"]);
  const anyRouting = items.some((d) => d.document_type === "routing_sheet" && d.status === "completed");

  const panel = (
    <>
      {doc && doc.status !== "completed" && (
        <div className="panel-body">{doc.filename}: {doc.status}{doc.error && ` (${doc.error})`}</div>
      )}
      {cellsError && <div className="panel-body"><div className="alert bad" role="alert">{cellsError}</div></div>}
      {doc && data && data.document_type !== "routing_sheet" && (
        <div className="panel-body">{doc.filename} was not recognised as a routing sheet. Open it in the <Link to="/ocr">OCR Workbench</Link>.</div>
      )}

      {doc && data?.document_type === "routing_sheet" && (
        <div className="p1d-grid">
          <div className="p1d-scan-col">
            <div className="p1d-scan">
              <div className="p1d-stage">
                <img src={`/api/v1/documents/${doc.id}/image`} alt={`Scan of ${doc.filename}`} />
                <svg viewBox={`0 0 ${w} ${h}`} preserveAspectRatio="none" aria-hidden>
                  {active && (
                    <polygon
                      key={active.id}
                      points={(active.ink_polygon ?? active.polygon).map((p) => p.join(",")).join(" ")}
                      className={`cellbox ${active.needs_review ? "review" : ""} active`}
                      strokeWidth={Math.max(w, h) / 350}
                    />
                  )}
                </svg>
              </div>
            </div>
            {active && (
              <div className="alert info p1d-sel-info" aria-live="polite">
                {active.field}{active.row ? ` row ${active.row}` : ""}: {describe(active, docEngine)}
              </div>
            )}
          </div>

          <div className="p1d-detail">
            <div className="row small p1d-actions">
              <span className="muted">
                Read by {docEngine === "vlm" ? data.extraction?.model ?? "VLM" : "OCR"}
                {doc.processing_ms != null && ` in ${(doc.processing_ms / 1000).toFixed(1)} s`}
              </span>
              <span className="spacer" />
              {rerunOptions.length > 0 && <span className="muted">Re-run with</span>}
              {rerunOptions.map((e) => (
                <button
                  key={keyOf(e)}
                  type="button"
                  className="btn sm"
                  disabled={!e.available}
                  title={e.available ? e.label : `${e.label}: ${e.detail}`}
                  onClick={() => dispatch(reprocessDocument({ id: doc.id, engine: e.id, model: e.model }))}
                >
                  {e.id === "vlm" ? shortModel(e.model) : "OCR"}
                </button>
              ))}
              <span className="muted p1d-dl">Download</span>
              <a className="btn sm" href={`/api/v1/documents/${doc.id}/record`} download={`${doc.filename.replace(/\.[^.]+$/, "")}.json`}
                 title="Job, operations and sign-off as typed values, each linked to its cell">JSON</a>
              <a className="btn sm" href={`/api/v1/documents/${doc.id}/record.csv`} download
                 title="One line per operation row">CSV</a>
            </div>
            <JobDataStatus rec={rec} />
            {data.extraction?.warnings.length ? (
              <div className="alert bad">{data.extraction.warnings.join("; ")}</div>
            ) : null}
            <div className="panel flush p1d-sub">
              <div className="panel-head"><h3>Header</h3></div>
              <table className="tbl p1d-header">
                <tbody>
                  {HEADER.map(([f, label]) => (
                    <tr key={f}>
                      <td className="muted">{label}</td>
                      <Value cell={byKey.get(`${f}:`)} active={byKey.get(`${f}:`)?.id === activeId} onPick={setActiveId} engine={docEngine} />
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
            <div className="panel flush p1d-sub">
              <div className="panel-head"><h3>Operations</h3></div>
              <div className="tbl-wrap">
                <table className="tbl">
                  <thead>
                    <tr><th>Row</th>{COLUMNS.map(([f, label]) => <th key={f}>{label}</th>)}</tr>
                  </thead>
                  <tbody>
                    {rows.map((r) => (
                      <tr key={r}>
                        <td className="num">{r}</td>
                        {COLUMNS.map(([f]) => {
                          const c = byKey.get(`${f}:${r}`);
                          return <Value key={f} cell={c} active={c?.id === activeId} onPick={setActiveId} engine={docEngine} num={NUM_COLS.has(f)} />;
                        })}
                      </tr>
                    ))}
                    {!rows.length && <tr><td colSpan={COLUMNS.length + 1} className="empty">No operation rows were read on this sheet.</td></tr>}
                  </tbody>
                </table>
              </div>
            </div>
            <p className="small muted p1d-foot">
              {data.extraction?.review_count ?? 0} of {data.cells.filter((c) => !c.blank).length} filled fields need review
              (amber). Click a value to find it on the scan.
            </p>
          </div>
        </div>
      )}
    </>
  );

  return (
    <section className="p1docs">
      <div className="page-head">
        <h2>Check extracted data</h2>
        {anyRouting && (
          <div className="actions">
            <a className="btn sm" href="/api/v1/documents/records.csv" download title="Every finished routing sheet, one line per operation">
              <Icon name="download" size={14} />Export all to CSV
            </a>
            <a className="btn sm" href="/api/v1/exceptions.csv" download title="Every exception on every sheet against the current job data">
              <Icon name="download" size={14} />Exception report (CSV)
            </a>
          </div>
        )}
      </div>
      <p className="intro">
        Pick a sheet to see what was read, cell by cell, over the scan. Amber cells need review. Re-run a sheet with another engine to compare.
      </p>
      <section className="panel flush">
        <div className="tbl-wrap">
          <table className="tbl p1d-docs">
            <thead>
              <tr><th>Document</th><th>Engine</th><th>Status</th><th>Form</th><th className="right">Fields to review</th><th className="right">Time</th></tr>
            </thead>
            <tbody>
              {items.map((d) => {
                const isOpen = d.id === selectedId && open;
                const done = d.status === "completed";
                return (
                  <Fragment key={d.id}>
                    <tr className={`click ${d.id === selectedId ? "sel" : ""} ${isOpen ? "open" : ""}`} onClick={() => toggle(d.id)}
                        tabIndex={0} aria-expanded={isOpen}
                        onKeyDown={(e) => { if (e.target === e.currentTarget && (e.key === "Enter" || e.key === " ")) { e.preventDefault(); toggle(d.id); } }}>
                      <td><span className="chev" aria-hidden>▶</span><b>{d.filename}</b></td>
                      <td className="muted">{docLabel(d)}</td>
                      <td>
                        {done && d.document_type === "routing_sheet"
                          ? billed[d.id]
                            ? <Tag tone="green">Billed</Tag>
                            : <Tag tone="amber">Under review</Tag>
                          : <StatusTag status={d.status} />}
                      </td>
                      <td className="muted">{done ? (d.document_type === "routing_sheet" ? "Routing sheet" : "Other") : "—"}</td>
                      <td className="right num">{done && d.extraction ? d.extraction.review_count : "—"}</td>
                      <td className="right num muted">{d.processing_ms != null && done ? `${(d.processing_ms / 1000).toFixed(1)} s` : "—"}</td>
                    </tr>
                    {d.id === selectedId && (
                      <tr className="acc-row">
                        <td colSpan={6} className="expand"><Accordion open={open}>{panel}</Accordion></td>
                      </tr>
                    )}
                  </Fragment>
                );
              })}
              {!items.length && (
                <tr><td colSpan={6} className="empty">No sheets yet. Add them in <Link to="/poc1/add">step 1</Link>.</td></tr>
              )}
            </tbody>
          </table>
        </div>
      </section>
    </section>
  );
}
