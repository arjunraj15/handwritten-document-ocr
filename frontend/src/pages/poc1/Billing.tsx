import { useCallback, useEffect, useMemo, useState } from "react";
import { toast, useToastError } from "../../components/Toast";
import { Link } from "react-router-dom";
import { api } from "../../api/client";
import { CODE_TEXT, ReviewerPicker, Sheet, errText, fmtTime, money, useReviewer } from "./review";
import { announceChange } from "./Wizard";
import { Count, Empty, ExportLink, Meter, PageHead, Pill, Spinner, StatusTag } from "../../components/ui";

const STATUS_TEXT: Record<string, string> = { READY: "Ready", REVIEW: "Review", HOLD: "On hold" };

/** Why a sheet can't be approved yet, or null when it can. */
function blocker(s: Sheet): { tone: "warn" | "bad"; text: string } | null {
  if (s.duplicate_of) return { tone: "bad", text: `Duplicate of ${s.duplicate_of}` };
  if (s.unpriced?.length) return { tone: "bad", text: `No rate: ${s.unpriced.join(", ")}` };
  if (s.held > 0) return { tone: "bad", text: `${s.held} on hold` };
  if (s.open > 0) return { tone: "warn", text: `${s.open} to review` };
  if (!s.can_approve) return { tone: "warn", text: "Not ready" };
  return null;
}

const plural = (n: number, word: string) => `${n} ${word}${n === 1 ? "" : "s"}`;
const h1 = (v: number | null | undefined) => (v == null || Number.isNaN(+v) ? "—" : (+v).toFixed(1));
const amt = (v: number | null | undefined) => (v == null ? "—" : v.toFixed(2));

/** Step 4: approve each routing sheet for billing; approved lines are listed below, at the rate card's rate. */
export default function Billing() {
  const reviewer = useReviewer();
  const [sheets, setSheets] = useState<Sheet[] | null>(null);
  const [, setError] = useToastError();
  const [notes, setNotes] = useState<Record<string, string>>({});
  const [open, setOpen] = useState<Record<string, boolean>>({});
  const [busy, setBusy] = useState<string | null>(null);

  const load = useCallback(() => {
    api.get<Sheet[]>("/billing").then((r) => setSheets(r.data)).catch((e) => setError(errText(e, "Failed to load billing")));
  }, []);
  useEffect(load, [load]);

  const waiting = useMemo(() => (sheets ?? []).filter((s) => !s.approved_by), [sheets]);
  const approved = useMemo(() => (sheets ?? []).filter((s) => s.approved_by), [sheets]);
  const approvedLines = useMemo(
    () => approved.flatMap((s) => s.lines.map((l) => ({ s, l }))),
    [approved],
  );

  const all = sheets?.length ?? 0;
  const readyCount = waiting.filter((s) => !blocker(s)).length;
  const inReview = waiting.length - readyCount;
  const billable = approvedLines.filter(({ l }) => l.billable);
  const billableAmount = billable.reduce((a, { l }) => a + (l.amount ?? 0), 0);

  const approve = async (s: Sheet) => {
    setError(null);
    if (!reviewer.name) return setError("Choose your name first (Reviewer).");
    setBusy(s.document_id);
    try {
      await api.post(`/documents/${s.document_id}/approve`, { reviewer: reviewer.name, comment: notes[s.document_id] ?? "" });
      toast.success(`Sheet ${s.file} approved for billing`);
      announceChange();
      load();
    } catch (e) {
      setError(errText(e, "Could not approve"));
    } finally {
      setBusy(null);
    }
  };

  return (
    <section className="appr">
      <PageHead title="Billing summary" actions={<>
        <ExportLink href="/api/v1/billing.csv">Billing (CSV)</ExportLink>
        <ExportLink href="/api/v1/review/report.xlsx">Excel report</ExportLink>
      </>} />
      <p className="intro">
        One line per job and operation: hours on the sheet, hours in the job data's time scans, and the hours approved
        after review, at the rate card's rate. A line is billable only when it is READY and a named reviewer has approved
        the sheet.
      </p>

      <div className="kpis">
        <div className="kpi">
          <span className="cap">Sheets approved</span>
          <span className="kpi-value">{approved.length} <span className="appr-of">of {all}</span></span>
          <Meter value={all ? (approved.length / all) * 100 : 0} label="approved" />
        </div>
        <div className="kpi ok">
          <span className="cap">Ready to approve</span>
          <span className="kpi-value">{readyCount}</span>
          <span className="kpi-note">Every exception decided</span>
        </div>
        <div className={`kpi ${inReview ? "warn" : ""}`}>
          <span className="cap">Still in review</span>
          <span className="kpi-value">{inReview}</span>
          <span className="kpi-note"><Link to="/poc1/review">Go to review →</Link></span>
        </div>
        <div className="kpi">
          <span className="cap">Billable</span>
          <span className="kpi-value">{money(billableAmount) || "$0.00"}</span>
          <span className="kpi-note">{plural(billable.length, "line")} on approved sheets</span>
        </div>
      </div>

      <div className="row appr-head">
        <h3>Awaiting approval <Count n={waiting.length} /></h3>
        <span className="spacer" />
        <ReviewerPicker {...reviewer} />
      </div>

      {sheets && !sheets.length && <div className="panel flush"><Empty>No routing sheets processed yet.</Empty></div>}
      {sheets && !!sheets.length && !waiting.length && <div className="panel flush"><Empty>Every sheet is approved.</Empty></div>}

      {waiting.map((s) => {
        const why = blocker(s);
        const isOpen = !!open[s.document_id];
        const isBusy = busy === s.document_id;
        const linesId = `bill-lines-${s.document_id}`;
        return (
          <article key={s.document_id} className={`po-card${why ? "" : " ready"}`}>
            <div className="po-card-head">
              <b className="po-card-id">Job {s.job}</b>
              <span className="muted small">{s.file}</span>
              {why
                ? (s.open > 0 && !s.held
                  ? <Link to="/poc1/review" className={`pill ${why.tone === "bad" ? "red" : "amber"}`}>{why.text} →</Link>
                  : <Pill tone={why.tone === "bad" ? "red" : "amber"}>{why.text}</Pill>)
                : <Pill tone="green">Ready to approve</Pill>}
              <button type="button" className="ulink small" aria-expanded={isOpen} aria-controls={linesId}
                      onClick={() => setOpen((o) => ({ ...o, [s.document_id]: !isOpen }))}>
                {isOpen ? "▾ Hide operations" : "▸ Show operations"}
              </button>
              <span className="spacer" />
              <div className="po-card-actions">
                <input className="appr-note" placeholder="Approval note (optional)" aria-label={`Approval note for job ${s.job}`}
                       value={notes[s.document_id] ?? ""} maxLength={1000}
                       onChange={(e) => setNotes({ ...notes, [s.document_id]: e.target.value })} />
                <button type="button" className="btn primary" disabled={!s.can_approve || isBusy} onClick={() => approve(s)}
                        title={s.can_approve ? "Release this sheet to billing" : "Decide every exception first"}>
                  {isBusy ? <><Spinner /> Approving…</> : "Approve for billing"}
                </button>
              </div>
            </div>

            {isOpen && (
              <div className="tbl-wrap po-card-lines" id={linesId}>
                <table className="tbl bill-tbl">
                  <thead>
                    <tr>
                      <th className="right">Op</th><th>Work ctr</th><th className="right">Sheet h</th><th className="right">Job data h</th>
                      <th className="right">Approved h</th><th className="right">Rate ($)</th><th className="right">Amount ($)</th>
                      <th>Status</th><th>Exceptions</th>
                    </tr>
                  </thead>
                  <tbody>
                    {s.lines.map((l) => (
                      <tr key={l.op_seq}>
                        <td className="num">{l.op_seq}</td>
                        <td className="mono">{l.work_center}</td>
                        <td className="right num">{h1(l.sheet_hours)}</td>
                        <td className="right num">{h1(l.job_data_hours)}</td>
                        <td className="right num"><b>{h1(l.approved_hours)}</b></td>
                        <td className="right num">{amt(l.rate)}</td>
                        <td className="right num">{amt(l.amount)}</td>
                        <td><StatusTag status={l.status} label={STATUS_TEXT[l.status] ?? l.status} /></td>
                        <td className="small muted" title={l.exception_codes.join(", ") || undefined}>
                          {l.exception_codes.map((c) => CODE_TEXT[c] ?? c).join(", ") || "—"}
                        </td>
                      </tr>
                    ))}
                    {!s.lines.length && <tr><td colSpan={9} className="empty">No operations on this sheet.</td></tr>}
                  </tbody>
                  {s.lines.length > 0 && (
                    <tfoot>
                      <tr>
                        <td colSpan={4}>Sheet total</td>
                        <td className="right num">{h1(s.lines.reduce((a, l) => a + (l.approved_hours ?? 0), 0))}</td>
                        <td></td>
                        <td className="right num">{s.lines.reduce((a, l) => a + (l.amount ?? 0), 0).toFixed(2)}</td>
                        <td colSpan={2}></td>
                      </tr>
                    </tfoot>
                  )}
                </table>
              </div>
            )}
          </article>
        );
      })}

      <div className="row appr-head appr-head-gap">
        <h3>Approved billing lines <Count n={approvedLines.length} /></h3>
        <span className="spacer" />
        <b className="num">Billable {money(billableAmount) || "$0.00"}</b>
      </div>
      <section className="panel flush">
        <div className="tbl-wrap">
          <table className="tbl bill-tbl">
            <thead>
              <tr>
                <th>Job</th><th className="right">Op</th><th>Work ctr</th><th className="right">Sheet h</th><th className="right">Job data h</th>
                <th className="right">Approved h</th><th className="right">Rate ($)</th><th className="right">Amount ($)</th>
                <th>Approved by</th>
              </tr>
            </thead>
            <tbody>
              {approvedLines.map(({ s, l }) => (
                <tr key={`${s.document_id}-${l.op_seq}`}>
                  <td className="mono">{s.job}</td>
                  <td className="num">{l.op_seq}</td>
                  <td className="mono">{l.work_center}</td>
                  <td className="right num">{h1(l.sheet_hours)}</td>
                  <td className="right num">{h1(l.job_data_hours)}</td>
                  <td className="right num"><b>{h1(l.approved_hours)}</b></td>
                  <td className="right num">{amt(l.rate)}</td>
                  <td className="right num">{amt(l.amount)}</td>
                  <td className="small">{s.approved_by}<div className="muted">{fmtTime(s.approved_at)}</div></td>
                </tr>
              ))}
              {!approvedLines.length && <tr><td colSpan={9} className="empty">No sheet approved yet.</td></tr>}
            </tbody>
          </table>
        </div>
      </section>
    </section>
  );
}
