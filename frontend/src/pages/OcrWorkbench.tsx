import DocumentList from "../components/DocumentList";
import { useDocumentsErrorToast } from "../hooks/useDocumentsErrorToast";
import DocumentViewer from "../components/DocumentViewer";
import UploadPanel from "../components/UploadPanel";
import { useDocumentPolling } from "../hooks/useDocumentPolling";
import { useAppSelector } from "../store";

/** Generic OCR upload + viewer (the original single-page app). */
export default function OcrWorkbench() {
  const { items, selectedId, selected } = useAppSelector((s) => s.documents);
  useDocumentsErrorToast();
  useDocumentPolling();
  const selectedSummary = items.find((d) => d.id === selectedId);

  return (
    <div className="layout">
      <aside>
        <h1>Handwriting OCR</h1>
        <UploadPanel />
        <DocumentList />
      </aside>
      <main>
        {selectedSummary ? (
          <DocumentViewer summary={selectedSummary} detail={selected} />
        ) : (
          <p className="muted">Upload or select a document.</p>
        )}
      </main>
    </div>
  );
}
