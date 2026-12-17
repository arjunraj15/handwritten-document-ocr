import { useEffect } from "react";
import { fetchDocument, fetchDocuments } from "../store/documentsSlice";
import { useAppDispatch, useAppSelector } from "../store";

const POLL_MS = 2500;

/** Load the document list, poll it while anything is queued, and load the selected document. */
export function useDocumentPolling() {
  const dispatch = useAppDispatch();
  const { items, selectedId } = useAppSelector((s) => s.documents);

  useEffect(() => {
    dispatch(fetchDocuments());
  }, [dispatch]);

  const inFlight = items.some((d) => d.status === "pending" || d.status === "processing");
  useEffect(() => {
    if (!inFlight) return;
    const t = setInterval(() => dispatch(fetchDocuments()), POLL_MS);
    return () => clearInterval(t);
  }, [inFlight, dispatch]);

  const status = items.find((d) => d.id === selectedId)?.status;
  useEffect(() => {
    if (selectedId && (status === "completed" || status === "failed")) dispatch(fetchDocument(selectedId));
  }, [selectedId, status, dispatch]);
}
