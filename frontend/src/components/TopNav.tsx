import { useEffect, useState } from "react";
import { NavLink, useLocation } from "react-router-dom";
import { api } from "../api/client";

const LINKS = [
  { to: "/", label: "OCR Workbench", end: true },
  { to: "/poc1", label: "POC 1 · Billing Reconciliation", end: false },
  { to: "/poc2", label: "POC 2 · PO Matching", end: false },
];

interface Batches { current_id: string | null; items: { id: string; imported_at: string }[] }

/** Whether a job data snapshot is loaded, for the indicator on the Job data link. */
function useJobDataState() {
  const { pathname } = useLocation();
  const [state, setState] = useState<{ ok: boolean; title: string } | null>(null);
  useEffect(() => {
    api.get<Batches>("/job-data/batches", { params: { limit: 20 } })
      .then((r) => {
        const cur = r.data.items.find((b) => b.id === r.data.current_id);
        setState(cur
          ? { ok: true, title: `Job data in use: imported ${new Date(cur.imported_at).toLocaleString()}` }
          : { ok: false, title: "No job data imported yet: sheets can't be checked against it" });
      })
      .catch(() => setState(null));
  }, [pathname]);
  return state;
}

/** Whether a sales order snapshot is loaded, for the indicator on the Sales orders link. */
function useSalesOrderState() {
  const { pathname } = useLocation();
  const [state, setState] = useState<{ ok: boolean; title: string } | null>(null);
  useEffect(() => {
    api.get<Batches>("/sales-orders/batches", { params: { limit: 20 } })
      .then((r) => {
        const cur = r.data.items.find((b) => b.id === r.data.current_id);
        setState(cur
          ? { ok: true, title: `Sales orders in use: imported ${new Date(cur.imported_at).toLocaleString()}` }
          : { ok: false, title: "No sales orders imported yet: POs can't be matched" });
      })
      .catch(() => setState(null));
  }, [pathname]);
  return state;
}

export default function TopNav() {
  const jobData = useJobDataState();
  const salesOrders = useSalesOrderState();
  return (
    <header className="topnav">
      <span className="brand">DocReconcile</span>
      <nav aria-label="Main">
        {LINKS.map((l) => (
          <NavLink key={l.to} to={l.to} end={l.end} className={({ isActive }) => (isActive ? "active" : "")}>
            {l.label}
          </NavLink>
        ))}
      </nav>
      <nav aria-label="Data sources" className="topnav-sources">
        <NavLink to="/job-data" className={({ isActive }) => (isActive ? "active" : "")} title={jobData?.title}>
          {jobData && <span className={`src-dot ${jobData.ok ? "ok" : "missing"}`} aria-hidden />}
          Job data
        </NavLink>
        <NavLink to="/sales-orders" className={({ isActive }) => (isActive ? "active" : "")} title={salesOrders?.title}>
          {salesOrders && <span className={`src-dot ${salesOrders.ok ? "ok" : "missing"}`} aria-hidden />}
          Sales orders
        </NavLink>
      </nav>
    </header>
  );
}
