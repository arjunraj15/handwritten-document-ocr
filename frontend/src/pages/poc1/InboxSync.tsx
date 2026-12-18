import { useCallback, useEffect, useState } from "react";
import { toast, useToastError } from "../../components/Toast";
import { api } from "../../api/client";
import { ReviewerPicker, errText, fmtTime, useReviewer } from "./review";
import { Alert, Icon, Spinner, Tag, type Tone } from "../../components/ui";

interface RunResult { file: string; size_bytes: number; modified: string; result: "ACCEPT" | "DUPLICATE" | "REJECT"; reason: string;
  document_id?: string; moved_to?: string }
interface Run { id: string; folder: string; triggered_by: string; started_at: string; found: number; new: number;
  duplicates: number; rejected: number; results: RunResult[] }
interface Status { folder: string | null; available: boolean; reason: string | null; move_files: boolean;
  waiting: { file: string; size_bytes: number }[]; rejected_earlier: string[]; last_run: Run | null }

const size = (b: number) => (b >= 1048576 ? `${(b / 1048576).toFixed(1)} MB` : `${Math.ceil(b / 1024)} KB`);
const RESULT_TEXT = { ACCEPT: "Queued for reading", DUPLICATE: "Duplicate, skipped", REJECT: "Rejected" };
const RESULT_TONE: Record<RunResult["result"], Tone> = { ACCEPT: "green", DUPLICATE: "gray", REJECT: "red" };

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
      <button type="button" className="btn primary" onClick={run} disabled={busy} aria-busy={busy}>
        {busy ? <><Spinner /> Fetching…</> : <><Icon name="refresh" size={14} /> Fetch new documents</>}
      </button>
    </span>
  );
}

/** Drawer showing the file from the watched folder (fetched through the api client so auth applies). */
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
    <>
      <div className="p1sync-drawer-back" onClick={onClose} aria-hidden />
      <aside className="p1sync-drawer" role="dialog" aria-modal="true" aria-label={`Preview of ${item.file}`}>
        <div className="p1sync-drawer-head">
          <div className="p1sync-drawer-title">
            <h3>{item.file}</h3>
            <p className="small muted">{size(item.size_bytes)} · {RESULT_TEXT[item.result]}</p>
            <p className="small muted">{item.reason}{item.moved_to ? ` · moved to ${item.moved_to}` : ""}</p>
          </div>
          <button type="button" className="p1sync-close" onClick={onClose} aria-label="Close preview" autoFocus>✕</button>
        </div>
        <div className="p1sync-drawer-body">
          {err && <Alert tone="warn">{err}</Alert>}
          {!err && !url && <span className="row muted"><Spinner /> Loading…</span>}
          {url && !broken && (isPdf
            ? <iframe src={url} title={item.file} />
            : <img src={url} alt={item.file} onError={() => setBroken(true)} />)}
          {url && broken && (
            <Alert tone="bad"><span>This file cannot be displayed: {item.reason}. <a className="ulink" href={url} download={item.file}>Download the file as it is</a></span></Alert>
          )}
        </div>
      </aside>
    </>
  );
}

/** The shared-folder sync. `embedded`: shown inside the Add sheets step (panel heading instead of a page title). */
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
  const waiting = status?.waiting.length ?? 0;

  return (
    <section className={`p1sync${embedded ? " embedded" : ""}`}>
      {!embedded && <div className="page-head"><h2>Inbox sync</h2></div>}
      {preview && <FilePreview item={preview} onClose={() => setPreview(null)} />}
      <section className="panel flush">
        <div className="panel-head">
          <h3 className="p1sync-title"><Icon name="folder" /> Fetch from the shared folder</h3>
          <div className="row">
            <ReviewerPicker {...reviewer} />
            {status?.available && <FetchButton onDone={(r) => { setShown(r); load(); onSynced?.(); }} />}
          </div>
        </div>
        <div className="panel-body">
          {status && (
            <div className="kpis p1sync-kpis">
              <div className={`kpi${status.available ? "" : " bad"}`}>
                <span className="cap">Watched folder</span>
                <span className="mono p1sync-folder">{status.folder ?? "not set"}</span>
                <span className="kpi-note">
                  {status.available
                    ? status.move_files ? "Files are moved to processed/ or failed/ after a sync" : "Read only: files are left in place; duplicates are skipped by content (sha256)"
                    : `Not available: ${status.reason}. Set INTAKE_DIR to the shared folder.`}
                </span>
              </div>
              <div className="kpi">
                <span className="cap">Last sync</span>
                <span className="kpi-val p1sync-when">{status.last_run ? fmtTime(status.last_run.started_at) : "never"}</span>
                <span className="kpi-note">{status.last_run ? `by ${status.last_run.triggered_by}` : ""}</span>
              </div>
              <div className={`kpi${waiting ? " warn" : ""}`}>
                <span className="cap">Waiting in folder</span>
                <span className="kpi-val">{waiting}</span>
                <span className="kpi-note">{status.rejected_earlier.length ? `${status.rejected_earlier.length} rejected earlier, still there` : "new files"}</span>
              </div>
            </div>
          )}

          {status && waiting > 0 && (
            <p className="small muted p1sync-waiting">Waiting: {status.waiting.map((w) => `${w.file} (${size(w.size_bytes)})`).join(", ")}</p>
          )}

          {current && (
            <>
              <div className="row p1sync-subhead">
                <h4>Sync of {fmtTime(current.started_at)}</h4>
                <span className="small muted">{current.found} found · {current.new} new · {current.duplicates} duplicate · {current.rejected} rejected</span>
              </div>
              <div className="panel flush p1sync-inner">
                <div className="tbl-wrap">
                  <table className="tbl">
                    <thead><tr><th>File</th><th>Size</th><th>Modified</th><th>Result</th><th>Why</th></tr></thead>
                    <tbody>
                      {current.results.map((r) => (
                        <tr key={r.file} className={preview?.file === r.file ? "sel" : ""}>
                          <td className="p1sync-file"><button type="button" className="ulink" onClick={() => setPreview(r)} title="Show the document">{r.file}</button></td>
                          <td className="num muted">{size(r.size_bytes)}</td>
                          <td className="muted">{fmtTime(r.modified)}</td>
                          <td><Tag tone={RESULT_TONE[r.result]}>{RESULT_TEXT[r.result]}</Tag></td>
                          <td className="small muted">{r.reason}{r.moved_to ? ` · moved to ${r.moved_to}` : ""}</td>
                        </tr>
                      ))}
                      {!current.results.length && <tr><td colSpan={5} className="empty">No files in the folder.</td></tr>}
                    </tbody>
                  </table>
                </div>
              </div>
            </>
          )}

          <h4 className="p1sync-history">Sync history</h4>
          <div className="panel flush p1sync-inner">
            <div className="tbl-wrap">
              <table className="tbl">
                <thead><tr><th>Time</th><th>Triggered by</th><th className="right">Found</th><th className="right">New</th><th className="right">Duplicate</th><th className="right">Rejected</th></tr></thead>
                <tbody>
                  {runs.map((r) => {
                    const sel = r.id === current?.id;
                    return (
                      <tr key={r.id} className={`click${sel ? " sel" : ""}`} onClick={() => setShown(r)} tabIndex={0} aria-selected={sel}
                        onKeyDown={(e) => { if (e.key === "Enter" || e.key === " ") { e.preventDefault(); setShown(r); } }}>
                        <td>{fmtTime(r.started_at)}</td><td>{r.triggered_by}</td>
                        <td className="right num">{r.found}</td><td className="right num">{r.new}</td>
                        <td className="right num">{r.duplicates}</td><td className="right num">{r.rejected}</td>
                      </tr>
                    );
                  })}
                  {!runs.length && <tr><td colSpan={6} className="empty">No syncs yet.</td></tr>}
                </tbody>
              </table>
            </div>
          </div>
        </div>
      </section>
    </section>
  );
}
