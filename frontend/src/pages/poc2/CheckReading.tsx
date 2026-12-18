import { useCallback, useEffect, useMemo, useState, type KeyboardEvent } from "react";
import { useSearchParams } from "react-router-dom";
import { api } from "../../api/client";
import type { SheetCell, SheetCells } from "../../api/types";
import { Alert, Empty, PageHead, StatusTag } from "../../components/ui";

interface Doc { id: string; filename: string; status: string; review_count: number; width: number | null; height: number | null }
interface Val { value: string | number | null; text: string; raw: string; confidence: number; needs_review: boolean; flags: string[]; cell_id: string | null }
interface Rec {
  header: Record<"po_no" | "quote_no" | "po_date" | "terms", Val>;
  lines: ({ row: number } & Record<"part_no" | "qty" | "unit_price" | "requested_date", Val>)[];
  notes: string; checks: { code: string; message: string }[]; needs_review: boolean;
}
const FLAG_TEXT: Record<string, string> = {
  lookalike_fixed: "look-alike character fixed", unexpected_format: "unexpected format", struck_through: "crossed out", correction: "correction",
  ditto: "ditto mark", unparsed: "could not be read as a value", low_confidence: "low confidence", readings_disagree: "two readings differ",
  low_contrast: "faint ink", smudged: "smudged", unread_ink: "ink but unreadable", normalized: "written another way", format_fixed: "format fixed",
};
const flagText = (f: string[]) => f.filter((x) => x !== "blank").map((x) => FLAG_TEXT[x] ?? x).join(", ");
const stem = (name: string) => name.replace(/\.[^.]+$/, "");
const onKey = (fn: () => void) => (e: KeyboardEvent) => { if (e.key === "Enter" || e.key === " ") { e.preventDefault(); fn(); } };
const pts = (p: [number, number][]) => p.map((q) => q.join(",")).join(" ");

/** Step 2: what was read from each PO, next to the scan. Every value links to its box on the scan. */
export default function CheckReading() {
  const [params, setParams] = useSearchParams();
  const [docs, setDocs] = useState<Doc[]>([]);
  const [rec, setRec] = useState<Rec | null>(null);
  const [cells, setCells] = useState<SheetCell[]>([]);
  const [active, setActive] = useState<string | null>(null);
  const [err, setErr] = useState<string | null>(null);
  const selected = params.get("id") ?? docs[0]?.id ?? null;
  const doc = docs.find((d) => d.id === selected) ?? null;

  const loadDocs = useCallback(() => { api.get<{ items: Doc[] }>("/purchase-orders", { params: { limit: 200 } }).then((r) => setDocs(r.data.items)).catch(() => undefined); }, []);
  useEffect(loadDocs, [loadDocs]);
  useEffect(() => {
    if (!selected || doc?.status !== "completed") { setRec(null); setCells([]); return; }
    setErr(null); setActive(null);
    api.get<Rec>(`/purchase-orders/${selected}/record`).then((r) => setRec(r.data)).catch(() => setErr("Could not load the record"));
    api.get<SheetCells>(`/documents/${selected}/cells`).then((r) => setCells(r.data.cells)).catch(() => setCells([]));
  }, [selected, doc?.status]);

  const byId = useMemo(() => Object.fromEntries(cells.map((c) => [c.id, c])), [cells]);
  const box = active ? byId[active] : null;
  const poly = box ? (box.ink_polygon ?? box.polygon) : null;

  // Every value in the record that has a box on the scan, so the scan shows them all (amber where a person must look).
  const values = useMemo(() => {
    if (!rec) return [] as Val[];
    const h = rec.header;
    return [h.po_no, h.quote_no, h.po_date, h.terms, ...rec.lines.flatMap((l) => [l.part_no, l.qty, l.unit_price, l.requested_date])];
  }, [rec]);

  const Value = ({ v }: { v: Val }) => {
    const shown = v.value ?? (v.text || "");
    const flags = v.flags.filter((f) => f !== "blank" && f !== "normalized");
    const review = v.needs_review || flags.length > 0;
    const sel = !!v.cell_id && v.cell_id === active;
    const pick = () => v.cell_id && setActive(v.cell_id);
    return (
      <>
        <span className={`${review ? "v-review" : "v-click"}${sel ? " v-sel" : ""}${v.cell_id ? "" : " no-box"}`}
              onClick={pick} onKeyDown={v.cell_id ? onKey(pick) : undefined}
              role={v.cell_id ? "button" : undefined} tabIndex={v.cell_id ? 0 : undefined} aria-pressed={v.cell_id ? sel : undefined}
              title={flagText(v.flags) || undefined}>
          {shown === "" ? "—" : shown}
        </span>
        {v.raw && v.raw !== String(v.value ?? "") && v.raw !== v.text && <span className="raw">read “{v.raw}”</span>}
        {flags.length > 0 && <span className="raw">{flagText(flags)}</span>}
      </>
    );
  };

  return (
    <section className="p2-reading">
      <PageHead title="Check reading" sub="Amber cells need a person to look; click a value to see its box on the scan." />
      <div className="reading-grid">
        <section className="panel flush">
          <div className="tbl-wrap">
            <table className="tbl">
              <thead><tr><th>PO</th><th>Status</th></tr></thead>
              <tbody>
                {docs.map((d) => {
                  const pick = () => setParams({ id: d.id });
                  return (
                    <tr key={d.id} className={`click${d.id === selected ? " sel" : ""}`} onClick={pick} onKeyDown={onKey(pick)}
                        tabIndex={0} aria-selected={d.id === selected}>
                      <td><b>{stem(d.filename)}</b><div className="small muted">{d.filename}</div></td>
                      <td>
                        <StatusTag status={d.status} />
                        {d.status === "completed" && d.review_count ? <div className="small to-check">{d.review_count} to check</div> : null}
                      </td>
                    </tr>
                  );
                })}
                {!docs.length && <tr><td colSpan={2}><Empty>No purchase orders yet.</Empty></td></tr>}
              </tbody>
            </table>
          </div>
        </section>

        <section className="panel flush sticky">
          <div className="panel-body">
            {doc && doc.status === "completed" && doc.width && doc.height ? (
              <div className="scan">
                <svg viewBox={`0 0 ${doc.width} ${doc.height}`} role="img" aria-label={`Scan of ${doc.filename}`}>
                  <image href={`/api/v1/documents/${doc.id}/image`} x={0} y={0} width={doc.width} height={doc.height} />
                  {values.map((v) => {
                    const c = v.cell_id ? byId[v.cell_id] : null;
                    if (!c || c.id === active) return null;
                    return (
                      <polygon key={c.id} className={`poly ${v.needs_review ? "review" : "ghost"}`} points={pts(c.polygon)}
                               onClick={() => setActive(c.id)}><title>{String(v.value ?? v.text ?? "")}</title></polygon>
                    );
                  })}
                  {poly && <polygon className="poly active" points={pts(poly)} />}
                </svg>
              </div>
            ) : <Empty>The scan shows once the PO is read.</Empty>}
          </div>
        </section>

        <section className="panel flush">
          <div className="panel-body">
            {err && <Alert tone="bad">{err}</Alert>}
            {!rec && !err && <Empty>{doc ? (doc.status === "completed" ? "Loading…" : `This PO is ${doc.status}.`) : "Choose a PO."}</Empty>}
            {rec && (
              <>
                <div className="tbl-wrap">
                  <table className="tbl">
                    <thead><tr><th>PO no.</th><th>Quote no.</th><th>Date</th><th>Terms</th></tr></thead>
                    <tbody><tr>
                      <td><Value v={rec.header.po_no} /></td><td><Value v={rec.header.quote_no} /></td>
                      <td><Value v={rec.header.po_date} /></td><td><Value v={rec.header.terms} /></td>
                    </tr></tbody>
                  </table>
                </div>
                <div className="tbl-wrap gap">
                  <table className="tbl">
                    <thead><tr><th className="right">Line</th><th>Part no.</th><th className="right">Qty</th><th className="right">Unit price</th><th>Requested date</th></tr></thead>
                    <tbody>
                      {rec.lines.map((l) => (
                        <tr key={l.row}>
                          <td className="num">{l.row}</td>
                          <td className="mono"><Value v={l.part_no} /></td>
                          <td className="right num"><Value v={l.qty} /></td>
                          <td className="right num"><Value v={l.unit_price} /></td>
                          <td><Value v={l.requested_date} /></td>
                        </tr>
                      ))}
                    </tbody>
                  </table>
                </div>
                {rec.notes && <p className="small gap"><span className="muted">Notes on the PO:</span> {rec.notes}</p>}
                {rec.checks.map((c) => <div key={c.code + c.message} className="gap"><Alert tone="bad">{c.message}</Alert></div>)}
              </>
            )}
          </div>
        </section>
      </div>
    </section>
  );
}
