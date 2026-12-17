import { useCallback, useEffect, useMemo, useState } from "react";
import { useSearchParams } from "react-router-dom";
import { api } from "../../api/client";
import type { SheetCell, SheetCells } from "../../api/types";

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

  const Cell = ({ v }: { v: Val }) => (
    <td className={`cell ${v.needs_review ? "review" : ""} ${v.cell_id && v.cell_id === active ? "active" : ""} ${v.flags.includes("blank") ? "blank" : ""}`}
        onClick={() => v.cell_id && setActive(v.cell_id)} title={flagText(v.flags) || undefined} style={{ cursor: v.cell_id ? "pointer" : undefined }}>
      {v.value ?? (v.text || "")}
      {v.raw && v.raw !== String(v.value ?? "") && v.raw !== v.text && <div className="muted small">read “{v.raw}”</div>}
      {v.flags.filter((f) => f !== "blank" && f !== "normalized").length > 0 && <div className="muted small">{flagText(v.flags.filter((f) => f !== "normalized"))}</div>}
    </td>
  );

  return (
    <section>
      <div className="section-head"><h2>Check reading</h2><span className="muted">Amber cells need a person to look; click a value to see its box on the scan.</span></div>
      <div className="rv-grid" style={{ display: "grid", gridTemplateColumns: "minmax(200px, 260px) 1fr minmax(320px, 1fr)", gap: "1rem", alignItems: "start" }}>
        <div className="panel">
          <table>
            <thead><tr><th>PO</th><th>Status</th></tr></thead>
            <tbody>
              {docs.map((d) => (
                <tr key={d.id} className={d.id === selected ? "selected" : ""} onClick={() => setParams({ id: d.id })} style={{ cursor: "pointer" }}>
                  <td>{d.filename}</td>
                  <td><span className={`badge ${d.status}`}>{d.status}</span>{d.status === "completed" && d.review_count ? <span className="muted small"> {d.review_count} to check</span> : null}</td>
                </tr>
              ))}
              {!docs.length && <tr><td colSpan={2} className="muted">No purchase orders yet.</td></tr>}
            </tbody>
          </table>
        </div>
        <div className="panel">
          {err && <div className="error">{err}</div>}
          {!rec && !err && <p className="muted">{doc ? (doc.status === "completed" ? "Loading…" : `This PO is ${doc.status}.`) : "Choose a PO."}</p>}
          {rec && (
            <>
              <table className="ops">
                <thead><tr><th>PO no.</th><th>Quote no.</th><th>Date</th><th>Terms</th></tr></thead>
                <tbody><tr><Cell v={rec.header.po_no} /><Cell v={rec.header.quote_no} /><Cell v={rec.header.po_date} /><Cell v={rec.header.terms} /></tr></tbody>
              </table>
              <table className="ops" style={{ marginTop: ".75rem" }}>
                <thead><tr><th>Line</th><th>Part no.</th><th>Qty</th><th>Unit price</th><th>Requested date</th></tr></thead>
                <tbody>
                  {rec.lines.map((l) => (
                    <tr key={l.row}><td>{l.row}</td><Cell v={l.part_no} /><Cell v={l.qty} /><Cell v={l.unit_price} /><Cell v={l.requested_date} /></tr>
                  ))}
                </tbody>
              </table>
              {rec.notes && <p className="muted">Notes on the PO: {rec.notes}</p>}
              {rec.checks.map((c) => <div key={c.code + c.message} className="error">{c.message}</div>)}
            </>
          )}
        </div>
        <div className="panel">
          {doc && doc.width && doc.height ? (
            <svg viewBox={`0 0 ${doc.width} ${doc.height}`} style={{ width: "100%", height: "auto" }} role="img" aria-label={doc.filename}>
              <image href={`/api/v1/documents/${doc.id}/image`} x={0} y={0} width={doc.width} height={doc.height} />
              {poly && <polygon className="rq-cell" strokeWidth={5} points={poly.map((p) => p.join(",")).join(" ")} fill="rgba(255,200,0,.25)" stroke="#d97706" />}
            </svg>
          ) : <p className="muted">The scan shows once the PO is read.</p>}
        </div>
      </div>
    </section>
  );
}
