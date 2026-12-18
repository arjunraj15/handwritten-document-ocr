/**
 * Shared UI building blocks of the design system (see mockup/docreconcile-mockup.html).
 * Styles: src/styles/ui.css; tokens at the end of src/styles.css.
 */
import type { ReactNode } from "react";

const PATHS = {
  scan: <><path d="M4 7V5a1 1 0 0 1 1-1h2M17 4h2a1 1 0 0 1 1 1v2M20 17v2a1 1 0 0 1-1 1h-2M7 20H5a1 1 0 0 1-1-1v-2" /><path d="M8 9h8M8 12h8M8 15h5" /></>,
  billing: <><path d="M7 3h10a1 1 0 0 1 1 1v17l-3-2-3 2-3-2-3 2V4a1 1 0 0 1 1-1Z" /><path d="M9.5 8h5M9.5 12h5" /></>,
  match: <path d="M4 7h11l-3-3M20 17H9l3 3" />,
  database: <><ellipse cx="12" cy="6" rx="7" ry="3" /><path d="M5 6v6c0 1.7 3.1 3 7 3s7-1.3 7-3V6M5 12v6c0 1.7 3.1 3 7 3s7-1.3 7-3v-6" /></>,
  orders: <><path d="M3 4h2l2.2 10.2a1 1 0 0 0 1 .8h8.6a1 1 0 0 0 1-.8L19 8H6" /><circle cx="9" cy="19" r="1.3" /><circle cx="17" cy="19" r="1.3" /></>,
  upload: <><path d="M12 16V4M7 9l5-5 5 5" /><path d="M4 16v3a1 1 0 0 0 1 1h14a1 1 0 0 0 1-1v-3" /></>,
  search: <><circle cx="11" cy="11" r="6.5" /><path d="m20 20-4-4" /></>,
  download: <><path d="M12 4v12M7 11l5 5 5-5" /><path d="M4 20h16" /></>,
  folder: <path d="M3 7a1 1 0 0 1 1-1h5l2 2h9a1 1 0 0 1 1 1v9a1 1 0 0 1-1 1H4a1 1 0 0 1-1-1Z" />,
  refresh: <path d="M20 11a8 8 0 1 0-2.3 5.7M20 5v6h-6" />,
} as const;
export type IconName = keyof typeof PATHS;

export function Icon({ name, size = 16, className }: { name: IconName; size?: number; className?: string }) {
  return (
    <svg className={className} width={size} height={size} viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.8"
      strokeLinecap="round" strokeLinejoin="round" aria-hidden>{PATHS[name]}</svg>
  );
}

export type Tone = "green" | "amber" | "red" | "blue" | "gray";

/** Square dot + uppercase label (status). */
export function Tag({ tone = "gray", pulse, children, title }: { tone?: Tone; pulse?: boolean; children: ReactNode; title?: string }) {
  return <span className={`tag ${tone}${pulse ? " pulse" : ""}`} title={title}>{children}</span>;
}

const STATUS_TONE: Record<string, Tone> = {
  pending: "gray", processing: "blue", completed: "green", failed: "red", "needs review": "amber", "under review": "amber", billed: "green",
  ready: "green", incomplete: "amber", READY: "green", REVIEW: "amber", HOLD: "red",
};
/** A document / line status as a Tag, coloured by its value. */
export function StatusTag({ status, label }: { status: string; label?: string }) {
  return <Tag tone={STATUS_TONE[status] ?? "gray"} pulse={status === "processing"}>{label ?? status}</Tag>;
}

/** Tinted label, e.g. "Priority customer", "3 on hold". */
export function Pill({ tone = "gray", children, title }: { tone?: Tone; children: ReactNode; title?: string }) {
  return <span className={`pill ${tone}`} title={title}>{children}</span>;
}

export function Count({ n }: { n: number | string }) {
  return <span className="count">{n}</span>;
}

/** Severity badge; WARN reads "CHECK" for reviewers. */
export function Sev({ s }: { s: "ERROR" | "WARN" | "INFO" | string }) {
  return <span className={`sev ${s}`}>{s === "WARN" ? "CHECK" : s}</span>;
}

export function SearchBox({ value, onChange, placeholder, id }: { value: string; onChange: (v: string) => void; placeholder: string; id?: string }) {
  return (
    <div className="search">
      <Icon name="search" size={14} />
      <input id={id} type="search" value={value} placeholder={placeholder} aria-label={placeholder} onChange={(e) => onChange(e.target.value)} />
    </div>
  );
}

/** Segmented filter tabs in the "ALL 14" style. */
export function Seg<K extends string>({ items, value, onChange, label = "Show" }: {
  items: { key: K; label: string; n?: number }[]; value: K; onChange: (k: K) => void; label?: string;
}) {
  return (
    <div className="seg" role="tablist" aria-label={label}>
      {items.map((i) => (
        <button key={i.key} type="button" role="tab" aria-selected={i.key === value} className={i.key === value ? "on" : ""} onClick={() => onChange(i.key)}>
          {i.label}{i.n != null && <span className="n">{i.n}</span>}
        </button>
      ))}
    </div>
  );
}

/** Underline tabs (pages with sections, e.g. Job data). */
export function Tabs<K extends string>({ items, value, onChange, label }: {
  items: { key: K; label: string }[]; value: K; onChange: (k: K) => void; label: string;
}) {
  return (
    <div className="tabs" role="tablist" aria-label={label}>
      {items.map((i) => (
        <button key={i.key} type="button" role="tab" aria-selected={i.key === value} className={i.key === value ? "on" : ""} onClick={() => onChange(i.key)}>{i.label}</button>
      ))}
    </div>
  );
}

/** Thin progress bar; value 0–100 or null for "—". */
export function Meter({ value, tone, label }: { value: number | null | undefined; tone?: "amber" | "rose" | "dark"; label?: string }) {
  const v = value == null ? 0 : Math.max(0, Math.min(100, value));
  return (
    <div className={`meter ${tone ?? ""}`} role="progressbar" aria-valuenow={Math.round(v)} aria-valuemin={0} aria-valuemax={100} aria-label={label}>
      <i style={{ width: `${v}%` }} />
    </div>
  );
}

/** Label + "N of M · 42%" + bar. */
export function Metric({ label, value, note, tone }: { label: ReactNode; value: number | null | undefined; note?: ReactNode; tone?: "amber" | "rose" | "dark" }) {
  return (
    <div className="metric">
      <div className="metric-top"><span>{label}</span><span className="muted num">{note}{note != null && " · "}<b style={{ color: "var(--fg)" }}>{value == null ? "—" : `${Math.round(value)}%`}</b></span></div>
      <Meter value={value} tone={tone} label={typeof label === "string" ? label : undefined} />
    </div>
  );
}

export function Alert({ tone, children }: { tone: "bad" | "warn" | "ok" | "info"; children: ReactNode }) {
  return <div className={`alert ${tone}`} role={tone === "bad" ? "alert" : undefined}>{children}</div>;
}

export function Empty({ children }: { children: ReactNode }) {
  return <div className="empty">{children}</div>;
}

/** Page title row: heading (+ optional sub line) on the left, actions on the right. */
export function PageHead({ title, sub, actions }: { title: ReactNode; sub?: ReactNode; actions?: ReactNode }) {
  return (
    <div className="page-head">
      <div><h2>{title}</h2>{sub && <p className="sub">{sub}</p>}</div>
      {actions && <div className="actions">{actions}</div>}
    </div>
  );
}

/** Export / download link styled as a small button with the download icon. */
export function ExportLink({ href, children, title, download = true }: { href: string; children: ReactNode; title?: string; download?: boolean | string }) {
  return <a className="btn sm" href={href} title={title} download={download === true ? "" : download || undefined}><Icon name="download" size={14} />{children}</a>;
}

/** Small file-type square, e.g. "JPG". */
export function DocIcon({ file }: { file: string }) {
  return <span className="doc-ico" aria-hidden>{(file.split(".").pop() ?? "").slice(0, 3).toUpperCase()}</span>;
}

export const initials = (name: string) => name.split(/\s+/).filter(Boolean).map((w) => w[0]).join("").slice(0, 2).toUpperCase();

export function Avatar({ name, small }: { name: string | null | undefined; small?: boolean }) {
  return <span className={`avatar${small ? " sm" : ""}${name ? "" : " none"}`} title={name || "No reviewer chosen"}>{name ? initials(name) : "?"}</span>;
}

export function Spinner() {
  return <span className="spin" aria-hidden />;
}
