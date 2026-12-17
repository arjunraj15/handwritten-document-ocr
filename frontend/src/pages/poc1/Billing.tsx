import { useCallback, useEffect, useMemo, useState } from "react";
import { toast, useToastError } from "../../components/Toast";
import { Link } from "react-router-dom";
import { api } from "../../api/client";
import { ReviewerPicker, Sheet, errText, fmtTime, money, useReviewer } from "./review";

export default function Billing() {
  const reviewer = useReviewer();
  const [sheets, setSheets] = useState<Sheet[] | null>(null);
  const [, setError] = useToastError();
  const [comments, setComments] = useState<Record<string, string>>({});
  const [busy, setBusy] = useState<string | null>(null);
  const [view, setView] = useState<"pending" | "approved" | "all">("pending");
  const [search, setSearch] = useState("");

  const load = useCallback(() => {
    api.get<Sheet[]>("/billing").then((r) => setSheets(r.data)).catch((e) => setError(errText(e, "Failed to load billing")));
  }, []);
  useEffect(load, [load]);

  const totals = useMemo(() => {
    const t = { lines: 0, billable: 0, amount: 0, billableAmount: 0, review: 0, hold: 0 };
    sheets?.forEach((s) => s.lines.forEach((l) => {
      t.lines += 1;
      t.amount += l.amount ?? 0;
      if (l.billable) { t.billable += 1; t.billableAmount += l.amount ?? 0; }
      if (l.status === "REVIEW") t.review += 1;
      if (l.status === "HOLD") t.hold += 1;
    }));
    return t;
  }, [sheets]);

  const counts = useMemo(() => ({
    approved: sheets?.filter((s) => s.approved_by).length ?? 0,
    pending: sheets?.filter((s) => !s.approved_by).length ?? 0,
    all: sheets?.length ?? 0,
  }), [sheets]);
  const shown = useMemo(() => {
    const q = search.trim().toLowerCase();
    return (sheets ?? []).filter((s) =>
      (view === "all" || (view === "approved") === !!s.approved_by) &&
      (!q || String(s.job ?? "").toLowerCase().includes(q) || s.file.toLowerCase().includes(q)));
  }, [sheets, view, search]);

  const approve = async (s: Sheet) => {
    setError(null);
    if (!reviewer.name) return setError("Choose your name first (Reviewer).");
    setBusy(s.document_id);
    try {
      await api.post(`/documents/${s.document_id}/approve`, { reviewer: reviewer.name, comment: comments[s.document_id] ?? "" });
      toast.success(`Sheet ${s.file} approved for billing`);
      load();
    } catch (e) {
      setError(errText(e, "Could not approve"));
    } finally {
      setBusy(null);
    }
  };

  return (
    <section>
      <div className="section-head">
        <h2>Billing summary</h2>
        <a className="export" href="/api/v1/billing.csv" download>Billing (CSV)</a>
        <a className="export" href="/api/v1/review/report.xlsx" download>Excel report</a>
      </div>
      <p className="muted">
        One line per job and operation: hours on the sheet, hours in the job data's time scans, and the hours approved
        after review, at the rate card's rate. A line is billable only when it is READY and a named reviewer has approved
        the sheet.
      </p>
      <div className="rq-bar">
        <ReviewerPicker {...reviewer} />
        {sheets && (
          <span className="muted">
            {sheets.length} sheets · {totals.lines} lines · {totals.review} to review · {totals.hold} on hold ·
            billable {totals.billable} lines, {money(totals.billableAmount)} of {money(totals.amount)}
          </span>
        )}
      </div>

      <div className="rv-tools">
        <div className="seg" role="tablist" aria-label="Show">
          {([["pending", `Pending (${counts.pending})`], ["approved", `Approved (${counts.approved})`], ["all", `All (${counts.all})`]] as const).map(([v, label]) => (
            <button key={v} role="tab" aria-selected={view === v} className={view === v ? "on" : ""} onClick={() => setView(v)}>{label}</button>
          ))}
        </div>
        <input type="search" value={search} onChange={(e) => setSearch(e.target.value)} placeholder="Find a job or file…"
               aria-label="Find a job or file" />
      </div>

      {shown.map((s) => (
        <div key={s.document_id} className="bill-sheet">
          <div className="bill-head">
            <strong>Job {s.job}</strong>
            <span className="muted">{s.file}</span>
            {s.open > 0 && <Link to="/poc1/review" className="badge processing">{s.open} to review</Link>}
            {s.held > 0 && <span className="badge failed">{s.held} on hold</span>}
            {s.approved_by ? (
              <span className="badge completed">Approved by {s.approved_by}, {fmtTime(s.approved_at)}</span>
            ) : (
              <span className="bill-approve">
                <input placeholder="Approval note (optional)" value={comments[s.document_id] ?? ""} maxLength={1000}
                       onChange={(e) => setComments({ ...comments, [s.document_id]: e.target.value })} />
                <button disabled={!s.can_approve || busy === s.document_id} onClick={() => approve(s)}
                        title={s.can_approve ? "Release this sheet to billing" : "Decide every exception first"}>
                  Approve for billing
                </button>
              </span>
            )}
          </div>
          <div className="table-scroll">
            <table className="ops bill">
              <thead>
                <tr><th>Op</th><th>Work ctr</th><th>Sheet h</th><th>Job data h</th><th>Approved h</th><th>Rate</th>
                  <th>Amount</th><th>Status</th><th>Exceptions</th></tr>
              </thead>
              <tbody>
                {s.lines.map((l) => (
                  <tr key={l.op_seq} className={l.billable ? "billable" : ""}>
                    <td>{l.op_seq}</td><td>{l.work_center}</td><td>{l.sheet_hours}</td><td>{l.job_data_hours ?? "—"}</td>
                    <td><strong>{l.approved_hours}</strong></td><td>{money(l.rate)}</td><td>{money(l.amount)}</td>
                    <td><span className={`st ${l.status}`}>{l.status}</span></td>
                    <td className="muted">{l.exception_codes.join(", ")}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </div>
      ))}
      {sheets && !sheets.length && <p className="muted">No routing sheets processed yet.</p>}
      {sheets && !!sheets.length && !shown.length && (
        <p className="muted">
          {search.trim() ? `No ${view === "all" ? "" : view + " "}sheets match "${search.trim()}".` : `No ${view} sheets.`}
        </p>
      )}
    </section>
  );
}
