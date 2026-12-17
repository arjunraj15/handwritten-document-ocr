import { FormEvent, useCallback, useEffect, useState } from "react";
import { toast, useToastError } from "../../components/Toast";
import { ApiError, api } from "../../api/client";

interface Issue { file: string; line: number | null; column: string | null; message: string }
interface Batch {
  id: string; imported_at: string; status: "ready" | "incomplete"; counts: Record<string, number>;
  files: { name: string; rows: number; skipped: number }[]; issue_count: number; current: boolean; note: string | null; issues?: Issue[];
}
interface BatchList { current_id: string | null; layout: { required: string[]; all: string[] }; items: Batch[] }
interface Quote { quote_id: string; lines: number; total: number; terms: string | null; first_date: string | null }
interface Line { quote_id: string; line_no: number; part_no: string; qty: number; unit_price: number; requested_date: string | null; terms: string | null }
interface QuoteDetail extends Quote { items: Line[] }
type Tab = "quotes" | "lines" | "imports";

const when = (iso: string) => new Date(iso).toLocaleString();
const money = (v: number) => v.toLocaleString(undefined, { minimumFractionDigits: 2, maximumFractionDigits: 2 });
const message = (e: unknown, fallback: string) => (e instanceof ApiError ? e.message : fallback);

/** The sales order CSV the POs are matched against: data from outside the application, so its own top-bar section. */
export default function SalesOrders() {
  const [list, setList] = useState<BatchList | null>(null);
  const [selected, setSelected] = useState<Batch | null>(null);
  const [files, setFiles] = useState<FileList | null>(null);
  const [note, setNote] = useState("");
  const [busy, setBusy] = useState(false);
  const [tab, setTab] = useState<Tab>("quotes");
  const [, setError] = useToastError();
  const current = list?.items.find((b) => b.current) ?? null;
  useEffect(() => { if (list && !list.current_id) setTab("imports"); }, [list]);

  const refresh = useCallback(() => {
    api.get<BatchList>("/sales-orders/batches").then((r) => setList(r.data)).catch((e) => setError(message(e, "Failed to load")));
  }, []);
  useEffect(refresh, [refresh]);

  const open = (id: string) =>
    api.get<Batch>(`/sales-orders/batches/${id}`).then((r) => setSelected(r.data)).catch((e) => setError(message(e, "Failed to load")));

  const submit = async (ev: FormEvent) => {
    ev.preventDefault();
    if (!files?.length) return;
    const form = new FormData();
    Array.from(files).forEach((f) => form.append("files", f));
    if (note.trim()) form.append("note", note.trim());
    setBusy(true);
    setError(null);
    try {
      const r = await api.post<Batch>("/sales-orders/import", form);
      setSelected(r.data);
      toast.success("Sales orders imported");
      setFiles(null);
      setNote("");
      (ev.target as HTMLFormElement).reset();
      refresh();
    } catch (e) {
      setError(message(e, "Import failed"));
    } finally {
      setBusy(false);
    }
  };

  const tabs: [Tab, string, number | null][] = [
    ["quotes", "Quotes", current?.counts.quotes ?? null], ["lines", "Order lines", current?.counts.lines ?? null],
    ["imports", "Imports", list?.items.length ?? null]];
  return (
    <section>
      <h2>Sales orders</h2>
      <p className="muted">
        The sales order CSV the purchase orders are matched against, as imported. Read only: a new export is a new import,
        and the newest import with order lines is the one in use.
      </p>
      {current ? (
        <p className="jd-inuse">
          <span className="src-dot ok" aria-hidden /> In use: import of {when(current.imported_at)}
          {current.note ? ` (${current.note})` : ""} · {current.counts.quotes ?? 0} quotes · {current.counts.lines ?? 0} order lines
        </p>
      ) : list ? (
        <p className="jd-inuse missing"><span className="src-dot missing" aria-hidden /> No sales orders in use yet: import the CSV on the Imports tab.</p>
      ) : null}

      <div className="rv-tabs jd-tabs" role="tablist" aria-label="Sales orders">
        {tabs.map(([t, label, n]) => (
          <button key={t} role="tab" aria-selected={tab === t} className={tab === t ? "on" : ""} onClick={() => setTab(t)}>
            {label}{n != null ? ` (${n})` : ""}
          </button>
        ))}
      </div>

      {tab === "quotes" && <QuotesTab hasData={!!current} />}
      {tab === "lines" && <LinesTab hasData={!!current} />}
      {tab === "imports" && (
        <div className="jd-imports">
          <form className="jd-upload" onSubmit={submit}>
            <input type="file" accept=".csv,text/csv" onChange={(e) => setFiles(e.target.files)} />
            <input type="text" placeholder="Note (optional), e.g. export of 17 Dec" value={note} maxLength={500}
                   onChange={(e) => setNote(e.target.value)} />
            <button type="submit" disabled={!files?.length || busy}>{busy ? "Importing…" : "Import file"}</button>
          </form>
          {list && (
            <details className="jd-tables">
              <summary>What the file needs</summary>
              <table className="fields"><tbody><tr>
                <th>sales orders</th>
                <td>required: <code>{list.layout.required.join(", ")}</code><br />
                  <span className="muted">all: {list.layout.all.join(", ")}</span></td>
              </tr></tbody></table>
            </details>
          )}
          <h3>Imports</h3>
          <div className="table-scroll">
            <table>
              <thead><tr><th>Imported</th><th>Status</th><th>Quotes</th><th>Lines</th><th>Issues</th><th>Note</th></tr></thead>
              <tbody>
                {list?.items.map((b) => (
                  <tr key={b.id} className={b.id === selected?.id ? "selected" : ""} onClick={() => open(b.id)}>
                    <td>{when(b.imported_at)}</td>
                    <td>
                      <span className={`badge ${b.status === "ready" ? "completed" : "failed"}`}>{b.status}</span>
                      {b.current && <span className="badge current">in use</span>}
                    </td>
                    <td>{b.counts.quotes ?? "–"}</td><td>{b.counts.lines ?? "–"}</td>
                    <td>{b.issue_count || ""}</td><td className="muted">{b.note}</td>
                  </tr>
                ))}
                {list && !list.items.length && <tr><td colSpan={6} className="muted">Nothing imported yet. Choose the CSV file above.</td></tr>}
              </tbody>
            </table>
          </div>
          {selected && (
            <div className="jd-detail">
              <h3>Import of {when(selected.imported_at)}</h3>
              <table className="fields">
                <thead><tr><th>File</th><th>Rows loaded</th><th>Rows skipped</th></tr></thead>
                <tbody>{selected.files.map((f, i) => <tr key={i}><td>{f.name}</td><td>{f.rows}</td><td>{f.skipped || ""}</td></tr>)}</tbody>
              </table>
              {selected.issues && selected.issues.length > 0 ? (
                <table className="fields">
                  <thead><tr><th>File</th><th>Line</th><th>Column</th><th>Problem</th></tr></thead>
                  <tbody>{selected.issues.map((i, k) => <tr key={k}><td>{i.file}</td><td>{i.line ?? ""}</td><td>{i.column ?? ""}</td><td>{i.message}</td></tr>)}</tbody>
                </table>
              ) : <p className="muted">No problems found.</p>}
            </div>
          )}
        </div>
      )}
    </section>
  );
}

function QuotesTab({ hasData }: { hasData: boolean }) {
  const [rows, setRows] = useState<Quote[] | null>(null);
  const [q, setQ] = useState("");
  const [open, setOpen] = useState<string | null>(null);
  const [detail, setDetail] = useState<QuoteDetail | null>(null);
  const [, setError] = useToastError();
  useEffect(() => {
    if (hasData) api.get<Quote[]>("/sales-orders/quotes").then((r) => setRows(r.data)).catch((e) => setError(message(e, "Failed to load quotes")));
  }, [hasData]);
  useEffect(() => {
    setDetail(null);
    if (open) api.get<QuoteDetail>(`/sales-orders/quotes/${open}`).then((r) => setDetail(r.data)).catch(() => setDetail(null));
  }, [open]);
  if (!hasData) return <p className="muted">No sales orders in use yet.</p>;
  const needle = q.trim().toUpperCase();
  const shown = (rows ?? []).filter((r) => !needle || r.quote_id.includes(needle));
  return (
    <div className="jd-jobs">
      <div className="jd-jobs-bar">
        <input type="search" value={q} onChange={(e) => setQ(e.target.value)} placeholder="Find a quote…" aria-label="Find a quote" />
        <span className="muted">{rows ? `${shown.length} of ${rows.length} quotes` : "Loading…"} · click a quote to see its order lines</span>
      </div>
      <div className="jd-table-card table-scroll">
        <table className="jd-jobs-table">
          <thead><tr><th>Quote</th><th className="num">Lines</th><th className="num">Order total</th><th>Terms</th><th>First date</th></tr></thead>
          <tbody>
            {shown.map((r) => (
              <FragmentRow key={r.quote_id} quote={r} open={open === r.quote_id} detail={open === r.quote_id ? detail : null}
                           onToggle={() => setOpen(open === r.quote_id ? null : r.quote_id)} />
            ))}
            {rows && !shown.length && <tr><td colSpan={5} className="muted">No quote matches “{q}”.</td></tr>}
          </tbody>
        </table>
      </div>
    </div>
  );
}

function FragmentRow({ quote: r, open, detail, onToggle }: { quote: Quote; open: boolean; detail: QuoteDetail | null; onToggle: () => void }) {
  return (
    <>
      <tr className={`jd-job ${open ? "open" : ""}`} onClick={onToggle} aria-expanded={open} tabIndex={0}
          onKeyDown={(e) => { if (e.key === "Enter" || e.key === " ") { e.preventDefault(); onToggle(); } }}>
        <td className="jd-jobno"><span className="jd-chevron" aria-hidden>›</span><strong>{r.quote_id}</strong></td>
        <td className="num">{r.lines}</td><td className="num">{money(r.total)}</td><td>{r.terms ?? "—"}</td><td>{r.first_date ?? "—"}</td>
      </tr>
      {open && (
        <tr className="jd-job-detail">
          <td colSpan={5}>
            {detail ? <LinesTable lines={detail.items} /> : <span className="muted">Loading…</span>}
          </td>
        </tr>
      )}
    </>
  );
}

function LinesTable({ lines }: { lines: Line[] }) {
  return (
    <table className="jd-simple">
      <thead><tr><th>Quote</th><th className="num">Line</th><th>Part</th><th className="num">Qty</th><th className="num">Unit price</th><th>Requested date</th><th>Terms</th></tr></thead>
      <tbody>
        {lines.map((l) => (
          <tr key={`${l.quote_id}-${l.line_no}`}>
            <td>{l.quote_id}</td><td className="num">{l.line_no}</td><td>{l.part_no}</td><td className="num">{l.qty}</td>
            <td className="num">{money(l.unit_price)}</td><td>{l.requested_date ?? "—"}</td><td>{l.terms ?? "—"}</td>
          </tr>
        ))}
        {!lines.length && <tr><td colSpan={7} className="muted">No lines.</td></tr>}
      </tbody>
    </table>
  );
}

function LinesTab({ hasData }: { hasData: boolean }) {
  const [rows, setRows] = useState<Line[] | null>(null);
  const [q, setQ] = useState("");
  const [, setError] = useToastError();
  useEffect(() => {
    if (!hasData) return;
    const t = setTimeout(() => {
      api.get<Line[]>("/sales-orders/lines", { params: q.trim() ? { q: q.trim() } : {} })
        .then((r) => setRows(r.data)).catch((e) => setError(message(e, "Failed to load")));
    }, 200);
    return () => clearTimeout(t);
  }, [hasData, q]);
  if (!hasData) return <p className="muted">No sales orders in use yet.</p>;
  return (
    <div className="jd-jobs">
      <div className="jd-jobs-bar">
        <input type="search" value={q} onChange={(e) => setQ(e.target.value)} placeholder="Find a quote or part…" aria-label="Find a quote or part" />
        <span className="muted">{rows ? `${rows.length} lines` : "Loading…"}</span>
      </div>
      <div className="jd-table-card table-scroll"><LinesTable lines={rows ?? []} /></div>
    </div>
  );
}
