import { useCallback, useEffect, useRef, useState } from "react";
import { Link } from "react-router-dom";
import { api } from "../../api/client";
import { toast, useToastError } from "../../components/Toast";
import { errText, fmtTime } from "../poc1/review";
import { Icon, Spinner, StatusTag, Tag, type Tone } from "../../components/ui";
import { ReviewerPicker2, announce2, useReviewer2 } from "./shared";

interface Doc { id: string; filename: string; status: string; review_count: number; created_at: string; source?: string }
interface Page { items: Doc[]; total: number }
interface RunResult { file: string; size_bytes: number; result: "ACCEPT" | "DUPLICATE" | "REJECT"; reason: string }
interface Run { id: string; started_at: string; triggered_by: string; found: number; new: number; duplicates: number; rejected: number; results: RunResult[] }
interface Status { folder: string | null; available: boolean; reason: string | null; waiting: { file: string; size_bytes: number }[]; last_run: Run | null }
const RESULT_TEXT = { ACCEPT: "Queued for reading", DUPLICATE: "Duplicate, skipped", REJECT: "Rejected" };
const RESULT_TONE: Record<RunResult["result"], Tone> = { ACCEPT: "green", DUPLICATE: "gray", REJECT: "red" };
const kb = (b: number) => (b >= 1048576 ? `${(b / 1048576).toFixed(1)} MB` : `${Math.ceil(b / 1024)} KB`);

/** Step 1: get purchase order scans in, by upload or from the shared folder, and watch them being read. */
export default function AddPos() {
  const reviewer = useReviewer2();
  const [docs, setDocs] = useState<Doc[]>([]);
  const [status, setStatus] = useState<Status | null>(null);
  const [run, setRun] = useState<Run | null>(null);
  const [busy, setBusy] = useState(false);
  const [uploading, setUploading] = useState(0);
  const [over, setOver] = useState(false);
  const [, setError] = useToastError();
  const input = useRef<HTMLInputElement>(null);

  const load = useCallback(() => {
    api.get<Page>("/purchase-orders", { params: { limit: 12 } }).then((r) => setDocs(r.data.items)).catch(() => undefined);
    api.get<Status>("/purchase-orders/intake/status").then((r) => setStatus(r.data)).catch(() => undefined);
  }, []);
  useEffect(load, [load]);
  const reading = docs.filter((d) => d.status === "pending" || d.status === "processing").length;
  useEffect(() => { if (!reading) return; const t = window.setInterval(() => { load(); announce2(); }, 3000); return () => window.clearInterval(t); }, [reading, load]);

  const upload = async (files: FileList | null) => {
    if (!files) return;
    setError(null);
    for (const f of Array.from(files)) {
      const body = new FormData();
      body.append("file", f);
      setUploading((n) => n + 1);
      try {
        await api.post("/purchase-orders", body, { params: { engine: "ocr" } });
        toast.success(`${f.name} added`);
      } catch (e) {
        setError(`${f.name}: ${errText(e, "upload failed")}`);
      } finally {
        setUploading((n) => n - 1);
      }
    }
    if (input.current) input.current.value = "";
    load(); announce2();
  };

  const sync = async () => {
    if (!reviewer.name) return setError("Choose your name first (Reviewer).");
    setBusy(true);
    try {
      const r = await api.post<Run>("/purchase-orders/intake/sync", { triggered_by: reviewer.name });
      setRun(r.data);
      toast.success(r.data.found === 0 ? "Sync finished: no files in the folder"
        : `Sync finished: ${r.data.new} new, ${r.data.duplicates} duplicate, ${r.data.rejected} rejected`);
      load(); announce2();
    } catch (e) {
      setError(errText(e, "Sync failed"));
    } finally {
      setBusy(false);
    }
  };
  const shown = run ?? status?.last_run ?? null;

  return (
    <section className="p2-add">
      <div className="page-head"><h2>Add purchase orders</h2></div>
      <p className="intro">
        Scans of typed customer purchase orders (JPG, PNG or TIFF), read with the local OCR as soon as they arrive. Files already added
        are skipped; damaged or empty files are rejected with the reason.
      </p>
      <div className="p2-add-grid">
        <section className="panel flush">
          <div className="panel-head"><h3>Upload from this computer</h3><span className="small muted">Read with OCR</span></div>
          <div className="panel-body">
            <label
              className={`drop${over ? " over" : ""}`}
              onDragOver={(e) => { e.preventDefault(); setOver(true); }}
              onDragLeave={() => setOver(false)}
              onDrop={(e) => { e.preventDefault(); setOver(false); upload(e.dataTransfer.files); }}
            >
              <Icon name="upload" size={26} />
              <b>{uploading ? <span className="row"><Spinner /> Uploading…</span> : "Drop images here or choose files"}</b>
              <span className="small muted">PNG, JPG, TIFF, BMP or WebP · several at once</span>
              <input ref={input} type="file" multiple accept="image/png,image/jpeg,image/tiff,image/bmp,image/webp"
                aria-label="Choose purchase order scans to upload" onChange={(e) => upload(e.target.files)} />
            </label>
          </div>
        </section>
        <section className="panel flush">
          <div className="panel-head"><h3>Latest POs</h3><span className="small muted" aria-live="polite">{reading ? `${reading} being read…` : "all read"}</span></div>
          <div className="tbl-wrap">
            <table className="tbl">
              <thead><tr><th>Document</th><th>Status</th><th className="right">Fields to review</th></tr></thead>
              <tbody>
                {docs.map((d) => (
                  <tr key={d.id}>
                    <td><Link className="link" to={`/poc2/reading?id=${d.id}`}>{d.filename}</Link></td>
                    <td><StatusTag status={d.status} /></td>
                    <td className="right num">{d.status === "completed" ? d.review_count : "—"}</td>
                  </tr>
                ))}
                {!docs.length && <tr><td colSpan={3} className="empty">Nothing added yet.</td></tr>}
              </tbody>
            </table>
          </div>
        </section>
      </div>

      <section className="panel flush p2-add-fetch">
        <div className="panel-head">
          <h3><Icon name="folder" /> Fetch from the shared folder</h3>
          <div className="row">
            <ReviewerPicker2 {...reviewer} />
            <button className="btn primary" onClick={sync} disabled={busy || !status?.available}
              title={status && !status.available ? `Shared folder not available: ${status.reason}` : undefined}>
              {busy ? <><Spinner /> Fetching…</> : "Fetch new POs"}
            </button>
          </div>
        </div>
        <div className="panel-body">
          {status && (
            <p className="small muted">
              Folder <span className="mono">{status.folder ?? "not set"}</span>
              {status.available ? ` · ${status.waiting.length} waiting` : ` · not available: ${status.reason}. Set PO_INTAKE_DIR to the shared folder.`}
            </p>
          )}
          {shown ? (
            <>
              <div className="row p2-add-run"><h4>Sync of {fmtTime(shown.started_at)}</h4><span className="small muted">{shown.found} found · {shown.new} new · {shown.duplicates} duplicate · {shown.rejected} rejected</span></div>
              <div className="tbl-wrap">
                <table className="tbl">
                  <thead><tr><th>File</th><th>Size</th><th>Result</th><th>Why</th></tr></thead>
                  <tbody>
                    {shown.results.map((r) => (
                      <tr key={r.file}><td>{r.file}</td><td className="num muted">{kb(r.size_bytes)}</td><td><Tag tone={RESULT_TONE[r.result]}>{RESULT_TEXT[r.result]}</Tag></td><td className="small muted">{r.reason}</td></tr>
                    ))}
                    {!shown.results.length && <tr><td colSpan={4} className="empty">No files in the folder.</td></tr>}
                  </tbody>
                </table>
              </div>
            </>
          ) : status && <p className="small muted p2-add-none">No sync yet.</p>}
        </div>
      </section>
    </section>
  );
}
