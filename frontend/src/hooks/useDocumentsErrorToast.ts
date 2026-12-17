import { useEffect } from "react";
import { toast } from "../components/Toast";
import { clearError } from "../store/documentsSlice";
import { useAppDispatch, useAppSelector } from "../store";

/** Moves the documents slice's error into a toast (then clears it). */
export function useDocumentsErrorToast() {
  const dispatch = useAppDispatch();
  const error = useAppSelector((s) => s.documents.error);
  useEffect(() => {
    if (error) {
      toast.error(error);
      dispatch(clearError());
    }
  }, [error, dispatch]);
}
