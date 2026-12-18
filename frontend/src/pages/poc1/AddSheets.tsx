import { useEffect, useState } from "react";
import { useDocumentsErrorToast } from "../../hooks/useDocumentsErrorToast";
import { Link } from "react-router-dom";
import type { EngineInfo, EnginesOut } from "../../api/types";
import UploadPanel from "../../components/UploadPanel";
import { StatusTag } from "../../components/ui";
import { useDocumentPolling } from "../../hooks/useDocumentPolling";
import { useAppDispatch, useAppSelector } from "../../store";
import { fetchDocuments, select } from "../../store/documentsSlice";
import InboxSync from "./InboxSync";
import { docLabel, keyOf, useEngines } from "./RoutingDocuments";

const OCR_ONLY: EngineInfo = { id: "ocr", model: null, label: "OCR", available: true, detail: "" };

/** Engine radio group in the Upload panel head (mockup `.engine`). Offline engines stay selectable; the tooltip says why. */
function EngineRadios({ value, onChange, engines }: { value: string; onChange: (e: EngineInfo) => void; engines: EnginesOut | null }) {
  const list: EngineInfo[] = engines?.engines ?? [OCR_ONLY];
  return (
    <div className="row">
      <span className="cap">Extraction engine</span>
      <div className="engine" role="radiogroup" aria-label="Extraction engine">
        {list.map((e) => {
          const on = value === keyOf(e);
          return (
            <button
              key={keyOf(e)}
              type="button"
              role="radio"
              aria-checked={on}
              className={`${on ? "on" : ""}${e.available ? "" : " offline"}`}
              title={e.available ? e.label : `${e.label}: ${e.detail}`}
              onClick={() => onChange(e)}
            >
              {e.id === "vlm" ? "VLM" : "OCR"}
              {!e.available && " (offline)"}
            </button>
          );
        })}
      </div>
    </div>
  );
}

/** Step 2: get routing sheet scans in, by upload or from the shared folder, and watch them being read. */
export default function AddSheets() {
  const dispatch = useAppDispatch();
  const { items } = useAppSelector((s) => s.documents);
  useDocumentsErrorToast();
  useDocumentPolling();
  const engines = useEngines();
  const [choice, setChoice] = useState<EngineInfo>(OCR_ONLY);
  useEffect(() => {
    const first = engines?.engines.find((e) => e.id === engines.default);
    if (first) setChoice(first);
  }, [engines]);
  const recent = items.slice(0, 8);
  const reading = items.filter((d) => d.status === "pending" || d.status === "processing").length;

  return (
    <section className="p1add">
      <div className="page-head"><h2>Add routing sheets</h2></div>
      <p className="intro">
        Scans of the filled-in routing sheets (JPG, PNG or TIFF). Each one is read as soon as it arrives; files already
        added are skipped, damaged or empty files are rejected with the reason.
      </p>

      <div className="p1add-grid">
        <section className="panel flush">
          <div className="panel-head">
            <h3>Upload from this computer</h3>
            <EngineRadios value={keyOf(choice)} onChange={setChoice} engines={engines} />
          </div>
          <div className="panel-body">
            <UploadPanel engine={choice.id} model={choice.model} />
          </div>
        </section>
        <section className="panel flush">
          <div className="panel-head">
            <h3>Latest sheets</h3>
            <span className="small muted" aria-live="polite">{reading ? `${reading} being read…` : "all read"}</span>
          </div>
          <div className="tbl-wrap">
            <table className="tbl">
              <thead><tr><th>Document</th><th>Engine</th><th>Status</th><th className="right">Fields to review</th></tr></thead>
              <tbody>
                {recent.map((d) => (
                  <tr key={d.id}>
                    <td className="p1add-file">
                      <Link className="ulink" to="/poc1/documents" onClick={() => dispatch(select(d.id))}>{d.filename}</Link>
                    </td>
                    <td className="muted">{docLabel(d)}</td>
                    <td><StatusTag status={d.status} /></td>
                    <td className="right num">{d.extraction ? d.extraction.review_count : "—"}</td>
                  </tr>
                ))}
                {!recent.length && <tr><td colSpan={4} className="empty">Nothing added yet.</td></tr>}
              </tbody>
            </table>
          </div>
        </section>
      </div>

      <InboxSync embedded onSynced={() => dispatch(fetchDocuments())} />
    </section>
  );
}
