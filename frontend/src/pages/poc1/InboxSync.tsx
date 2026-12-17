import { useCallback, useEffect, useState } from "react";
import { toast, useToastError } from "../../components/Toast";
import { api } from "../../api/client";
import { ReviewerPicker, errText, fmtTime, useReviewer } from "./review";

interface RunResult { file: string; size_bytes: number; modified: string; result: "ACCEPT" | "DUPLICATE" | "REJECT"; reason: string;
  document_id?: string; moved_to?: string }
interface Run { id: string; folder: string; triggered_by: string; started_at: string; found: number; new: number;
  duplicates: number; rejected: number; results: RunResult[] }
interface Status { folder: string | null; available: boolean; reason: string | null; move_files: boolean;
  waiting: { file: string; size_bytes: number }[]; rejected_earlier: string[]; last_run: Run | null }

const size = (b: number) => (b >= 1048576 ? `${(b / 1048576).toFixed(1)} MB` : `${Math.ceil(b / 1024)} KB`);
const RESULT_TEXT = { ACCEPT: "Queued for reading", DUPLICATE: "Duplicate, skipped", REJECT: "Rejected" };

/** "Fetch new documents": runs a sync as the chosen reviewer. Used here and on the dashboard. */
export function FetchButton({ onDone }: { onDone: (run: Run) => void }) {
  const reviewer = useReviewer();
  const [busy, setBusy] = useState(false);
  const [, setError] = useToastError();
  const run = async () => {
    setError(null);
    if (!reviewer.name) return setError("Choose your name on the Review queue or Inbox sync page first.");
    setBusy(true);
    try {
      const r = await api.post<Run>("/intake/sync", { triggered_by: reviewer.name });
      const d = r.data;
      toast.success(d.found === 0 ? "Sync finished: no files in the folder"
        : `Sync finished: ${d.new} new, ${d.duplicates} duplicate, ${d.rejected} rejected`);
      onDone(r.data);
    } catch (e) {
      setError(errText(e, "Sync failed"));
    } finally {
      setBusy(false);
    }
  };
  return (
    <span className="fetch">
      <button onClick={run} disabled={busy}>{busy ? "Fetching…" : "Fetch new documents"}</button>
    </span>
  );
}

/** Side panel showing the file from the watched folder (fetched through the api client so auth applies). */
function FilePreview({ item, onClose }: { item: RunResult; onClose: () => void }) {
  const [url, setUrl] = useState<string | null>(null);
  const [err, setErr] = useState<string | null>(null);
  const [broken, setBroken] = useState(false);
  const isPdf = /\.pdf$/i.test(item.file);

  useEffect(() => {
    let made: string | null = null;
    let live = true;
    setUrl(null); setErr(null); setBroken(false);
    const tryName = (name: string) => api.get<Blob>("/intake/file", { params: { name }, responseType: "blob" });
    const first = item.moved_to ?? item.file;
    tryName(first)
      .catch((e) => (first !== item.file ? tryName(item.file) : Promise.reject(e)))
      .then((r) => { if (live) { made = URL.createObjectURL(r.data); setUrl(made); } })
      .catch((e) => live && setErr(errText(e, "Could not load the file (it may have been moved or removed from the folder)")));
    return () => { live = false; if (made) URL.revokeObjectURL(made); };
  }, [item.file, item.moved_to]);

  useEffect(() => {
    const onKey = (e: KeyboardEvent) => e.key === "Escape" && onClose();
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [onClose]);

  return (
    <aside className="file-preview" role="complementary" aria-label={`Preview of ${item.file}`}>
      <div className="file-preview-head">
        <strong className="mono">{item.file}</strong>
        <button onClick={onClose} aria-label="Close preview">✕</button>
      </div>
      <div className="muted small">
        {size(item.size_bytes)} · <span className={`intake ${item.result}`}>{RESULT_TEXT[item.result]}</span>
      </div>
      <p className="muted small">{item.reason}</p>
      <div className="file-preview-body">
        {err && <div className="error">{err}</div>}
        {!err && !url && <span className="muted">Loading…</span>}
        {url && !broken && (isPdf
          ? <iframe src={url} title={item.file} />
          : <img src={url} alt={item.file} onError={() => setBroken(true)} />)}
        {url && broken && (
          <div className="error">This file cannot be displayed: {item.reason}. <a href={url} download={item.file}>Download the file as it is</a></div>
        )}
      </div>
    </aside>
  );
}

/** The shared-folder sync. `embedded`: shown inside the Add sheets step (smaller heading). */
export default function InboxSync({ embedded = false, onSynced }: { embedded?: boolean; onSynced?: () => void }) {
  const reviewer = useReviewer();
  const [status, setStatus] = useState<Status | null>(null);
  const [runs, setRuns] = useState<Run[]>([]);
  const [shown, setShown] = useState<Run | null>(null);
  const [, setError] = useToastError();

  const load = useCallback(() => {
    api.get<Status>("/intake/status").then((r) => setStatus(r.data)).catch((e) => setError(errText(e, "Failed to load")));
    api.get<Run[]>("/intake/runs").then((r) => setRuns(r.data)).catch(() => undefined);
  }, []);
  useEffect(load, [load]);
  const [preview, setPreview] = useState<RunResult | null>(null);
  const current = shown ?? status?.last_run ?? null;

  return (
    <section>
      {preview && <FilePreview item={preview} onClose={() => setPreview(null)} />}
      <div className="section-head">
        {embedded ? <h3>Fetch from the shared folder</h3> : <h2>Inbox sync</h2>}
        <ReviewerPicker {...reviewer} />
        {status?.available && <FetchButton onDone={(r) => { setShown(r); load(); onSynced?.(); }} />}
      </div>
      {status && (
        <div className="kpis">
          <div className="kpi wide">
            <span className="muted">Watched folder</span>
            <strong className="mono">{status.folder ?? "not set"}</strong>
            <span className="muted small">
              {status.available
                ? status.move_files ? "Files are moved to processed/ or failed/ after a sync" : "Read only: files are left in place; duplicates are skipped by content (sha256)"
                : `Not available: ${status.reason}. Set INTAKE_DIR to the shared folder.`}
            </span>
          </div>
          <div className="kpi">
            <span className="muted">Last sync</span>
            <strong className="kpi-value small">{status.last_run ? fmtTime(status.last_run.started_at) : "never"}</strong>
            <span className="muted small">{status.last_run ? `by ${status.last_run.triggered_by}` : ""}</span>
          </div>
          <div className="kpi">
            <span className="muted">Waiting in folder</span>
            <strong className="kpi-value">{status.waiting.length}</strong>
            <span className="muted small">{status.rejected_earlier.length ? `${status.rejected_earlier.length} rejected earlier, still there` : "new files"}</span>
          </div>
        </div>
      )}

      {status && status.waiting.length > 0 && (
        <p className="muted">Waiting: {status.waiting.map((w) => `${w.file} (${size(w.size_bytes)})`).join(", ")}</p>
      )}

      {current && (
        <div className="panel">
          <div className="panel-head">
            <strong>Sync of {fmtTime(current.started_at)}</strong>
            <span className="muted">{current.found} found · {current.new} new · {current.duplicates} duplicate · {current.rejected} rejected</span>
          </div>
          <div className="table-scroll">
            <table>
              <thead><tr><th>File</th><th>Size</th><th>Modified</th><th>Result</th><th>Why</th></tr></thead>
              <tbody>
                {current.results.map((r) => (
                  <tr key={r.file} className={preview?.file === r.file ? "selected" : ""}>
                    <td><button className="link-btn" onClick={() => setPreview(r)} title="Show the document">{r.file}</button></td><td>{size(r.size_bytes)}</td><td>{fmtTime(r.modified)}</td>
                    <td><span className={`intake ${r.result}`}>{RESULT_TEXT[r.result]}</span></td>
                    <td className="muted">{r.reason}{r.moved_to ? ` · moved to ${r.moved_to}` : ""}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </div>
      )}

      <div className="panel">
        <div className="panel-head"><strong>Sync history</strong></div>
        <table>
          <thead><tr><th>Time</th><th>Triggered by</th><th>Found</th><th>New</th><th>Duplicate</th><th>Rejected</th></tr></thead>
          <tbody>
            {runs.map((r) => (
              <tr key={r.id} className={r.id === current?.id ? "selected" : ""} onClick={() => setShown(r)}>
                <td>{fmtTime(r.started_at)}</td><td>{r.triggered_by}</td><td>{r.found}</td><td>{r.new}</td>
                <td>{r.duplicates}</td><td>{r.rejected}</td>
              </tr>
            ))}
            {!runs.length && <tr><td colSpan={6} className="muted">No syncs yet.</td></tr>}
          </tbody>
        </table>
      </div>
    </section>
  );
}
