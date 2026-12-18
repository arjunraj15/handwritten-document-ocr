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
    <div className="wb">
      <aside className="wb-aside" aria-label="Documents">
        <h1>Handwriting OCR</h1>
        <UploadPanel />
        <div>
          <div className="cap wb-cap">Documents · {items.length}</div>
          <DocumentList />
        </div>
      </aside>
      <main className="wb-main">
        {selectedSummary ? (
          <DocumentViewer summary={selectedSummary} detail={selected} />
        ) : (
          <div className="empty wb-none">Upload or select a document.</div>
        )}
      </main>
    </div>
  );
}
