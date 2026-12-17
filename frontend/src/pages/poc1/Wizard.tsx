import { useCallback, useEffect, useRef, useState } from "react";
import { Link, NavLink, useLocation } from "react-router-dom";
import { api } from "../../api/client";
import type { Metrics } from "./Dashboard";

/** The POC 1 workflow, in order. Every step can be opened at any time; the bar shows where each one stands.
 * Job data is not a step: it comes from outside the application and has its own top-bar section (/job-data). */
export const STEPS = [
  { path: "/poc1/add", title: "Add sheets", hint: "Upload routing sheet scans or fetch them from the shared folder" },
  { path: "/poc1/documents", title: "Check extraction", hint: "See what was read from each sheet, next to the scan" },
  { path: "/poc1/review", title: "Review", hint: "Decide every exception: accept, correct or hold, with a comment" },
  { path: "/poc1/billing", title: "Billing", hint: "Approve each sheet for billing and export the summary" },
] as const;

/** Fire after anything that changes a step's status. */
export const POC1_CHANGED = "poc1:changed";
export const announceChange = () => window.dispatchEvent(new Event(POC1_CHANGED));

export type StepState = "done" | "attention" | "active" | "todo" | "blocked";
export interface StepStatus { state: StepState; text: string }

function statusOf(m: Metrics | null): StepStatus[] {
  if (!m) return STEPS.map(() => ({ state: "todo", text: "…" }));
  const q = m.queue;
  const total = q.pending + q.processing + q.completed + q.failed;
  const reading = q.pending + q.processing;
  const read = m.routing_sheets.completed;
  const hasJobData = !!m.job_data.imported_at;
  return [
    total === 0 ? { state: "todo", text: "No sheets yet" }
      : reading ? { state: "active", text: `Reading ${reading}…` }
        : { state: "done", text: `${m.routing_sheets.total} routing sheet${m.routing_sheets.total === 1 ? "" : "s"}` },
    read === 0 ? { state: total ? "active" : "todo", text: total ? "Waiting for the reader" : "Nothing read yet" }
      : q.failed ? { state: "attention", text: `${read} read · ${q.failed} failed` }
        : { state: "done", text: `${read} read · ${Math.round((m.values.auto_matched_share ?? 0) * 100)}% accuracy` },
    !hasJobData ? { state: "blocked", text: "Needs job data (top bar)" }
      : read === 0 ? { state: "todo", text: "No sheets to review" }
        : m.exceptions.open ? { state: "attention", text: `${m.exceptions.open} open` }
          : { state: "done", text: "All decided" },
    read === 0 ? { state: "todo", text: "Nothing to bill" }
      : m.routing_sheets.approved >= read ? { state: "done", text: "All sheets approved" }
        : { state: "active", text: `${m.routing_sheets.approved} of ${read} approved` },
  ];
}

/** Step statuses, refreshed on every page change and every few seconds while sheets are being read. */
export function useStepStatus() {
  const { pathname } = useLocation();
  const [m, setM] = useState<Metrics | null>(null);
  const load = useCallback(() => {
    api.get<Metrics>("/metrics/poc1").then((r) => setM(r.data)).catch(() => undefined);
  }, []);
  useEffect(load, [load, pathname]);
  useEffect(() => {  // pages announce changes (a decision, an approval) so the bar updates at once
    window.addEventListener(POC1_CHANGED, load);
    return () => window.removeEventListener(POC1_CHANGED, load);
  }, [load]);
  const busy = m ? m.queue.pending + m.queue.processing > 0 : false;
  useEffect(() => {
    const t = window.setInterval(load, busy ? 3000 : 15000);
    return () => window.clearInterval(t);
  }, [load, busy]);
  return statusOf(m);
}

const ICON: Record<StepState, string> = { done: "✓", attention: "!", active: "…", todo: "", blocked: "–" };

export function WizardBar({ status }: { status: StepStatus[] }) {
  const { pathname } = useLocation();
  const next = status.findIndex((s) => s.state !== "done");
  const bar = useRef<HTMLElement>(null);
  useEffect(() => {  // on a narrow screen the bar scrolls: keep the current step in view
    bar.current?.querySelector(".step.current")?.scrollIntoView({ inline: "center", block: "nearest" });
  }, [pathname]);
  return (
    <nav className="wizard" aria-label="POC 1 steps" ref={bar}>
      <ol>
        {STEPS.map((s, i) => {
          const st = status[i];
          const current = pathname === s.path;
          return (
            <li key={s.path} className={`step ${st.state} ${current ? "current" : ""}`}>
              <NavLink to={s.path} title={s.hint} aria-current={current ? "step" : undefined}>
                <span className="dot">{ICON[st.state] || i + 1}</span>
                <span className="step-text">
                  <span className="step-title">{i + 1}. {s.title}{i === next && !current ? <em className="next-pill">next</em> : null}</span>
                  <span className="step-status">{st.text}</span>
                </span>
              </NavLink>
            </li>
          );
        })}
      </ol>
      <div className="wizard-side">
        <NavLink to="/poc1" end>Overview</NavLink>
        <NavLink to="/poc1/audit">Audit & metrics</NavLink>
      </div>
    </nav>
  );
}

/** Back / Next under a step, with what the step still needs. */
export function WizardFooter({ status }: { status: StepStatus[] }) {
  const { pathname } = useLocation();
  const i = STEPS.findIndex((s) => s.path === pathname);
  if (i < 0) return null;
  const prev = STEPS[i - 1];
  const next = STEPS[i + 1];
  const here = status[i];
  return (
    <div className="wizard-footer">
      {prev ? <Link className="wbtn" to={prev.path}>← {i}. {prev.title}</Link> : <span />}
      <span className={`wizard-here ${here.state}`}>Step {i + 1} of {STEPS.length}: {here.text}</span>
      {next ? <Link className={`wbtn primary ${here.state === "done" ? "" : "soft"}`} to={next.path}>{i + 2}. {next.title} →</Link>
        : <Link className="wbtn" to="/poc1/audit">Audit & metrics →</Link>}
    </div>
  );
}
