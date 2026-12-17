import { useEffect, useState } from "react";
import { ApiError, api } from "../../api/client";
import { Sheet } from "./review";

/** One job as the job data CSV has it (GET /job-data/jobs/{job_no}). */
export interface Job {
  job_no: string; customer_id: string | null; customer_name: string | null; priority_customer: boolean | null;
  billing_terms: string | null; part_no: string | null; rev: string | null; description: string | null;
  qty_ordered: number | null; quote_no: string | null; date_opened: string | null; due_date: string | null;
  billing_type: string | null; status: string | null; salesperson: string | null;
  operations: { op_seq: number; op_description: string | null; work_center: string | null; est_hours: number | null;
    rate_per_hour: number | null }[];
  time_scans: { scan_id: string; op_seq: number; scan_date: string | null; operator: string | null; hours: number | null;
    qty_good: number | null; qty_scrap: number | null; source: string | null }[];
}

// one request per job per page visit; the snapshot does not change while reviewing
const jobCache = new Map<string, Promise<Job | null>>();
function fetchJob(jobNo: string): Promise<Job | null> {
  if (!jobCache.has(jobNo)) {
    jobCache.set(jobNo, api.get<Job>(`/job-data/jobs/${encodeURIComponent(jobNo)}`).then((r) => r.data)
      .catch((e) => {
        if (e instanceof ApiError && e.status === 404) return null;
        jobCache.delete(jobNo);
        throw e;
      }));
  }
  return jobCache.get(jobNo)!;
}

export function useJob(jobNo: string | null) {
  const [job, setJob] = useState<Job | null | undefined>(undefined);  // undefined = loading, null = not in the data
  useEffect(() => {
    setJob(undefined);
    if (!jobNo) return setJob(null);
    let live = true;
    fetchJob(jobNo).then((j) => live && setJob(j)).catch(() => live && setJob(null));
    return () => {
      live = false;
    };
  }, [jobNo]);
  return job;
}

const h = (v: number | null | undefined) => (v == null ? "—" : `${v} h`);
const money = (v: number | null | undefined) => (v == null ? "—" : v.toLocaleString(undefined, { style: "currency", currency: "USD" }));
const day = (iso: string | null) => (iso ? new Date(`${iso}T00:00:00`).toLocaleDateString(undefined, { day: "numeric", month: "short", year: "numeric" }) : "—");

/** One line for the decision panel: what the job data has for this operation. */
export function OpSummary({ jobNo, opSeq }: { jobNo: string | null; opSeq: number | null }) {
  const job = useJob(jobNo);
  if (!jobNo || opSeq == null || job === undefined) return null;
  if (job === null) return <p className="rv-opline muted">Job {jobNo} is not in the job data.</p>;
  const op = job.operations.find((o) => o.op_seq === opSeq);
  const scans = job.time_scans.filter((s) => s.op_seq === opSeq);
  if (!op) return <p className="rv-opline muted">OP {opSeq} is not in job {job.job_no}'s operation list.</p>;
  return (
    <p className="rv-opline">
      <span className="muted">Job data, OP {opSeq}:</span> {op.op_description ?? "—"} · {op.work_center ?? "—"} · est. {h(op.est_hours)}
      {" · "}{scans.length ? scans.map((s) => `${s.scan_date ?? "?"} ${s.operator ?? ""} ${h(s.hours)} ${s.qty_good ?? "?"}/${s.qty_scrap ?? 0}`).join("; ")
        : "no time scan"}
    </p>
  );
}

/**
 * The whole job from the job data, next to what this sheet says per operation.
 * `jobNo`: the job the sheet is reconciled against; `suggested`: a near match when the sheet's number is not in the data.
 */
export function JobDataView({ documentId, jobNo, suggested, highlightOp, issue }: { documentId: string; jobNo: string | null;
  suggested: string | null; highlightOp: number | null; issue?: string | null }) {
  const job = useJob(jobNo);
  const alt = useJob(job === null ? suggested : null);
  const [sheet, setSheet] = useState<Sheet | null>(null);
  useEffect(() => {
    let live = true;
    api.get<Sheet>(`/documents/${documentId}/review`).then((r) => live && setSheet(r.data)).catch(() => undefined);
    return () => {
      live = false;
    };
  }, [documentId]);

  if (job === undefined) return <div className="rv-jd muted">Loading the job data…</div>;
  const shown = job ?? alt ?? null;
  return (
    <div className="rv-jd">
      {job === null && (
        <div className="rv-jd-missing">
          Job <strong>{jobNo ?? "?"}</strong> (the number on the sheet) is not in the job data.
          {alt ? <> Showing the suggested match, job <strong>{alt.job_no}</strong>.</> : suggested ? " Loading the suggested match…" : ""}
        </div>
      )}
      {shown && <JobDetails key={`${shown.job_no}:${highlightOp ?? ""}`} job={shown} lines={sheet?.lines ?? []}
                            highlightOp={highlightOp} matched={!!job} issue={issue ?? null} />}
    </div>
  );
}

export function JobDetails({ job, lines, highlightOp, matched, issue }: { job: Job; lines: Sheet["lines"]; highlightOp: number | null;
  matched: boolean; issue: string | null }) {
  // with an issue selected, show only its operation; the whole job is one click away
  const [showAll, setShowAll] = useState(false);
  const ops = new Map(job.operations.map((o) => [o.op_seq, o]));
  // the job's operations plus any the sheet has that the job data does not (e.g. hand-added rework)
  const seqs = [...new Set([...job.operations.map((o) => o.op_seq), ...(matched ? lines.map((l) => l.op_seq) : [])])]
    .sort((a, b) => a - b);
  const line = (op: number) => (matched ? lines.find((l) => l.op_seq === op) : undefined);
  const scansOf = (op: number) => job.time_scans.filter((s) => s.op_seq === op);
  const totalScan = job.time_scans.reduce((a, s) => a + (s.hours ?? 0), 0);
  const totalEst = job.operations.reduce((a, o) => a + (o.est_hours ?? 0), 0);
  const focused = highlightOp != null && !showAll && seqs.includes(highlightOp);
  const rows = focused ? seqs.filter((s) => s === highlightOp) : seqs;
  return (
    <>
      <dl className="rv-jd-head">
        <div><dt>Job</dt><dd><strong>{job.job_no}</strong> · {job.status ?? "—"}</dd></div>
        <div><dt>Customer</dt><dd>{job.customer_name ?? job.customer_id ?? "—"}
          {job.priority_customer ? <span className="rv-prio">Priority customer</span> : null}</dd></div>
        <div><dt>Part</dt><dd>{job.part_no ?? "—"} rev {job.rev ?? "—"} · {job.description ?? ""}</dd></div>
        <div><dt>Qty ordered</dt><dd>{job.qty_ordered ?? "—"}</dd></div>
        <div><dt>Opened / due</dt><dd>{day(job.date_opened)} → {day(job.due_date)}</dd></div>
        <div><dt>Quote · billing</dt><dd>{job.quote_no ?? "—"} · {job.billing_type ?? "—"}{job.billing_terms ? ` · ${job.billing_terms}` : ""}</dd></div>
        <div><dt>Salesperson</dt><dd>{job.salesperson ?? "—"}</dd></div>
      </dl>
      <div className="rv-jd-focus">
        {focused ? (
          <span>Showing <strong>OP {highlightOp}</strong>{issue ? <>, the operation of the selected issue ({issue})</> : null}.</span>
        ) : highlightOp != null && seqs.includes(highlightOp) ? (
          <span>All {seqs.length} operations of job {job.job_no}; OP {highlightOp} is highlighted.</span>
        ) : (
          <span>All {seqs.length} operations of job {job.job_no}{issue ? <> ({issue} is about the whole job)</> : null}.</span>
        )}
        {highlightOp != null && seqs.includes(highlightOp) && (
          <button className="rv-link inline" onClick={() => setShowAll(!showAll)}>
            {showAll ? `Only OP ${highlightOp}` : `Show all ${seqs.length} operations`}
          </button>
        )}
      </div>
      <div className="table-scroll">
        <table className="rv-jd-ops">
          <thead>
            <tr>
              <th>Op</th><th>Operation</th><th>Work ctr</th><th className="num">Rate</th><th className="num">Est.</th>
              <th>Time scans <span className="muted">date · operator · hours · good/scrap</span></th><th className="num">Scanned</th>
              {matched && <><th className="num">Sheet</th><th>Approved</th></>}
            </tr>
          </thead>
          <tbody>
            {rows.map((seq) => {
              const o = ops.get(seq);
              const scans = scansOf(seq);
              const sum = scans.reduce((a, s) => a + (s.hours ?? 0), 0);
              const l = line(seq);
              const differs = l && scans.length > 0 && Math.abs(l.sheet_hours - sum) > 0.05;
              return (
                <tr key={seq} className={[seq === highlightOp ? "hl" : "", !o ? "missing" : ""].join(" ")}>
                  <td><strong>{seq}</strong></td>
                  <td>{o ? o.op_description ?? "—" : <em>not in job data</em>}</td>
                  <td>{o?.work_center ?? l?.work_center ?? "—"}</td>
                  <td className="num">{money(o?.rate_per_hour)}</td>
                  <td className="num">{h(o?.est_hours)}</td>
                  <td className="rv-jd-scans">
                    {scans.length ? scans.map((s) => (
                      <span key={s.scan_id} className="jd-scan">
                        <span>{s.scan_date ? day(s.scan_date) : "?"}</span><b>{s.operator ?? "?"}</b><span>{h(s.hours)}</span>
                        <span className="muted">{s.qty_good ?? "?"}/{s.qty_scrap ?? 0}</span>
                      </span>
                    )) : <span className="muted">no scan</span>}
                  </td>
                  <td className="num">{scans.length ? h(Math.round(sum * 100) / 100) : "—"}</td>
                  {matched && <>
                    <td className={`num ${differs ? "diff" : ""}`}>{l ? h(l.sheet_hours) : "—"}</td>
                    <td>{l ? <>{h(l.approved_hours)} <span className={`st ${l.status}`}>{l.status}</span></> : "—"}</td>
                  </>}
                </tr>
              );
            })}
          </tbody>
          {!focused && <tfoot>
            <tr>
              <td colSpan={4}>Total</td><td className="num">{h(Math.round(totalEst * 100) / 100)}</td><td />
              <td className="num">{h(Math.round(totalScan * 100) / 100)}</td>
              {matched && <><td className="num">{h(Math.round(lines.reduce((a, l) => a + l.sheet_hours, 0) * 100) / 100)}</td>
                <td>{h(Math.round(lines.reduce((a, l) => a + l.approved_hours, 0) * 100) / 100)}</td></>}
            </tr>
          </tfoot>}
        </table>
      </div>
      <p className="muted rv-jd-note">
        From the job data CSV in use{job.time_scans.length ? `; ${job.time_scans.length} time scan${job.time_scans.length === 1 ? "" : "s"}` : ""}.
        {!matched ? "" : focused ? " Red sheet hours differ from the scans." : " Highlighted: the operation you are deciding. Red sheet hours differ from the scans."}
        {lines[0]?.sheet_approved_by ? ` Sheet approved by ${lines[0].sheet_approved_by}.` : ""}
      </p>
    </>
  );
}
