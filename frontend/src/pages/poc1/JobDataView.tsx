import { useEffect, useState, type ReactNode } from "react";
import { ApiError, api } from "../../api/client";
import { Alert, Pill, StatusTag } from "../../components/ui";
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

const num = (v: number | null | undefined) => (v == null ? "—" : String(Math.round(v * 100) / 100));
const h = (v: number | null | undefined) => (v == null ? "—" : `${num(v)} h`);
const money0 = (v: number | null | undefined) =>
  (v == null ? "—" : v.toLocaleString(undefined, { style: "currency", currency: "USD", maximumFractionDigits: 0 }));
const day = (iso: string | null) => (iso ? new Date(`${iso}T00:00:00`).toLocaleDateString(undefined, { day: "numeric", month: "short", year: "numeric" }) : "—");
const shortDay = (iso: string | null) => (iso ? new Date(`${iso}T00:00:00`).toLocaleDateString(undefined, { day: "numeric", month: "short" }) : "?");

/**
 * One line for the decision panel: what the job data has for this operation (or the job, for a
 * job-level issue). `action` (e.g. a "See the whole job →" button) is appended to the line.
 */
/** "2026-12-09" -> "9 Dec" (time-scan dates in the one-line summary). */
const shortDate = (iso: string | null | undefined) => {
  const m = iso ? /^(\d{4})-(\d{2})-(\d{2})/.exec(iso) : null;
  return m ? `${Number(m[3])} ${["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"][Number(m[2]) - 1]}` : (iso ?? "?");
};

export function OpSummary({ jobNo, opSeq, action }: { jobNo: string | null; opSeq: number | null; action?: ReactNode }) {
  const job = useJob(jobNo);
  const wrap = (body: ReactNode) => <p className="small muted opline">{body}{body ? " " : null}{action}</p>;
  if (!jobNo || job === undefined) return action ? wrap(null) : null;
  if (job === null) return wrap(<>Job {jobNo} is not in the job data.</>);
  if (opSeq == null) {
    return wrap(<>Job data, job {job.job_no}: {job.description ?? "—"} · {job.operations.length} operation{job.operations.length === 1 ? "" : "s"}.</>);
  }
  const op = job.operations.find((o) => o.op_seq === opSeq);
  const scans = job.time_scans.filter((s) => s.op_seq === opSeq);
  if (!op) return wrap(<>OP {opSeq} is not in job {job.job_no}'s operation list.</>);
  return wrap(
    <>Job data, OP {opSeq} ({op.op_description ?? "—"} · {op.work_center ?? "—"} · estimate {h(op.est_hours)}):{" "}
      {scans.length ? scans.map((s) => [shortDate(s.scan_date), s.operator ?? "?", h(s.hours),
        `${s.qty_good ?? "?"} good, ${s.qty_scrap ?? 0} scrap`].join(" · ")).join("; ")
        : "no time scan"}</>,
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

  if (job === undefined) return <div className="jdv"><div className="empty">Loading the job data…</div></div>;
  const shown = job ?? alt ?? null;
  return (
    <div className="jdv">
      {job === null && (
        <Alert tone="warn">
          <span>
            Job <b>{jobNo ?? "?"}</b> (the number on the sheet) is not in the job data.
            {alt ? <> Showing the suggested match, job <b>{alt.job_no}</b>.</> : suggested ? " Loading the suggested match…" : ""}
          </span>
        </Alert>
      )}
      {job === null && !alt && !suggested && <div className="empty">Not found in the data in use.</div>}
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
    <div className="jdv">
      <dl className="dl">
        <dt>Job</dt><dd><b>{job.job_no}</b> · {job.status ?? "—"}</dd>
        <dt>Customer</dt><dd>{job.customer_name ?? job.customer_id ?? "—"}
          {job.priority_customer ? <> <Pill tone="blue">Priority customer</Pill></> : null}</dd>
        <dt>Part</dt><dd>{job.part_no ?? "—"} rev {job.rev ?? "—"} · {job.description ?? ""}</dd>
        <dt>Qty ordered</dt><dd>{job.qty_ordered ?? "—"}</dd>
        <dt>Opened / due</dt><dd>{day(job.date_opened)} → {day(job.due_date)}</dd>
        <dt>Quote · billing</dt><dd>{job.quote_no ?? "—"} · {job.billing_type ?? "—"}{job.billing_terms ? ` · ${job.billing_terms}` : ""}</dd>
        <dt>Salesperson</dt><dd>{job.salesperson ?? "—"}</dd>
      </dl>
      <p className="small muted focusline">
        {focused ? (
          <>Showing <b>OP {highlightOp}</b>{issue ? <>, the operation of the selected issue ({issue})</> : null}.</>
        ) : highlightOp != null && seqs.includes(highlightOp) ? (
          <>All {seqs.length} operations of job {job.job_no}; OP {highlightOp} is highlighted.</>
        ) : (
          <>All {seqs.length} operations of job {job.job_no}{issue ? <> ({issue} is about the whole job)</> : null}.</>
        )}
        {highlightOp != null && seqs.includes(highlightOp) && (
          <> <button type="button" className="ulink small" onClick={() => setShowAll(!showAll)}>
            {showAll ? `Only OP ${highlightOp}` : `Show all ${seqs.length} operations`}
          </button></>
        )}
      </p>
      <div className="panel flush ops">
        <div className="tbl-wrap">
          <table className="tbl">
            <thead>
              <tr>
                <th className="right">Op</th><th>Operation</th><th>Work ctr</th><th className="right">Rate</th><th className="right">Est.</th>
                <th>Time scans</th><th className="right">Scanned</th>
                {matched && <><th className="right">Sheet</th><th className="right">Approved</th></>}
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
                  <tr key={seq} className={[seq === highlightOp ? "focus" : "", !o ? "notin" : ""].join(" ").trim() || undefined}>
                    <td className="num right">{seq}</td>
                    <td>{o ? o.op_description ?? "—" : <em>not in job data</em>}</td>
                    <td className="mono">{o?.work_center ?? l?.work_center ?? "—"}</td>
                    <td className="num right">{money0(o?.rate_per_hour)}</td>
                    <td className="num right">{num(o?.est_hours)}</td>
                    <td>
                      {scans.length ? scans.map((s) => (
                        <span key={s.scan_id} className="scanchip">
                          {shortDay(s.scan_date)} · {s.operator ?? "?"} · {h(s.hours)} · {s.qty_good ?? "?"}/{s.qty_scrap ?? 0}
                        </span>
                      )) : <span className="small muted">no scan</span>}
                    </td>
                    <td className="num right">{scans.length ? num(sum) : "—"}</td>
                    {matched && <>
                      <td className={`num right ${differs ? "red" : ""}`}>{l ? num(l.sheet_hours) : "—"}</td>
                      <td className="num right nowrap">{l ? <><b>{num(l.approved_hours)}</b> <StatusTag status={l.status} /></> : "—"}</td>
                    </>}
                  </tr>
                );
              })}
            </tbody>
            {!focused && <tfoot>
              <tr>
                <td colSpan={4}>Total</td><td className="num right">{num(totalEst)}</td><td />
                <td className="num right">{num(totalScan)}</td>
                {matched && <><td className="num right">{num(lines.reduce((a, l) => a + l.sheet_hours, 0))}</td>
                  <td className="num right">{num(lines.reduce((a, l) => a + l.approved_hours, 0))}</td></>}
              </tr>
            </tfoot>}
          </table>
        </div>
      </div>
      <p className="small muted note">
        From the job data CSV in use{job.time_scans.length ? `; ${job.time_scans.length} time scan${job.time_scans.length === 1 ? "" : "s"}` : ""}.
        {!matched ? "" : focused ? " Red sheet hours differ from the scans." : " Highlighted: the operation you are deciding. Red sheet hours differ from the scans."}
        {lines[0]?.sheet_approved_by ? ` Sheet approved by ${lines[0].sheet_approved_by}.` : ""}
      </p>
    </div>
  );
}
