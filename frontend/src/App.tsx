import { useEffect } from "react";
import DocumentList from "./components/DocumentList";
import DocumentViewer from "./components/DocumentViewer";
import UploadPanel from "./components/UploadPanel";
import { clearError, fetchDocument, fetchDocuments } from "./store/documentsSlice";
import { useAppDispatch, useAppSelector } from "./store";

const POLL_MS = 2500;

export default function App() {
  const dispatch = useAppDispatch();
  const { items, selectedId, selected, error } = useAppSelector((s) => s.documents);

  useEffect(() => {
    dispatch(fetchDocuments());
  }, [dispatch]);

  const selectedSummary = items.find((d) => d.id === selectedId);
  const inFlight = items.some((d) => d.status === "pending" || d.status === "processing");

  // Poll the list while anything is queued/processing.
  useEffect(() => {
    if (!inFlight) return;
    const t = setInterval(() => dispatch(fetchDocuments()), POLL_MS);
    return () => clearInterval(t);
  }, [inFlight, dispatch]);

  // Load line detail once the selected document finishes (or when selected).
  const status = selectedSummary?.status;
  useEffect(() => {
    if (selectedId && (status === "completed" || status === "failed")) dispatch(fetchDocument(selectedId));
  }, [selectedId, status, dispatch]);

  return (
    <div className="layout">
      <aside>
        <h1>Handwriting OCR</h1>
        <UploadPanel />
        <DocumentList />
      </aside>
      <main>
        {error && (
          <div className="error" role="alert" onClick={() => dispatch(clearError())}>
            {error} (click to dismiss)
          </div>
        )}
        {selectedSummary ? (
          <DocumentViewer summary={selectedSummary} detail={selected} />
        ) : (
          <p className="muted">Upload or select a document.</p>
        )}
      </main>
    </div>
  );
}
