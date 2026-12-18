import { FormEvent, useCallback, useEffect, useState } from "react";
import { toast, useToastError } from "../../components/Toast";
import { ApiError, api } from "../../api/client";
import { Pill, SearchBox, Spinner, StatusTag } from "../../components/ui";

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
const NOTE_MAX = 500;

/** The sales order CSV the POs are matched against: data from outside the application, so its own top-bar section. */
export default function SalesOrders() {
  const [list, setList] = useState<BatchList | null>(null);
  const [selected, setSelected] = useState<Batch | null>(null);
  const [files, setFiles] = useState<FileList | null>(null);
  const [note, setNote] = useState("");
  const [busy, setBusy] = useState(false);
  const [touched, setTouched] = useState(false);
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

  // Client-side check of the chosen file (presentation only; the request is unchanged).
  const names = files ? Array.from(files).map((f) => f.name) : [];
  const bad = names.filter((n) => !/\.csv$/i.test(n));
  const fileErr = touched && !names.length ? "Choose a CSV file." : bad.length ? `Only .csv files can be imported: ${bad.join(", ")}` : "";
  const canImport = names.length > 0 && !bad.length;

  const submit = async (ev: FormEvent) => {
    ev.preventDefault();
    setTouched(true);
    if (!files?.length || !canImport || busy) return;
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
      setTouched(false);
      (ev.target as HTMLFormElement).reset();
      refresh();
    } catch (e) {
      setError(message(e, "Import failed"));
    } finally {
      setBusy(false);
    }
  };

  const tabs: [Tab, string, number][] = [
    ["quotes", "Quotes", current ? current.counts.quotes ?? 0 : 0], ["lines", "Order lines", current ? current.counts.lines ?? 0 : 0],
    ["imports", "Imports", list?.items.length ?? 0]];
  return (
    <section className="so-page">
      <div className="page-head"><h2>Sales orders</h2></div>
      <p className="intro">
        The sales order CSV the purchase orders are matched against, as imported. Read only: a new export is a new import,
        and the newest import with order lines is the one in use.
      </p>
      {current ? (
        <p className="row so-inuse">
          <span className="src-dot ok" aria-hidden /> In use: import of {when(current.imported_at)}
          {current.note ? ` (${current.note})` : ""} · {current.counts.quotes ?? 0} quotes · {current.counts.lines ?? 0} order lines
        </p>
      ) : list ? (
        <p className="row so-inuse"><span className="src-dot missing" aria-hidden /> No sales orders in use yet: import the CSV on the Imports tab.</p>
      ) : null}

      <div className="tabs" role="tablist" aria-label="Sales orders">
        {tabs.map(([t, label, n]) => (
          <button key={t} type="button" role="tab" aria-selected={tab === t} className={tab === t ? "on" : ""} onClick={() => setTab(t)}>
            {label} ({n})
          </button>
        ))}
      </div>

      {tab === "quotes" && <QuotesTab hasData={!!current} />}
      {tab === "lines" && <LinesTab hasData={!!current} />}
      {tab === "imports" && (
        <div className="so-imports">
          <section className="panel flush">
            <div className="panel-head"><h3>New import</h3></div>
            <div className="panel-body">
              <form className="so-form" onSubmit={submit} noValidate>
                <div className="field">
                  <label className="field-label" htmlFor="so-files">CSV file</label>
                  <input id="so-files" type="file" accept=".csv,text/csv" className={`so-file${fileErr ? " invalid" : ""}`}
                         aria-invalid={!!fileErr} aria-describedby={fileErr ? "so-ferr" : undefined}
                         onChange={(e) => { setFiles(e.target.files); setTouched(true); }} />
                  {fileErr ? <span className="field-msg err" id="so-ferr" role="alert">{fileErr}</span>
                    : names.length ? <span className="field-msg ok">✓ Ready to import</span> : null}
                </div>
                <div className="field">
                  <label className="field-label" htmlFor="so-note">Note</label>
                  <input id="so-note" type="text" placeholder="Note (optional), e.g. export of 17 Dec" value={note} maxLength={NOTE_MAX}
                         onChange={(e) => setNote(e.target.value)} />
                  <span className="small subtle">{note.length}/{NOTE_MAX}</span>
                </div>
                <div className="field">
                  <span className="field-label" aria-hidden>&nbsp;</span>
                  <button type="submit" className="btn primary" disabled={busy} aria-disabled={!canImport}
                          title={canImport ? undefined : "Choose a .csv file first"}>
                    {busy ? <><Spinner /> Importing…</> : "Import file"}
                  </button>
                </div>
              </form>
              {list && (
                <details className="so-needs">
                  <summary className="small b">What the file needs</summary>
                  <div className="tbl-wrap">
                    <table className="tbl"><tbody><tr>
                      <td className="b nowrap">sales orders</td>
                      <td className="small"><span className="muted">required:</span> <span className="mono">{list.layout.required.join(", ")}</span><br />
                        <span className="muted">all:</span> <span className="mono">{list.layout.all.join(", ")}</span></td>
                    </tr></tbody></table>
                  </div>
                </details>
              )}
            </div>
          </section>

          <h3 className="so-h3">Imports</h3>
          <section className="panel flush">
            <div className="tbl-wrap">
              <table className="tbl">
                <thead><tr><th>Imported</th><th>Status</th><th className="right">Quotes</th><th className="right">Lines</th><th className="right">Issues</th><th>Note</th></tr></thead>
                <tbody>
                  {list?.items.map((b) => (
                    <tr key={b.id} className={`click${b.id === selected?.id ? " sel" : ""}`} onClick={() => open(b.id)} tabIndex={0}
                        aria-selected={b.id === selected?.id}
                        onKeyDown={(e) => { if (e.key === "Enter" || e.key === " ") { e.preventDefault(); open(b.id); } }}>
                      <td className="nowrap">{when(b.imported_at)}</td>
                      <td className="nowrap">
                        <StatusTag status={b.status} />
                        {b.current && <> <Pill tone="green">in use</Pill></>}
                      </td>
                      <td className="right num">{b.counts.quotes ?? "–"}</td><td className="right num">{b.counts.lines ?? "–"}</td>
                      <td className={`right num${b.issue_count ? " red" : ""}`}>{b.issue_count}</td>
                      <td className="small muted">{b.note || "—"}</td>
                    </tr>
                  ))}
                  {list && !list.items.length && <tr><td colSpan={6} className="empty">Nothing imported yet. Choose the CSV file above.</td></tr>}
                  {!list && <tr><td colSpan={6} className="empty"><Spinner /> Loading…</td></tr>}
                </tbody>
              </table>
            </div>
          </section>

          {selected && (
            <section className="panel flush so-detail">
              <div className="panel-head">
                <h3>Import of {when(selected.imported_at)}</h3>
                <button type="button" className="btn sm ghost" onClick={() => setSelected(null)} aria-label="Close import details">✕</button>
              </div>
              <div className="panel-body stack">
                <div className="tbl-wrap">
                  <table className="tbl">
                    <thead><tr><th>File</th><th className="right">Rows loaded</th><th className="right">Rows skipped</th></tr></thead>
                    <tbody>{selected.files.map((f, i) => (
                      <tr key={i}><td className="mono">{f.name}</td><td className="right num">{f.rows}</td><td className="right num">{f.skipped}</td></tr>
                    ))}</tbody>
                  </table>
                </div>
                {selected.issues && selected.issues.length > 0 ? (
                  <div className="tbl-wrap">
                    <table className="tbl">
                      <thead><tr><th>File</th><th className="right">Line</th><th>Column</th><th>Problem</th></tr></thead>
                      <tbody>{selected.issues.map((i, k) => (
                        <tr key={k}><td className="mono">{i.file}</td><td className="num">{i.line ?? ""}</td><td className="mono">{i.column ?? ""}</td><td>{i.message}</td></tr>
                      ))}</tbody>
                    </table>
                  </div>
                ) : <p className="muted small">No problems found.</p>}
              </div>
            </section>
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
  if (!hasData) return <section className="panel flush"><div className="empty">No sales orders in use yet.</div></section>;
  const needle = q.trim().toUpperCase();
  const shown = (rows ?? []).filter((r) => !needle || r.quote_id.includes(needle));
  return (
    <>
      <div className="so-bar">
        <SearchBox id="so-q" value={q} onChange={setQ} placeholder="Find a quote…" />
        <span className="small muted">{rows ? `${shown.length} of ${rows.length} quotes` : "Loading…"} · click a quote to see its order lines</span>
      </div>
      <section className="panel flush">
        <div className="tbl-wrap">
          <table className="tbl">
            <thead><tr><th>Quote</th><th className="right">Lines</th><th className="right">Order total</th><th>Terms</th><th>First date</th></tr></thead>
            <tbody>
              {shown.map((r) => (
                <FragmentRow key={r.quote_id} quote={r} open={open === r.quote_id} detail={open === r.quote_id ? detail : null}
                             onToggle={() => setOpen(open === r.quote_id ? null : r.quote_id)} />
              ))}
              {rows && !shown.length && <tr><td colSpan={5} className="empty">No quote matches “{q}”.</td></tr>}
              {!rows && <tr><td colSpan={5} className="empty"><Spinner /> Loading…</td></tr>}
            </tbody>
          </table>
        </div>
      </section>
    </>
  );
}

function FragmentRow({ quote: r, open, detail, onToggle }: { quote: Quote; open: boolean; detail: QuoteDetail | null; onToggle: () => void }) {
  return (
    <>
      <tr className={`click${open ? " open sel" : ""}`} onClick={onToggle} aria-expanded={open} tabIndex={0}
          onKeyDown={(e) => { if (e.key === "Enter" || e.key === " ") { e.preventDefault(); onToggle(); } }}>
        <td className="nowrap"><span className="chev" aria-hidden>▶</span><b className="mono">{r.quote_id}</b></td>
        <td className="right num">{r.lines}</td><td className="right num">{money(r.total)}</td><td>{r.terms ?? "—"}</td><td className="nowrap">{r.first_date ?? "—"}</td>
      </tr>
      {open && (
        <tr>
          <td colSpan={5} className="expand">
            <div className="panel-body">
              {detail ? <div className="tbl-wrap so-inner"><LinesTable lines={detail.items} /></div> : <span className="small muted"><Spinner /> Loading…</span>}
            </div>
          </td>
        </tr>
      )}
    </>
  );
}

function LinesTable({ lines, loading }: { lines: Line[]; loading?: boolean }) {
  return (
    <table className="tbl">
      <thead><tr><th>Quote</th><th className="right">Line</th><th>Part</th><th className="right">Qty</th><th className="right">Unit price</th><th>Requested date</th><th>Terms</th></tr></thead>
      <tbody>
        {lines.map((l) => (
          <tr key={`${l.quote_id}-${l.line_no}`}>
            <td className="mono">{l.quote_id}</td><td className="right num">{l.line_no}</td><td className="mono">{l.part_no}</td><td className="right num">{l.qty}</td>
            <td className="right num">{money(l.unit_price)}</td><td className="nowrap">{l.requested_date ?? "—"}</td><td>{l.terms ?? "—"}</td>
          </tr>
        ))}
        {!lines.length && <tr><td colSpan={7} className="empty">{loading ? <><Spinner /> Loading…</> : "No lines."}</td></tr>}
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
  if (!hasData) return <section className="panel flush"><div className="empty">No sales orders in use yet.</div></section>;
  return (
    <>
      <div className="so-bar">
        <SearchBox id="so-lq" value={q} onChange={setQ} placeholder="Find a quote or part…" />
        <span className="small muted">{rows ? `${rows.length} lines` : "Loading…"}</span>
      </div>
      <section className="panel flush"><div className="tbl-wrap"><LinesTable lines={rows ?? []} loading={!rows} /></div></section>
    </>
  );
}
