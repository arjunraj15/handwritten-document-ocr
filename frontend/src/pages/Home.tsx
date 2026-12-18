import { Link } from "react-router-dom";
import type { ReactNode } from "react";
import { Alert, Count, Empty, Icon, Meter, PageHead, Pill, Tag, type IconName, type Tone } from "../components/ui";
import { minsec, pct, useMetrics, type Metrics } from "./poc1/Dashboard";
import { fmtTime } from "./poc1/review";
import { useMetrics2, type Poc2Metrics } from "./poc2/shared";

type Level = "ok" | "warn" | "bad";
interface Attention { level: Level; title: string; detail: string; to: string; action: string; area: string }

const PILL: Record<Level, Tone> = { bad: "red", warn: "amber", ok: "green" };
const ORDER: Level[] = ["bad", "warn", "ok"];
const plural = (n: number, one: string, many = `${one}s`) => `${n} ${n === 1 ? one : many}`;

/** Everything that needs a person, from both pilots, most urgent first. */
function attention(p1: Metrics | null, p2: Poc2Metrics | null): Attention[] {
  const a: Attention[] = [];
  if (p1) {
    if (!p1.job_data.batch_id) a.push({ level: "bad", area: "Billing", title: "No job data imported", detail: "Routing sheets cannot be checked until the job data CSV is loaded.", to: "/job-data", action: "Import" });
    if (p1.queue.failed) a.push({ level: "bad", area: "Billing", title: `${plural(p1.queue.failed, "routing sheet")} could not be read`, detail: "Re-run or replace the image.", to: "/poc1/documents", action: "Check" });
    if (p1.awaiting_review.older_than_1_day) a.push({ level: "bad", area: "Billing", title: `${plural(p1.awaiting_review.older_than_1_day, "sheet")} waiting over a day`, detail: "Oldest items in the review queue.", to: "/poc1/review", action: "Review" });
    if (p1.awaiting_review.sheets) a.push({ level: "warn", area: "Billing", title: `${plural(p1.awaiting_review.sheets, "sheet")} awaiting review`, detail: `${plural(p1.exceptions.open, "open exception")} to decide.`, to: "/poc1/review", action: "Review" });
  }
  if (p2) {
    if (!p2.sales_orders.imported_at) a.push({ level: "bad", area: "PO matching", title: "No sales orders imported", detail: "Purchase orders cannot be matched until the sales order CSV is loaded.", to: "/sales-orders", action: "Import" });
    if (p2.queue.failed) a.push({ level: "bad", area: "PO matching", title: `${plural(p2.queue.failed, "PO")} could not be read`, detail: "Check the reading or re-add the file.", to: "/poc2/reading", action: "Check" });
    if (p2.purchase_orders.blocked) a.push({ level: "bad", area: "PO matching", title: `${plural(p2.purchase_orders.blocked, "PO")} blocked`, detail: "No matching quote found.", to: "/poc2/review", action: "Open" });
    if (p2.awaiting_review.pos) a.push({ level: "warn", area: "PO matching", title: `${plural(p2.awaiting_review.pos, "PO")} awaiting review`, detail: `${plural(p2.exceptions.open, "difference")} to decide.`, to: "/poc2/review", action: "Review" });
  }
  return a.sort((x, y) => ORDER.indexOf(x.level) - ORDER.indexOf(y.level));
}

function Stat({ label, value, note }: { label: string; value: ReactNode; note?: ReactNode }) {
  return (
    <div className="home-stat">
      <span className="cap">{label}</span>
      <span className="home-stat-val">{value}</span>
      {note != null && <span className="home-stat-note">{note}</span>}
    </div>
  );
}

function Pilot({ icon, name, blurb, tone, status, to, cta, stats, progress }: {
  icon: IconName; name: string; blurb: string; tone: Tone; status: string; to: string; cta: string;
  stats: { label: string; value: ReactNode; note?: ReactNode }[];
  progress: { label: string; value: number | null; text: string };
}) {
  return (
    <section className="panel flush home-pilot" aria-label={name}>
      <div className="home-pilot-head">
        <span className="home-pilot-icon"><Icon name={icon} size={18} /></span>
        <div className="home-pilot-title">
          <h3>{name}</h3>
          <p>{blurb}</p>
        </div>
        <Tag tone={tone}>{status}</Tag>
      </div>
      <div className="home-stats">{stats.map((s) => <Stat key={s.label} {...s} />)}</div>
      <div className="home-progress">
        <div className="metric-top"><span>{progress.label}</span><b className="num">{progress.text}</b></div>
        <Meter value={progress.value} label={progress.label} />
      </div>
      <div className="home-pilot-foot"><Link className="btn primary" to={to}>{cta} →</Link></div>
    </section>
  );
}

/** Landing page (the logo): both pilots at a glance, what needs a person, and the state of the data. */
export default function Home() {
  const { m: p1, error } = useMetrics();
  const { m: p2 } = useMetrics2();
  const items = attention(p1, p2);
  const loading = !p1 && !p2 && !error;

  const received = (p1?.routing_sheets.total ?? 0) + (p2?.purchase_orders.total ?? 0);
  const awaiting = (p1?.awaiting_review.sheets ?? 0) + (p2?.awaiting_review.pos ?? 0);
  const openExc = (p1?.exceptions.open ?? 0) + (p2?.exceptions.open ?? 0);
  const approved = (p1?.routing_sheets.approved ?? 0) + (p2?.purchase_orders.approved ?? 0);
  const writes = (p1?.writes_to_business_system ?? 0) + (p2?.writes_to_business_system ?? 0);
  const todayCount = (p1?.routing_sheets.today ?? 0) + (p2?.purchase_orders.today ?? 0);

  const p1Tone: Level = !p1 ? "ok" : !p1.job_data.batch_id || p1.queue.failed ? "bad" : p1.awaiting_review.sheets ? "warn" : "ok";
  const p2Tone: Level = !p2 ? "ok" : !p2.sales_orders.imported_at || p2.queue.failed ? "bad" : p2.awaiting_review.pos ? "warn" : "ok";
  const STATUS: Record<Level, [Tone, string]> = { bad: ["red", "Setup needed"], warn: ["amber", "Needs review"], ok: ["green", "On track"] };

  return (
    <main className="page home">
      <PageHead
        title="Dashboard"
        sub="Both pilots read handwritten and typed documents, check them against exports from the business system, and leave every decision to a named reviewer. Nothing is written back."
        actions={<Link className="btn" to="/ocr"><Icon name="scan" size={14} />OCR workbench</Link>}
      />

      {error && !p1 && <Alert tone="bad">{error}</Alert>}
      {loading && <div className="home-loading" role="status">Loading dashboard…</div>}

      {(p1 || p2) && (
        <>
          <div className="home-kpis">
            <div className="home-kpi">
              <span className="cap">Documents received</span>
              <span className="home-kpi-val">{received}</span>
              <span className="home-kpi-note">{todayCount} today</span>
            </div>
            <div className={`home-kpi ${awaiting ? "warn" : "ok"}`}>
              <span className="cap">Awaiting review</span>
              <span className="home-kpi-val">{awaiting}</span>
              <span className="home-kpi-note">{plural(openExc, "open exception")}</span>
            </div>
            <div className="home-kpi">
              <span className="cap">Approved</span>
              <span className="home-kpi-val">{approved}</span>
              <span className="home-kpi-note">by a named reviewer</span>
            </div>
            <div className={`home-kpi ${writes ? "bad" : "ok"}`}>
              <span className="cap">Writes to business system</span>
              <span className="home-kpi-val">{writes}</span>
              <span className="home-kpi-note">read-only until acceptance</span>
            </div>
          </div>

          <div className="home-pilots">
            {p1 && (
              <Pilot
                icon="billing" name="Billing reconciliation" tone={STATUS[p1Tone][0]} status={STATUS[p1Tone][1]}
                blurb="Handwritten routing sheets checked against the job data CSV."
                to="/poc1" cta="Open billing reconciliation"
                stats={[
                  { label: "Sheets read", value: p1.routing_sheets.completed, note: `${p1.routing_sheets.today} today` },
                  { label: "Awaiting review", value: p1.awaiting_review.sheets, note: `${p1.awaiting_review.older_than_1_day} older than 1 day` },
                  { label: "Open exceptions", value: p1.exceptions.open, note: `${p1.exceptions.by_severity.ERROR ?? 0} errors of ${p1.exceptions.total}` },
                ]}
                progress={{
                  label: "Sheets approved", value: p1.routing_sheets.completed ? (p1.routing_sheets.approved / p1.routing_sheets.completed) * 100 : 0,
                  text: `${p1.routing_sheets.approved} of ${p1.routing_sheets.completed}`,
                }}
              />
            )}
            {p2 && (
              <Pilot
                icon="match" name="PO matching" tone={STATUS[p2Tone][0]} status={STATUS[p2Tone][1]}
                blurb="Customer purchase orders matched to the sales order CSV."
                to="/poc2" cta="Open PO matching"
                stats={[
                  { label: "POs read", value: p2.purchase_orders.completed, note: `${p2.purchase_orders.today} today` },
                  { label: "Awaiting review", value: p2.awaiting_review.pos, note: `${p2.purchase_orders.blocked} blocked` },
                  { label: "Open differences", value: p2.exceptions.open, note: `${p2.exceptions.decided} decided of ${p2.exceptions.total}` },
                ]}
                progress={{
                  label: "POs approved", value: p2.purchase_orders.completed ? (p2.purchase_orders.approved / p2.purchase_orders.completed) * 100 : 0,
                  text: `${p2.purchase_orders.approved} of ${p2.purchase_orders.completed}`,
                }}
              />
            )}
          </div>

          <div className="home-grid">
            <section className="panel flush" aria-labelledby="home-attn">
              <div className="panel-head"><h3 id="home-attn">Needs attention <Count n={items.length} /></h3></div>
              {items.length ? items.map((i, k) => (
                <div className="home-attn-row" key={k}>
                  <span className={`dot ${i.level}`} aria-hidden="true" />
                  <div className="home-attn-text">
                    <b>{i.title}</b>
                    <span className="muted">{i.detail}</span>
                  </div>
                  <Pill tone={PILL[i.level]}>{i.area}</Pill>
                  <Link to={i.to} className="btn sm">{i.action}</Link>
                </div>
              )) : <Empty>Nothing needs attention. Every document read so far has been handled.</Empty>}
            </section>

            <div className="home-side">
              <section className="panel flush" aria-labelledby="home-src">
                <div className="panel-head"><h3 id="home-src">Data sources</h3></div>
                <div className="panel-body">
                  <Link className="home-src" to="/job-data">
                    <Icon name="database" size={16} />
                    <span className="home-src-text"><b>Job data</b>
                      <span className="muted">{p1 ? (p1.job_data.imported_at ? `Imported ${fmtTime(p1.job_data.imported_at)}` : "Not imported") : "…"}</span></span>
                    <span className={`src-dot ${p1?.job_data.batch_id ? "ok" : "missing"}`} aria-hidden />
                  </Link>
                  <Link className="home-src" to="/sales-orders">
                    <Icon name="orders" size={16} />
                    <span className="home-src-text"><b>Sales orders</b>
                      <span className="muted">{p2 ? (p2.sales_orders.imported_at ? `${p2.sales_orders.quotes ?? 0} quotes · ${fmtTime(p2.sales_orders.imported_at)}` : "Not imported") : "…"}</span></span>
                    <span className={`src-dot ${p2?.sales_orders.imported_at ? "ok" : "missing"}`} aria-hidden />
                  </Link>
                  <p className="home-note">
                    Last folder sync: {[p1?.last_sync?.at, p2?.last_sync?.at].filter(Boolean).sort().reverse()[0]
                      ? fmtTime([p1?.last_sync?.at, p2?.last_sync?.at].filter(Boolean).sort().reverse()[0] as string) : "none yet"}
                  </p>
                </div>
              </section>

              <section className="panel flush" aria-labelledby="home-quality">
                <div className="panel-head"><h3 id="home-quality">Quality and effort</h3></div>
                <div className="panel-body">
                  {p1 && (
                    <div className="home-q">
                      <div className="metric-top"><span>Billing: values matched without review</span><b className="num">{pct(p1.values.auto_matched_share)}</b></div>
                      <Meter value={p1.values.auto_matched_share == null ? null : p1.values.auto_matched_share * 100} label="Billing values matched without review" />
                      <span className="home-q-note">Avg review {minsec(p1.review.avg_minutes_per_sheet)} per sheet · target under {p1.review.target_minutes}m</span>
                    </div>
                  )}
                  {p2 && (
                    <div className="home-q">
                      <div className="metric-top"><span>PO: values matched without review</span><b className="num">{pct(p2.values.auto_matched_share)}</b></div>
                      <Meter value={p2.values.auto_matched_share == null ? null : p2.values.auto_matched_share * 100} label="PO values matched without review" />
                      <span className="home-q-note">Avg review {minsec(p2.review.avg_minutes_per_po)} per PO · target under {p2.review.target_minutes}m</span>
                    </div>
                  )}
                </div>
              </section>
            </div>
          </div>
        </>
      )}
    </main>
  );
}
