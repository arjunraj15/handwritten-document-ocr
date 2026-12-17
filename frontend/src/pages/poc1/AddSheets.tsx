import { useEffect, useState } from "react";
import { useDocumentsErrorToast } from "../../hooks/useDocumentsErrorToast";
import { Link } from "react-router-dom";
import type { EngineInfo } from "../../api/types";
import UploadPanel from "../../components/UploadPanel";
import { useDocumentPolling } from "../../hooks/useDocumentPolling";
import { useAppDispatch, useAppSelector } from "../../store";
import { fetchDocuments, select } from "../../store/documentsSlice";
import InboxSync from "./InboxSync";
import { EngineSwitch, docLabel, keyOf, useEngines } from "./RoutingDocuments";

/** Step 2: get routing sheet scans in, by upload or from the shared folder, and watch them being read. */
export default function AddSheets() {
  const dispatch = useAppDispatch();
  const { items } = useAppSelector((s) => s.documents);
  useDocumentsErrorToast();
  useDocumentPolling();
  const engines = useEngines();
  const [choice, setChoice] = useState<EngineInfo>({ id: "ocr", model: null, label: "OCR", available: true, detail: "" });
  useEffect(() => {
    const first = engines?.engines.find((e) => e.id === engines.default);
    if (first) setChoice(first);
  }, [engines]);
  const recent = items.slice(0, 8);
  const reading = items.filter((d) => d.status === "pending" || d.status === "processing").length;

  return (
    <section>
      <div className="section-head"><h2>Add routing sheets</h2></div>
      <p className="muted">
        Scans of the filled-in routing sheets (JPG, PNG or TIFF). Each one is read as soon as it arrives; files already
        added are skipped, damaged or empty files are rejected with the reason.
      </p>

      <div className="add-grid">
        <div className="panel">
          <div className="panel-head"><h3>Upload from this computer</h3></div>
          <EngineSwitch value={keyOf(choice)} onChange={setChoice} engines={engines} />
          <UploadPanel engine={choice.id} model={choice.model} />
        </div>
        <div className="panel">
          <div className="panel-head">
            <h3>Latest sheets</h3>
            <span className="muted">{reading ? `${reading} being read…` : "all read"}</span>
          </div>
          <table>
            <thead><tr><th>Document</th><th>Engine</th><th>Status</th><th>Fields to review</th></tr></thead>
            <tbody>
              {recent.map((d) => (
                <tr key={d.id}>
                  <td><Link to="/poc1/documents" onClick={() => dispatch(select(d.id))}>{d.filename}</Link></td>
                  <td>{docLabel(d)}</td>
                  <td><span className={`badge ${d.status}`}>{d.status}</span></td>
                  <td>{d.extraction ? d.extraction.review_count : ""}</td>
                </tr>
              ))}
              {!recent.length && <tr><td colSpan={4} className="muted">Nothing added yet.</td></tr>}
            </tbody>
          </table>
        </div>
      </div>

      <div className="panel">
        <InboxSync embedded onSynced={() => dispatch(fetchDocuments())} />
      </div>
    </section>
  );
}
