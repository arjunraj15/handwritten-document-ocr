import { FormEvent, useCallback, useEffect, useState } from "react";
import { toast, useToastError } from "../../components/Toast";
import { ApiError, api } from "../../api/client";
import { JobDetails, useJob } from "./JobDataView";

interface BatchFile { name: string; table: string | null; rows: number; skipped: number }
interface Issue { file: string; line: number | null; column: string | null; message: string }
interface Batch {
  id: string;
  imported_at: string;
  status: "ready" | "incomplete";
  counts: Record<string, number>;
  files: BatchFile[];
  issue_count: number;
  current: boolean;
  note: string | null;
  issues?: Issue[];
}
interface TableInfo { table: string; needed: boolean; required_columns: string[]; columns: string[] }
interface BatchList { current_id: string | null; tables: TableInfo[]; items: Batch[] }
const TABLE_ORDER = ["jobs", "job_operations", "time_scans", "operators", "customers", "rate_card"];
const when = (iso: string) => new Date(iso).toLocaleString();
const message = (e: unknown, fallback: string) => (e instanceof ApiError ? e.message : fallback);

export default function JobData() {
  const [list, setList] = useState<BatchList | null>(null);
  const [selected, setSelected] = useState<Batch | null>(null);
  const [files, setFiles] = useState<FileList | null>(null);
  const [note, setNote] = useState("");
  const [busy, setBusy] = useState(false);
  const [, setError] = useToastError();
  const [tab, setTab] = useState<Tab>("jobs");
  const current = list?.items.find((b) => b.current) ?? null;
  useEffect(() => {  // nothing imported yet: start on the Imports tab
    if (list && !list.current_id) setTab("imports");
  }, [list]);

  const refresh = useCallback(() => {
    api.get<BatchList>("/job-data/batches").then((r) => setList(r.data)).catch((e) => setError(message(e, "Failed to load")));
  }, []);
  useEffect(refresh, [refresh]);

  const open = (id: string) =>
    api.get<Batch>(`/job-data/batches/${id}`).then((r) => setSelected(r.data)).catch((e) => setError(message(e, "Failed to load")));

  const submit = async (ev: FormEvent) => {
    ev.preventDefault();
    if (!files?.length) return;
    const form = new FormData();
    Array.from(files).forEach((f) => form.append("files", f));
    if (note.trim()) form.append("note", note.trim());
    setBusy(true);
    setError(null);
    try {
      const r = await api.post<Batch>("/job-data/import", form);
      setSelected(r.data);
      toast.success("Job data imported");
      setFiles(null);
      setNote("");
      (ev.target as HTMLFormElement).reset();
      refresh();
    } catch (e) {
      setError(message(e, "Import failed"));
    } finally {
      setBusy(false);
    }
  };

  const counts: Record<Tab, number | null> = {
    jobs: current?.counts.jobs ?? null, operators: current?.counts.operators ?? null,
    customers: current?.counts.customers ?? null, rates: current?.counts.rate_card ?? null, imports: list?.items.length ?? null,
  };
  return (
    <section>
      <h2>Job data</h2>
      <p className="muted">
        The job data CSVs the routing sheets are checked against, as imported. Read only: a new export is a new import,
        and the newest complete import is the one in use.
      </p>
      {current ? (
        <p className="jd-inuse">
          <span className="src-dot ok" aria-hidden /> In use: import of {when(current.imported_at)}
          {current.note ? ` (${current.note})` : ""} · {current.counts.jobs ?? 0} jobs · {current.counts.job_operations ?? 0} operations
          · {current.counts.time_scans ?? 0} time scans
        </p>
      ) : list ? (
        <p className="jd-inuse missing"><span className="src-dot missing" aria-hidden /> No job data in use yet: import the CSVs on the Imports tab.</p>
      ) : null}

      <div className="rv-tabs jd-tabs" role="tablist" aria-label="Job data">
        {TABS.map(([t, label]) => (
          <button key={t} role="tab" aria-selected={tab === t} className={tab === t ? "on" : ""} onClick={() => setTab(t)}>
            {label}{counts[t] != null ? ` (${counts[t]})` : ""}
          </button>
        ))}
      </div>

      {tab === "jobs" && <JobsTab hasData={!!current} />}
      {tab === "operators" && <SimpleTable path="/job-data/operators" hasData={!!current}
        cols={[["initials", "Initials"], ["name", "Name"], ["department", "Department"],
          ["inspection_stamp", "Inspection stamp"]]} />}
      {tab === "customers" && <SimpleTable path="/job-data/customers" hasData={!!current}
        cols={[["customer_id", "Customer"], ["customer_name", "Name"], ["priority_customer", "Priority"],
          ["billing_terms", "Billing terms"], ["salesperson", "Salesperson"]]} />}
      {tab === "rates" && <SimpleTable path="/job-data/rates" hasData={!!current}
        cols={[["work_center", "Work centre"], ["description", "Description"], ["rate_per_hour_usd", "Rate / hour (USD)"],
          ["effective_from", "Effective from"], ["approved_by", "Approved by"]]} />}
      {tab === "imports" && (
        <div className="jd-imports">
        <form className="jd-upload" onSubmit={submit}>
          <input type="file" accept=".csv,text/csv" multiple onChange={(e) => setFiles(e.target.files)} />
          <input type="text" placeholder="Note (optional), e.g. export of 17 Dec" value={note} maxLength={500}
                 onChange={(e) => setNote(e.target.value)} />
          <button type="submit" disabled={!files?.length || busy}>{busy ? "Importing…" : `Import ${files?.length ?? ""} file${files?.length === 1 ? "" : "s"}`}</button>
        </form>

        {list && (
          <details className="jd-tables">
            <summary>What each file needs</summary>
            <table className="fields">
              <tbody>
                {list.tables.map((t) => (
                  <tr key={t.table}>
                    <th>{t.table}{t.needed ? "" : " (optional)"}</th>
                    <td>required: <code>{t.required_columns.join(", ")}</code><br />
                      <span className="muted">all: {t.columns.join(", ")}</span></td>
                  </tr>
                ))}
              </tbody>
            </table>
          </details>
        )}

        <h3>Imports</h3>
        <div className="table-scroll">
          <table>
            <thead>
              <tr><th>Imported</th><th>Status</th>{TABLE_ORDER.map((t) => <th key={t}>{t.replace("_", " ")}</th>)}<th>Issues</th><th>Note</th></tr>
            </thead>
            <tbody>
              {list?.items.map((b) => (
                <tr key={b.id} className={b.id === selected?.id ? "selected" : ""} onClick={() => open(b.id)}>
                  <td>{when(b.imported_at)}</td>
                  <td>
                    <span className={`badge ${b.status === "ready" ? "completed" : "failed"}`}>{b.status}</span>
                    {b.current && <span className="badge current">in use</span>}
                  </td>
                  {TABLE_ORDER.map((t) => <td key={t}>{b.counts[t] ?? "–"}</td>)}
                  <td>{b.issue_count || ""}</td>
                  <td className="muted">{b.note}</td>
                </tr>
              ))}
              {list && !list.items.length && (
                <tr><td colSpan={TABLE_ORDER.length + 4} className="muted">Nothing imported yet. Choose the CSV files above.</td></tr>
              )}
            </tbody>
          </table>
        </div>

        {selected && (
          <div className="jd-detail">
            <h3>Import of {when(selected.imported_at)}</h3>
            <table className="fields">
              <thead><tr><th>File</th><th>Loaded as</th><th>Rows loaded</th><th>Rows skipped</th></tr></thead>
              <tbody>
                {selected.files.map((f, i) => (
                  <tr key={i}>
                    <td>{f.name}</td>
                    <td>{f.table ?? <span className="warn">not loaded</span>}</td>
                    <td>{f.rows}</td>
                    <td>{f.skipped || ""}</td>
                  </tr>
                ))}
              </tbody>
            </table>
            {selected.issues && selected.issues.length > 0 ? (
              <table className="fields">
                <thead><tr><th>File</th><th>Line</th><th>Column</th><th>Problem</th></tr></thead>
                <tbody>
                  {selected.issues.map((i, k) => (
                    <tr key={k}><td>{i.file}</td><td>{i.line ?? ""}</td><td>{i.column ?? ""}</td><td>{i.message}</td></tr>
                  ))}
                </tbody>
              </table>
            ) : (
              <p className="muted">No problems found.</p>
            )}
          </div>
        )}
        </div>
      )}
    </section>
  );
}

type Tab = "jobs" | "operators" | "customers" | "rates" | "imports";
const TABS: [Tab, string][] = [["jobs", "Jobs"], ["operators", "Operators"], ["customers", "Customers"],
  ["rates", "Rate card"], ["imports", "Imports"]];

interface JobRow {
  job_no: string; customer_id: string | null; customer_name: string | null; priority_customer: boolean | null;
  part_no: string | null; rev: string | null; description: string | null; qty_ordered: number | null;
  date_opened: string | null; due_date: string | null; status: string | null; billing_type: string | null;
  operations: number; est_hours: number; time_scans: number; scan_hours: number; sheets: number;
}

const day = (iso: string | null) => (iso ? new Date(`${iso}T00:00:00`).toLocaleDateString(undefined, { day: "numeric", month: "short" }) : "—");

/** Every job in the data in use; click one to see its operations and time scans. */
function JobsTab({ hasData }: { hasData: boolean }) {
  const [jobs, setJobs] = useState<JobRow[] | null>(null);
  const [q, setQ] = useState("");
  const [open, setOpen] = useState<string | null>(null);
  const [, setError] = useToastError();
  useEffect(() => {
    if (!hasData) return;
    api.get<JobRow[]>("/job-data/jobs").then((r) => setJobs(r.data)).catch((e) => setError(message(e, "Failed to load jobs")));
  }, [hasData]);
  if (!hasData) return <p className="muted">No job data in use yet.</p>;
  const needle = q.trim().toLowerCase();
  const shown = (jobs ?? []).filter((j) => !needle || [j.job_no, j.customer_name, j.customer_id, j.part_no, j.description, j.status]
    .some((v) => (v ?? "").toLowerCase().includes(needle)));
  return (
    <div className="jd-jobs">
      <div className="jd-jobs-bar">
        <input type="search" value={q} onChange={(e) => setQ(e.target.value)} placeholder="Find a job, customer or part…"
               aria-label="Find a job, customer or part" />
        <span className="muted">{jobs ? `${shown.length} of ${jobs.length} jobs` : "Loading…"} · click a job to see its operations and time scans</span>
      </div>
      <div className="jd-table-card table-scroll">
        <table className="jd-jobs-table">
          <thead>
            <tr><th>Job</th><th>Customer</th><th>Part</th><th className="num">Qty</th><th>Opened → due</th><th>Status</th>
              <th className="num">Ops</th><th className="num">Est. h</th><th className="num">Scans</th>
              <th className="num">Scanned h</th><th className="center">Sheets</th></tr>
          </thead>
          <tbody>
            {shown.map((j) => (
              <JobRowView key={j.job_no} job={j} open={open === j.job_no} onToggle={() => setOpen(open === j.job_no ? null : j.job_no)} />
            ))}
            {jobs && !shown.length && <tr><td colSpan={11} className="muted">No job matches “{q}”.</td></tr>}
          </tbody>
        </table>
      </div>
    </div>
  );
}

function JobRowView({ job: j, open, onToggle }: { job: JobRow; open: boolean; onToggle: () => void }) {
  const full = useJob(open ? j.job_no : null);
  const variance = j.est_hours ? (j.scan_hours - j.est_hours) / j.est_hours : null;
  return (
    <>
      <tr className={`jd-job ${open ? "open" : ""}`} onClick={onToggle} aria-expanded={open} tabIndex={0}
          onKeyDown={(e) => { if (e.key === "Enter" || e.key === " ") { e.preventDefault(); onToggle(); } }}>
        <td className="jd-jobno"><span className="jd-chevron" aria-hidden>›</span><strong>{j.job_no}</strong></td>
        <td>{j.customer_name ?? j.customer_id ?? "—"}{j.priority_customer ? <span className="rv-prio">Priority</span> : null}</td>
        <td>{j.part_no ?? "—"}{j.rev ? <span className="muted"> rev {j.rev}</span> : null}<div className="muted small">{j.description}</div></td>
        <td className="num">{j.qty_ordered ?? "—"}</td>
        <td className="nowrap">{day(j.date_opened)} <span className="muted">→</span> {day(j.due_date)}</td>
        <td><span className="jd-status">{j.status ?? "—"}</span></td>
        <td className="num">{j.operations}</td>
        <td className="num">{j.est_hours}</td>
        <td className="num">{j.time_scans}</td>
        <td className="num">{j.scan_hours}</td>
        <td className="center">{j.sheets ? <span className="jd-sheets">{j.sheets}</span> : <span className="muted">—</span>}</td>
      </tr>
      {open && (
        <tr className="jd-job-detail">
          <td colSpan={11}>
            <div className="jd-detail-card">
              <div className="jd-detail-head">
                <div>
                  <span className="jd-detail-kicker">Job {j.job_no}</span>
                  <h4>{j.description ?? j.part_no ?? "Job details"}</h4>
                </div>
                <div className="jd-stats">
                  <div><span>Operations</span><strong>{j.operations}</strong></div>
                  <div><span>Estimated</span><strong>{j.est_hours} h</strong></div>
                  <div><span>Scanned</span><strong>{j.scan_hours} h</strong></div>
                  <div className={variance != null && Math.abs(variance) > 0.25 ? "warn" : ""}>
                    <span>vs estimate</span>
                    <strong>{variance == null ? "—" : `${variance > 0 ? "+" : ""}${Math.round(variance * 100)}%`}</strong>
                  </div>
                  <div><span>Sheets received</span><strong>{j.sheets}</strong></div>
                </div>
                <button className="jd-close" onClick={onToggle} aria-label={`Close job ${j.job_no}`}>Close</button>
              </div>
              <div className="jd-detail-body">
                {full === undefined ? <span className="muted">Loading…</span>
                  : full === null ? <span className="muted">Not found in the data in use.</span>
                    : <JobDetails job={full} lines={[]} highlightOp={null} matched={false} issue={null} />}
              </div>
            </div>
          </td>
        </tr>
      )}
    </>
  );
}

/** A plain read-only table of one job data file (operators, customers, rate card). */
function SimpleTable({ path, cols, hasData }: { path: string; cols: [string, string][]; hasData: boolean }) {
  const [rows, setRows] = useState<Record<string, unknown>[] | null>(null);
  const [, setError] = useToastError();
  useEffect(() => {
    if (!hasData) return;
    api.get<Record<string, unknown>[]>(path).then((r) => setRows(r.data)).catch((e) => setError(message(e, "Failed to load")));
  }, [path, hasData]);
  if (!hasData) return <p className="muted">No job data in use yet.</p>;
  const show = (v: unknown) => (v === true ? "Yes" : v === false ? "No" : v == null || v === "" ? "—" : String(v));
  return (
    <div className="table-scroll">
      <table className="jd-simple">
        <thead><tr>{cols.map(([, label]) => <th key={label}>{label}</th>)}</tr></thead>
        <tbody>
          {rows?.map((r, i) => <tr key={i}>{cols.map(([k]) => <td key={k}>{show(r[k])}</td>)}</tr>)}
          {rows && !rows.length && <tr><td colSpan={cols.length} className="muted">Nothing in this file.</td></tr>}
        </tbody>
      </table>
    </div>
  );
}
