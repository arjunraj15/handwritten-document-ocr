import { Fragment, useEffect, useMemo, useState, type ReactNode } from "react";
import { useDocumentsErrorToast } from "../../hooks/useDocumentsErrorToast";
import { ApiError, api } from "../../api/client";
import type { DocumentSummary, EngineId, EngineInfo, EnginesOut, SheetCell, SheetCells } from "../../api/types";
import { Link } from "react-router-dom";
import { useDocumentPolling } from "../../hooks/useDocumentPolling";
import { reprocessDocument, select } from "../../store/documentsSlice";
import { useAppDispatch, useAppSelector } from "../../store";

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

interface ExceptionItem {
  id: string; code: string; severity: "ERROR" | "WARN" | "INFO"; row: number | null; op_seq: number | null; field: string;
  sheet_value: string; job_data_value: string; message: string; suggested_value: string | null; cell_ids: string[];
}
interface DocExceptions { reconciled: boolean; reason: string | null; counts: Record<string, number>; items: ExceptionItem[] }

/** Phase 4: what disagrees with the job data, or needs a person, on this sheet. */
function useExceptions(docId: string | undefined, version: unknown) {
  const [ex, setEx] = useState<DocExceptions | null>(null);
  useEffect(() => {
    setEx(null);
    if (!docId || !version) return;
    let live = true;
    api.get<DocExceptions>(`/documents/${docId}/exceptions`).then((r) => live && setEx(r.data)).catch(() => undefined);
    return () => {
      live = false;
    };
  }, [docId, version]);
  return ex;
}

const CODE_TEXT: Record<string, string> = {
  JOB_NOT_FOUND: "Job not found", JOB_REF_UNCLEAR: "Job no. unclear", HOURS_MISMATCH: "Hours mismatch",
  QTY_MISMATCH: "Qty mismatch", IMPLAUSIBLE_HOURS: "Implausible hours", DUPLICATE_ENTRY: "Duplicate entry",
  MULTI_DAY_SPLIT: "Split over days", MISSED_SCAN: "No time scan", MISSING_ON_ROUTING: "Missing on sheet",
  MISSING_IN_JOB_DATA: "Op not in job data", MISSING_VALUE: "Missing value", UNIT_NORMALIZED: "Unit converted",
  AMBIGUOUS_CHARACTER: "Ambiguous character", LOW_CONTRAST_INK: "Faint ink", CORRECTION_ON_SHEET: "Correction on sheet",
  UNCERTAIN_READING: "Uncertain reading",
};

function ExceptionsPanel({ ex, activeId, onPick }: { ex: DocExceptions | null; activeId: string | null; onPick: (id: string) => void }) {
  if (!ex) return null;
  if (!ex.reconciled) return <p className="muted exc-none">Not compared with job data: {ex.reason}.</p>;
  return (
    <div className="exceptions">
      <div className="exc-head">
        <strong>Exceptions</strong>
        {(["ERROR", "WARN", "INFO"] as const).map((s) => (
          <span key={s} className={`sev ${s}`}>{ex.counts[s] ?? 0} {s.toLowerCase()}</span>
        ))}
      </div>
      {ex.items.length === 0 ? (
        <p className="muted">Everything on this sheet matches the job data.</p>
      ) : (
        <ul>
          {ex.items.map((e) => (
            <li key={e.id} className={e.cell_ids.includes(activeId ?? "") ? "active" : ""}
                onClick={() => e.cell_ids[0] && onPick(e.cell_ids[0])} title={e.code}>
              <span className={`sev ${e.severity}`}>{e.severity}</span>
              <span className="exc-where">{e.row ? `Row ${e.row}` : "Header"}{e.op_seq ? ` · OP ${e.op_seq}` : ""}</span>
              <strong>{CODE_TEXT[e.code] ?? e.code}</strong>
              <span className="exc-msg">{e.message}</span>
            </li>
          ))}
        </ul>
      )}
    </div>
  );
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
    return <p className="jd-status muted">No job data imported yet, so the job number and initials are not checked (POC 1 → Job data).</p>;
  }
  const job = rec.job.job_no;
  const unknown = rec.operations.flatMap((op) =>
    (["operator", "inspector"] as const)
      .map((f) => op[f] as RecordValue | undefined)
      .filter((v): v is RecordValue => !!v && v.flags.includes("unknown_operator"))
      .map((v) => `${v.text} (row ${op.row})`),
  );
  return (
    <div className={`jd-status ${rec.job_data.job_found && !unknown.length && !rec.checks.length ? "ok" : "warn"}`}>
      <div>
        {rec.job_data.job_found
          ? <>Job {String(job.value)} found in the job data (opened {rec.job_data.date_opened ?? "?"}).</>
          : <>Job {job.text || "?"} is <strong>not in the job data</strong>
              {job.suggestions?.length ? <>. Did you mean {job.suggestions.map((s) => `${s.job_no} (${s.reason})`).join(", ")}?</> : "."}</>}
        <span className="muted"> Snapshot of {new Date(rec.job_data.imported_at).toLocaleString()}.</span>
      </div>
      {unknown.length > 0 && <div>Initials not on the staff list: {unknown.join(", ")}.</div>}
      {rec.checks.map((c) => <div key={c.code + c.message}>{c.message}</div>)}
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

function Value({ cell, active, onPick, engine }: { cell?: SheetCell; active: boolean; onPick: (id: string) => void; engine: EngineId }) {
  if (!cell || cell.blank) return <td className="cell blank">{cell ? "" : "–"}</td>;
  const cls = ["cell", cell.needs_review ? "review" : "", active ? "active" : ""].join(" ");
  return (
    <td className={cls} title={describe(cell, engine)} onClick={() => onPick(cell.id)}>
      {cell.flags.includes("struck_through") ? <s>{cell.text}</s> : cell.text || "?"}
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
  const ex = useExceptions(doc?.id, data);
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

  const panel = (
    <>
      {doc && doc.status !== "completed" && <p className="muted">{doc.filename}: {doc.status}{doc.error && ` (${doc.error})`}</p>}
      {cellsError && <div className="error">{cellsError}</div>}
      {doc && data && data.document_type !== "routing_sheet" && (
        <p className="muted">{doc.filename} was not recognised as a routing sheet. Open it in the OCR Workbench.</p>
      )}

      {doc && data?.document_type === "routing_sheet" && (
        <div className="viewer">
          <div className="canvas">
            <img src={`/api/v1/documents/${doc.id}/image`} alt={doc.filename} />
            <svg viewBox={`0 0 ${w} ${h}`} preserveAspectRatio="none">
              {data.cells.filter((c) => !c.blank).map((c) => (
                <polygon
                  key={c.id}
                  points={(c.ink_polygon ?? c.polygon).map((p) => p.join(",")).join(" ")}
                  className={`cellbox ${c.needs_review ? "review" : ""} ${c.id === activeId ? "active" : ""}`}
                  strokeWidth={Math.max(w, h) / (c.id === activeId ? 350 : 700)}
                />
              ))}
            </svg>
          </div>

          <div className="extracted">
            <div className="doc-actions">
              <span className="muted">
                Read by {docEngine === "vlm" ? data.extraction?.model ?? "VLM" : "OCR"}
                {doc.processing_ms != null && ` in ${(doc.processing_ms / 1000).toFixed(1)} s`}
              </span>
              <span className="rerun">
                Re-run with
                {rerunOptions.map((e) => (
                  <button
                    key={keyOf(e)}
                    disabled={!e.available}
                    title={e.available ? e.label : `${e.label}: ${e.detail}`}
                    onClick={() => dispatch(reprocessDocument({ id: doc.id, engine: e.id, model: e.model }))}
                  >
                    {e.id === "vlm" ? "VLM" : "OCR"}
                  </button>
                ))}
              </span>
              <span className="exports">
                Download
                <a className="export" href={`/api/v1/documents/${doc.id}/record`} download={`${doc.filename.replace(/\.[^.]+$/, "")}.json`}
                   title="Job, operations and sign-off as typed values, each linked to its cell">JSON</a>
                <a className="export" href={`/api/v1/documents/${doc.id}/record.csv`} download
                   title="One line per operation row">CSV</a>
              </span>
            </div>
            <JobDataStatus rec={rec} />
            <ExceptionsPanel ex={ex} activeId={activeId} onPick={setActiveId} />
            {data.extraction?.warnings.length ? (
              <div className="error">{data.extraction.warnings.join("; ")}</div>
            ) : null}
            <table className="fields">
              <tbody>
                {HEADER.map(([f, label]) => (
                  <tr key={f}>
                    <th>{label}</th>
                    <Value cell={byKey.get(`${f}:`)} active={byKey.get(`${f}:`)?.id === activeId} onPick={setActiveId} engine={docEngine} />
                  </tr>
                ))}
              </tbody>
            </table>
            <div className="table-scroll">
            <table className="ops">
              <thead>
                <tr><th>Row</th>{COLUMNS.map(([f, label]) => <th key={f}>{label}</th>)}</tr>
              </thead>
              <tbody>
                {rows.map((r) => (
                  <tr key={r}>
                    <td className="muted">{r}</td>
                    {COLUMNS.map(([f]) => {
                      const c = byKey.get(`${f}:${r}`);
                      return <Value key={f} cell={c} active={c?.id === activeId} onPick={setActiveId} engine={docEngine} />;
                    })}
                  </tr>
                ))}
              </tbody>
            </table>
            </div>
            <p className="muted">
              {data.extraction?.review_count ?? 0} of {data.cells.filter((c) => !c.blank).length} filled fields need review
              (amber). Click a value to find it on the scan.
            </p>
            {active && <p className="detail">{active.field}{active.row ? ` row ${active.row}` : ""}: {describe(active, docEngine)}</p>}
          </div>
        </div>
      )}
    </>
  );

  return (
    <section>
      <div className="section-head">
        <h2>Check extracted data</h2>
        {items.some((d) => d.document_type === "routing_sheet" && d.status === "completed") && (
          <a className="export" href="/api/v1/documents/records.csv" download title="Every finished routing sheet, one line per operation">
            Export all to CSV
          </a>
        )}
        {items.some((d) => d.document_type === "routing_sheet" && d.status === "completed") && (
          <a className="export" href="/api/v1/exceptions.csv" download title="Every exception on every sheet against the current job data">
            Exception report (CSV)
          </a>
        )}
      </div>
      <p className="muted">
        Pick a sheet to see what was read, cell by cell, over the scan. Amber cells need a person; the exceptions
        panel shows how the sheet compares with the job data. Re-run a sheet with another engine to compare.
      </p>
      <div className="doc-strip single">
        <table>
          <thead>
            <tr><th>Document</th><th>Engine</th><th>Status</th><th>Form</th><th>Fields to review</th><th>Time</th></tr>
          </thead>
          <tbody>
            {items.map((d) => (
              <Fragment key={d.id}>
                <tr className={d.id === selectedId ? "selected" : ""} onClick={() => toggle(d.id)}
                    aria-expanded={d.id === selectedId && open}>
                  <td><span className={`chev ${d.id === selectedId && open ? "open" : ""}`} aria-hidden>▸</span> {d.filename}</td>
                  <td>{docLabel(d)}</td>
                  <td>
                    {d.status === "completed" && d.document_type === "routing_sheet"
                      ? billed[d.id]
                        ? <span className="badge completed">Billed</span>
                        : <span className="badge processing">Under review</span>
                      : <span className={`badge ${d.status}`}>{d.status}</span>}
                  </td>
                  <td>{d.document_type === "routing_sheet" ? "Routing sheet" : d.status === "completed" ? "Other" : ""}</td>
                  <td>{d.extraction ? d.extraction.review_count : ""}</td>
                  <td>{d.processing_ms != null && d.status === "completed" ? `${(d.processing_ms / 1000).toFixed(1)} s` : ""}</td>
                </tr>
                {d.id === selectedId && (
                  <tr className="acc-row">
                    <td colSpan={6}><Accordion open={open}>{panel}</Accordion></td>
                  </tr>
                )}
              </Fragment>
            ))}
            {!items.length && (
              <tr><td colSpan={6} className="muted">No sheets yet. Add them in <Link to="/poc1/add">step 2</Link>.</td></tr>
            )}
          </tbody>
        </table>
      </div>

    </section>
  );
}
