import { useEffect, useState } from "react";
import { NavLink, useLocation } from "react-router-dom";
import { api } from "../api/client";
import { Avatar } from "./ui";
import chouffaniLogo from "./chouffani-air.svg";

/** 16px stroke icons (inline so no icon dependency is needed). */
const ICONS = {
  dashboard: <><rect x="4" y="4" width="7" height="8" rx="1" /><rect x="13" y="4" width="7" height="5" rx="1" /><rect x="13" y="12" width="7" height="8" rx="1" /><rect x="4" y="15" width="7" height="5" rx="1" /></>,
  scan: <><path d="M4 7V5a1 1 0 0 1 1-1h2M17 4h2a1 1 0 0 1 1 1v2M20 17v2a1 1 0 0 1-1 1h-2M7 20H5a1 1 0 0 1-1-1v-2" /><path d="M8 9h8M8 12h8M8 15h5" /></>,
  billing: <><path d="M7 3h10a1 1 0 0 1 1 1v17l-3-2-3 2-3-2-3 2V4a1 1 0 0 1 1-1Z" /><path d="M9.5 8h5M9.5 12h5" /></>,
  match: <><path d="M4 7h11l-3-3M20 17H9l3 3" /></>,
  database: <><ellipse cx="12" cy="6" rx="7" ry="3" /><path d="M5 6v6c0 1.7 3.1 3 7 3s7-1.3 7-3V6M5 12v6c0 1.7 3.1 3 7 3s7-1.3 7-3v-6" /></>,
  orders: <><path d="M3 4h2l2.2 10.2a1 1 0 0 0 1 .8h8.6a1 1 0 0 0 1-.8L19 8H6" /><circle cx="9" cy="19" r="1.3" /><circle cx="17" cy="19" r="1.3" /></>,
};

function Icon({ name }: { name: keyof typeof ICONS }) {
  return (
    <svg className="nav-icon" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.8" strokeLinecap="round" strokeLinejoin="round" aria-hidden>
      {ICONS[name]}
    </svg>
  );
}

const LINKS: { to: string; label: string; end: boolean; icon: keyof typeof ICONS }[] = [
  { to: "/", label: "Dashboard", end: true, icon: "dashboard" },
  { to: "/poc1", label: "Billing Reconciliation", end: false, icon: "billing" },
  { to: "/poc2", label: "PO Matching", end: false, icon: "match" },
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

/** The reviewer chosen on this browser (POC 1 and POC 2 keep their own), for the avatar. */
function useReviewerName() {
  const { pathname } = useLocation();
  const key = pathname.startsWith("/poc2") || pathname.startsWith("/sales-orders") ? "poc2.reviewer" : "poc1.reviewer";
  const [name, setName] = useState<string | null>(() => localStorage.getItem(key));
  useEffect(() => {
    const read = () => setName(localStorage.getItem(key));
    read();
    window.addEventListener("reviewer:changed", read);
    window.addEventListener("storage", read);
    return () => { window.removeEventListener("reviewer:changed", read); window.removeEventListener("storage", read); };
  }, [key]);
  return name;
}

export default function TopNav() {
  const reviewer = useReviewerName();
  const jobData = useJobDataState();
  const salesOrders = useSalesOrderState();
  const linkClass = ({ isActive }: { isActive: boolean }) => (isActive ? "active" : "");
  return (
    <header className="topnav">
      <NavLink to="/" className="brand" aria-label="Chouffani Air home">
        <img className="brand-mark" src={chouffaniLogo} alt="" width="34" height="34" />
        <span className="brand-name">Chouffani <strong>Air</strong></span>
      </NavLink>
      <span className="topnav-divider" aria-hidden />
      <nav aria-label="Main" className="topnav-main">
        {LINKS.map((l) => (
          <NavLink key={l.to} to={l.to} end={l.end} className={linkClass} title={l.label} aria-label={l.label}>
            <Icon name={l.icon} />
            <span>{l.label}</span>
          </NavLink>
        ))}
      </nav>
      <nav aria-label="Data sources" className="topnav-sources">
        <span className="topnav-sources-label">Data sources</span>
        <NavLink to="/job-data" className={linkClass} title={jobData?.title}>
          <Icon name="database" />
          <span>Job data</span>
          {jobData && <span className={`src-dot ${jobData.ok ? "ok" : "missing"}`} aria-label={jobData.ok ? "loaded" : "not imported"} />}
        </NavLink>
        <NavLink to="/sales-orders" className={linkClass} title={salesOrders?.title}>
          <Icon name="orders" />
          <span>Sales orders</span>
          {salesOrders && <span className={`src-dot ${salesOrders.ok ? "ok" : "missing"}`} aria-label={salesOrders.ok ? "loaded" : "not imported"} />}
        </NavLink>
      </nav>
      <Avatar name={reviewer} />
    </header>
  );
}

