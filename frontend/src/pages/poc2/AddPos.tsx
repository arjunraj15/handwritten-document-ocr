import { useCallback, useEffect, useRef, useState } from "react";
import { Link } from "react-router-dom";
import { api } from "../../api/client";
import { toast, useToastError } from "../../components/Toast";
import { errText, fmtTime } from "../poc1/review";
import { ReviewerPicker2, announce2, useReviewer2 } from "./shared";

interface Doc { id: string; filename: string; status: string; review_count: number; created_at: string; source?: string }
interface Page { items: Doc[]; total: number }
interface RunResult { file: string; size_bytes: number; result: "ACCEPT" | "DUPLICATE" | "REJECT"; reason: string }
interface Run { id: string; started_at: string; triggered_by: string; found: number; new: number; duplicates: number; rejected: number; results: RunResult[] }
interface Status { folder: string | null; available: boolean; reason: string | null; waiting: { file: string; size_bytes: number }[]; last_run: Run | null }
const RESULT_TEXT = { ACCEPT: "Queued for reading", DUPLICATE: "Duplicate, skipped", REJECT: "Rejected" };
const kb = (b: number) => (b >= 1048576 ? `${(b / 1048576).toFixed(1)} MB` : `${Math.ceil(b / 1024)} KB`);

/** Step 1: get purchase order scans in, by upload or from the shared folder, and watch them being read. */
export default function AddPos() {
  const reviewer = useReviewer2();
  const [docs, setDocs] = useState<Doc[]>([]);
  const [status, setStatus] = useState<Status | null>(null);
  const [run, setRun] = useState<Run | null>(null);
  const [busy, setBusy] = useState(false);
  const [uploading, setUploading] = useState(0);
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
    <section>
      <div className="section-head"><h2>Add purchase orders</h2></div>
      <p className="muted">
        Scans of handwritten customer purchase orders (JPG, PNG or TIFF), read with the local OCR as soon as they arrive. Files already added
        are skipped; damaged or empty files are rejected with the reason.
      </p>
      <div className="add-grid">
        <div className="panel">
          <div className="panel-head"><h3>Upload from this computer</h3></div>
          <div className="upload" onDragOver={(e) => e.preventDefault()} onDrop={(e) => { e.preventDefault(); upload(e.dataTransfer.files); }}>
            <input ref={input} type="file" multiple accept="image/png,image/jpeg,image/tiff,image/bmp,image/webp" onChange={(e) => upload(e.target.files)} />
            <p>{uploading ? "Uploading…" : "Drop images here or choose files"}</p>
          </div>
        </div>
        <div className="panel">
          <div className="panel-head"><h3>Latest POs</h3><span className="muted">{reading ? `${reading} being read…` : "all read"}</span></div>
          <table>
            <thead><tr><th>Document</th><th>Status</th><th>Fields to review</th></tr></thead>
            <tbody>
              {docs.map((d) => (
                <tr key={d.id}>
                  <td><Link to={`/poc2/reading?id=${d.id}`}>{d.filename}</Link></td>
                  <td><span className={`badge ${d.status}`}>{d.status}</span></td>
                  <td>{d.status === "completed" ? d.review_count : ""}</td>
                </tr>
              ))}
              {!docs.length && <tr><td colSpan={3} className="muted">Nothing added yet.</td></tr>}
            </tbody>
          </table>
        </div>
      </div>

      <div className="panel">
        <div className="section-head">
          <h3>Fetch from the shared folder</h3>
          <ReviewerPicker2 {...reviewer} />
          {status?.available && <button onClick={sync} disabled={busy}>{busy ? "Fetching…" : "Fetch new POs"}</button>}
        </div>
        {status && (
          <p className="muted">
            Folder <span className="mono">{status.folder ?? "not set"}</span>
            {status.available ? ` · ${status.waiting.length} waiting` : ` · not available: ${status.reason}. Set PO_INTAKE_DIR to the shared folder.`}
          </p>
        )}
        {shown && (
          <>
            <p><strong>Sync of {fmtTime(shown.started_at)}</strong> <span className="muted">{shown.found} found · {shown.new} new · {shown.duplicates} duplicate · {shown.rejected} rejected</span></p>
            <div className="table-scroll">
              <table>
                <thead><tr><th>File</th><th>Size</th><th>Result</th><th>Why</th></tr></thead>
                <tbody>
                  {shown.results.map((r) => (
                    <tr key={r.file}><td>{r.file}</td><td>{kb(r.size_bytes)}</td><td><span className={`intake ${r.result}`}>{RESULT_TEXT[r.result]}</span></td><td className="muted">{r.reason}</td></tr>
                  ))}
                </tbody>
              </table>
            </div>
          </>
        )}
      </div>
    </section>
  );
}
