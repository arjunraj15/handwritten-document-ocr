import { useCallback, useEffect, useRef, useState } from "react";
import { Link, NavLink, Outlet, useLocation } from "react-router-dom";
import { api } from "../../api/client";
import { POC2_CHANGED, Poc2Metrics } from "./shared";

/** The POC 2 workflow, in order. The sales order CSV is data from outside, so it is in the top bar, not a step. */
export const STEPS = [
  { path: "/poc2/add", title: "Add POs", hint: "Upload purchase order scans or fetch them from the shared folder" },
  { path: "/poc2/reading", title: "Check reading", hint: "See what was read from each PO, next to the scan" },
  { path: "/poc2/review", title: "Review", hint: "Decide every difference from the sales order, with a comment" },
  { path: "/poc2/approved", title: "Approved orders", hint: "Approve each PO and export the reconciled orders" },
] as const;

type StepState = "done" | "attention" | "active" | "todo" | "blocked";
interface StepStatus { state: StepState; text: string }

function statusOf(m: Poc2Metrics | null): StepStatus[] {
  if (!m) return STEPS.map(() => ({ state: "todo", text: "…" }));
  const q = m.queue;
  const total = q.pending + q.processing + q.completed + q.failed;
  const reading = q.pending + q.processing;
  const read = m.purchase_orders.completed;
  const hasOrders = !!m.sales_orders.imported_at;
  return [
    total === 0 ? { state: "todo", text: "No POs yet" }
      : reading ? { state: "active", text: `Reading ${reading}…` } : { state: "done", text: `${m.purchase_orders.total} PO${m.purchase_orders.total === 1 ? "" : "s"}` },
    read === 0 ? { state: total ? "active" : "todo", text: total ? "Waiting for the reader" : "Nothing read yet" }
      : q.failed ? { state: "attention", text: `${read} read · ${q.failed} failed` }
        : { state: "done", text: `${read} read · ${Math.round((m.values.auto_matched_share ?? 0) * 100)}% accuracy` },
    !hasOrders ? { state: "blocked", text: "Needs sales orders (top bar)" }
      : read === 0 ? { state: "todo", text: "No POs to review" }
        : m.exceptions.open ? { state: "attention", text: `${m.exceptions.open} open` } : { state: "done", text: "All decided" },
    read === 0 ? { state: "todo", text: "Nothing to approve" }
      : m.purchase_orders.approved >= read ? { state: "done", text: "All POs approved" }
        : { state: "active", text: `${m.purchase_orders.approved} of ${read} approved` },
  ];
}

function useStepStatus() {
  const { pathname } = useLocation();
  const [m, setM] = useState<Poc2Metrics | null>(null);
  const load = useCallback(() => { api.get<Poc2Metrics>("/metrics/poc2").then((r) => setM(r.data)).catch(() => undefined); }, []);
  useEffect(load, [load, pathname]);
  useEffect(() => { window.addEventListener(POC2_CHANGED, load); return () => window.removeEventListener(POC2_CHANGED, load); }, [load]);
  const busy = m ? m.queue.pending + m.queue.processing > 0 : false;
  useEffect(() => { const t = window.setInterval(load, busy ? 3000 : 15000); return () => window.clearInterval(t); }, [load, busy]);
  return statusOf(m);
}

const ICON: Record<StepState, string> = { done: "✓", attention: "!", active: "…", todo: "", blocked: "–" };

function Bar({ status }: { status: StepStatus[] }) {
  const { pathname } = useLocation();
  const next = status.findIndex((s) => s.state !== "done");
  const bar = useRef<HTMLElement>(null);
  useEffect(() => { bar.current?.querySelector(".step.current")?.scrollIntoView({ inline: "center", block: "nearest" }); }, [pathname]);
  return (
    <nav className="wizard" aria-label="POC 2 steps" ref={bar}>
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
        <NavLink to="/poc2" end>Overview</NavLink>
        <NavLink to="/poc2/audit">Audit & metrics</NavLink>
      </div>
    </nav>
  );
}

function Footer({ status }: { status: StepStatus[] }) {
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
        : <Link className="wbtn" to="/poc2/audit">Audit & metrics →</Link>}
    </div>
  );
}

export default function Poc2Layout() {
  const status = useStepStatus();
  return (
    <div className="wizard-layout">
      <Bar status={status} />
      <main><Outlet /><Footer status={status} /></main>
    </div>
  );
}
