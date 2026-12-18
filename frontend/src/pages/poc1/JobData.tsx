import { FormEvent, useCallback, useEffect, useState } from "react";
import { toast, useToastError } from "../../components/Toast";
import { ApiError, api } from "../../api/client";
import { Count, Empty, PageHead, Pill, SearchBox, Spinner, Tabs, Tag, type Tone } from "../../components/ui";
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
const NOTE_MAX = 500;
const when = (iso: string) => new Date(iso).toLocaleString();
const message = (e: unknown, fallback: string) => (e instanceof ApiError ? e.message : fallback);
const plural = (n: number, word: string) => `${n} ${word}${n === 1 ? "" : "s"}`;

export default function JobData() {
  const [list, setList] = useState<BatchList | null>(null);
  const [selected, setSelected] = useState<Batch | null>(null);
  const [files, setFiles] = useState<FileList | null>(null);
  const [touched, setTouched] = useState(false);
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

  const chosen = files ? Array.from(files) : [];
  const bad = chosen.filter((f) => !/\.csv$/i.test(f.name)).map((f) => f.name);
  const fileError = touched && !chosen.length ? "Choose at least one CSV file."
    : bad.length ? `Only .csv files can be imported: ${bad.join(", ")}` : "";
  const canImport = chosen.length > 0 && !bad.length;

  const submit = async (ev: FormEvent) => {
    ev.preventDefault();
    setTouched(true);
    if (!files?.length || !canImport || busy) return;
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
      setTouched(false);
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
    <section className="jdp">
      <PageHead title="Job data" />
      <p className="intro">
        The job data CSVs the routing sheets are checked against, as imported. Read only: a new export is a new import,
        and the newest complete import is the one in use.
      </p>
      {current ? (
        <p className="row jdp-inuse">
          <span className="src-dot ok" aria-hidden /> In use: import of {when(current.imported_at)}
          {current.note ? ` (${current.note})` : ""} · {current.counts.jobs ?? 0} jobs · {current.counts.job_operations ?? 0} operations
          · {current.counts.time_scans ?? 0} time scans
        </p>
      ) : list ? (
        <p className="row jdp-inuse"><span className="src-dot missing" aria-hidden /> No job data in use yet: import the CSVs on the Imports tab.</p>
      ) : null}

      <Tabs label="Job data" value={tab} onChange={setTab}
        items={TABS.map(([t, label]) => ({ key: t, label: `${label} (${counts[t] ?? 0})` }))} />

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
        <div className="jdp-imports">
          <section className="panel flush">
            <div className="panel-head"><h3>New import</h3></div>
            <div className="panel-body">
              <form className="jdp-form" onSubmit={submit} noValidate>
                <div className="field">
                  <label className="field-label" htmlFor="jd-files">CSV files</label>
                  <input id="jd-files" type="file" accept=".csv,text/csv" multiple className={`jdp-file${fileError ? " invalid" : ""}`}
                    aria-invalid={!!fileError} aria-describedby={fileError ? "jd-ferr" : undefined}
                    onChange={(e) => { setFiles(e.target.files); setTouched(true); }} />
                  {chosen.length > 0 && <span className="small muted">{chosen.map((f) => f.name).join(", ")}</span>}
                  {fileError ? <span className="field-msg err" id="jd-ferr" role="alert">{fileError}</span>
                    : chosen.length ? <span className="field-msg ok">✓ Ready to import</span> : null}
                </div>
                <div className="field">
                  <label className="field-label" htmlFor="jd-note">Note</label>
                  <input id="jd-note" type="text" placeholder="Note (optional), e.g. export of 17 Dec" value={note} maxLength={NOTE_MAX}
                    onChange={(e) => setNote(e.target.value)} />
                  <span className="small subtle">{note.length}/{NOTE_MAX}</span>
                </div>
                <div className="field">
                  <span className="field-label" aria-hidden>&nbsp;</span>
                  <button type="submit" className="btn primary" disabled={busy} aria-disabled={!canImport}
                    title={canImport ? undefined : "Choose the CSV files to import first"}>
                    {busy ? <><Spinner /> Importing…</> : chosen.length ? `Import ${plural(chosen.length, "file")}` : "Import files"}
                  </button>
                </div>
              </form>

              {list && (
                <details className="jdp-needs">
                  <summary className="small b">What each file needs</summary>
                  <table className="tbl">
                    <tbody>
                      {list.tables.map((t) => (
                        <tr key={t.table}>
                          <td className="b nowrap">{t.table}{t.needed ? "" : " (optional)"}</td>
                          <td className="small">
                            <span className="muted">required:</span> <span className="mono">{t.required_columns.join(", ")}</span><br />
                            <span className="muted">all:</span> <span className="mono">{t.columns.join(", ")}</span>
                          </td>
                        </tr>
                      ))}
                    </tbody>
                  </table>
                </details>
              )}
            </div>
          </section>

          <h3 className="jdp-h3">Imports</h3>
          <section className="panel flush">
            <div className="tbl-wrap">
              <table className="tbl">
                <thead>
                  <tr><th>Imported</th><th>Status</th>
                    {TABLE_ORDER.map((t) => <th key={t} className="right">{t.replace(/_/g, " ")}</th>)}
                    <th className="right">Issues</th><th>Note</th></tr>
                </thead>
                <tbody>
                  {list?.items.map((b) => (
                    <tr key={b.id} className={`click${b.id === selected?.id ? " sel" : ""}`} onClick={() => open(b.id)} tabIndex={0}
                        aria-selected={b.id === selected?.id}
                        onKeyDown={(e) => { if (e.key === "Enter" || e.key === " ") { e.preventDefault(); open(b.id); } }}>
                      <td className="nowrap">{when(b.imported_at)}</td>
                      <td className="nowrap">
                        <Tag tone={b.status === "ready" ? "green" : "amber"}>{b.status}</Tag>
                        {b.current && <> <Pill tone="green">in use</Pill></>}
                      </td>
                      {TABLE_ORDER.map((t) => <td key={t} className="right num">{b.counts[t] ?? "–"}</td>)}
                      <td className={`right num${b.issue_count ? " red" : ""}`}>{b.issue_count}</td>
                      <td className="small muted">{b.note || "—"}</td>
                    </tr>
                  ))}
                  {list && !list.items.length && (
                    <tr><td colSpan={TABLE_ORDER.length + 4} className="empty">Nothing imported yet. Choose the CSV files above.</td></tr>
                  )}
                </tbody>
              </table>
            </div>
          </section>

          {selected && (
            <section className="panel flush jdp-detail">
              <div className="panel-head">
                <h3>Import of {when(selected.imported_at)}</h3>
                <button type="button" className="btn sm ghost" onClick={() => setSelected(null)} aria-label="Close import details">✕</button>
              </div>
              <div className="panel-body stack">
                <table className="tbl">
                  <thead><tr><th>File</th><th>Loaded as</th><th className="right">Rows loaded</th><th className="right">Rows skipped</th></tr></thead>
                  <tbody>
                    {selected.files.map((f, i) => (
                      <tr key={i}>
                        <td className="mono">{f.name}</td>
                        <td>{f.table ?? <Tag tone="amber">not loaded</Tag>}</td>
                        <td className="right num">{f.rows}</td>
                        <td className="right num">{f.skipped}</td>
                      </tr>
                    ))}
                  </tbody>
                </table>
                {selected.issues && selected.issues.length > 0 ? (
                  <table className="tbl">
                    <thead><tr><th>File</th><th className="right">Line</th><th>Column</th><th>Problem</th></tr></thead>
                    <tbody>
                      {selected.issues.map((i, k) => (
                        <tr key={k}><td className="mono">{i.file}</td><td className="num">{i.line ?? ""}</td>
                          <td className="mono">{i.column ?? ""}</td><td>{i.message}</td></tr>
                      ))}
                    </tbody>
                  </table>
                ) : (
                  <p className="muted small">No problems found.</p>
                )}
              </div>
            </section>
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
const statusTone = (s: string | null): Tone => {
  const v = (s ?? "").toLowerCase();
  return v.startsWith("complete") || v === "closed" ? "green" : v === "released" || !v ? "gray" : "blue";
};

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
  if (!hasData) return <section className="panel flush"><Empty>No job data in use yet.</Empty></section>;
  const needle = q.trim().toLowerCase();
  const shown = (jobs ?? []).filter((j) => !needle || [j.job_no, j.customer_name, j.customer_id, j.part_no, j.description, j.status]
    .some((v) => (v ?? "").toLowerCase().includes(needle)));
  return (
    <div className="jdp-jobs">
      <div className="jdp-bar">
        <SearchBox id="jd-q" value={q} onChange={setQ} placeholder="Find a job, customer or part…" />
        <span className="small muted">
          {jobs ? `${shown.length} of ${jobs.length} jobs` : <><Spinner /> Loading…</>} · click a job to see its operations and time scans
        </span>
      </div>
      <section className="panel flush">
        <div className="tbl-wrap">
          <table className="tbl">
            <thead>
              <tr><th>Job</th><th>Customer</th><th>Part</th><th className="right">Qty</th><th>Opened → due</th><th>Status</th>
                <th className="right">Ops</th><th className="right">Est. h</th><th className="right">Scans</th>
                <th className="right">Scanned h</th><th className="right">Sheets</th></tr>
            </thead>
            <tbody>
              {shown.map((j) => (
                <JobRowView key={j.job_no} job={j} open={open === j.job_no} onToggle={() => setOpen(open === j.job_no ? null : j.job_no)} />
              ))}
              {jobs && !shown.length && <tr><td colSpan={11} className="empty">No job matches “{q}”.</td></tr>}
            </tbody>
          </table>
        </div>
      </section>
    </div>
  );
}

function JobRowView({ job: j, open, onToggle }: { job: JobRow; open: boolean; onToggle: () => void }) {
  const full = useJob(open ? j.job_no : null);
  const variance = j.est_hours ? (j.scan_hours - j.est_hours) / j.est_hours : null;
  const stats: [string, string | number, boolean][] = [
    ["Operations", j.operations, false],
    ["Estimated", `${j.est_hours} h`, false],
    ["Scanned", `${j.scan_hours} h`, false],
    ["vs estimate", variance == null ? "—" : `${variance > 0 ? "+" : ""}${Math.round(variance * 100)}%`, variance != null && Math.abs(variance) > 0.25],
    ["Sheets received", j.sheets, false],
  ];
  return (
    <>
      <tr className={`click${open ? " open sel" : ""}`} onClick={onToggle} aria-expanded={open} tabIndex={0}
          onKeyDown={(e) => { if (e.key === "Enter" || e.key === " ") { e.preventDefault(); onToggle(); } }}>
        <td className="nowrap"><span className="chev" aria-hidden>▶</span><b>{j.job_no}</b></td>
        <td>{j.customer_name ?? j.customer_id ?? "—"}{j.priority_customer ? <> <Pill tone="blue">Priority</Pill></> : null}</td>
        <td>
          <span className="mono">{j.part_no ?? "—"}</span>{j.rev ? <span className="muted small"> rev {j.rev}</span> : null}
          {j.description && <div className="small muted">{j.description}</div>}
        </td>
        <td className="right num">{j.qty_ordered ?? "—"}</td>
        <td className="nowrap">{day(j.date_opened)} → {day(j.due_date)}</td>
        <td><Tag tone={statusTone(j.status)}>{j.status ?? "—"}</Tag></td>
        <td className="right num">{j.operations}</td>
        <td className="right num">{j.est_hours}</td>
        <td className="right num">{j.time_scans}</td>
        <td className="right num">{j.scan_hours}</td>
        <td className="right">{j.sheets ? <Count n={j.sheets} /> : "—"}</td>
      </tr>
      {open && (
        <tr className="jdp-expand">
          <td colSpan={11} className="expand">
            <div className="panel-body">
              <div className="row jdp-expand-head">
                <div>
                  <span className="cap">Job {j.job_no}</span>
                  <h4>{j.description ?? j.part_no ?? "Job details"}</h4>
                </div>
                <span className="spacer" />
                <div className="row jdp-stats">
                  {stats.map(([label, value, warn]) => (
                    <div key={label}><div className="cap">{label}</div><b className={`num${warn ? " red" : ""}`}>{value}</b></div>
                  ))}
                </div>
                <button type="button" className="btn sm" onClick={onToggle} aria-label={`Close job ${j.job_no}`}>Close</button>
              </div>
              <div className="jdp-ops">
                {full === undefined ? <span className="muted"><Spinner /> Loading…</span>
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
  if (!hasData) return <section className="panel flush"><Empty>No job data in use yet.</Empty></section>;
  const show = (v: unknown) => (v === true ? "Yes" : v === false ? "No" : v == null || v === "" ? "—" : String(v));
  return (
    <section className="panel flush">
      <div className="tbl-wrap">
        <table className="tbl">
          <thead><tr>{cols.map(([, label]) => <th key={label}>{label}</th>)}</tr></thead>
          <tbody>
            {rows?.map((r, i) => <tr key={i}>{cols.map(([k], c) => <td key={k} className={c === 0 ? "mono" : ""}>{show(r[k])}</td>)}</tr>)}
            {rows && !rows.length && <tr><td colSpan={cols.length} className="empty">Nothing in this file.</td></tr>}
            {!rows && <tr><td colSpan={cols.length} className="empty"><Spinner /> Loading…</td></tr>}
          </tbody>
        </table>
      </div>
    </section>
  );
}
