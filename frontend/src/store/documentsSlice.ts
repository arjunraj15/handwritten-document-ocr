import { createAsyncThunk, createSlice, type PayloadAction } from "@reduxjs/toolkit";
import { toast } from "../components/Toast";
import { ApiError, api } from "../api/client";
import type { DocumentDetail, DocumentPage, DocumentSummary, EngineId } from "../api/types";

interface DocumentsState {
  items: DocumentSummary[];
  total: number;
  selectedId: string | null;
  selected: DocumentDetail | null;
  listLoading: boolean;
  uploading: boolean;
  error: string | null;
}

const initialState: DocumentsState = {
  items: [],
  total: 0,
  selectedId: null,
  selected: null,
  listLoading: false,
  uploading: false,
  error: null,
};

const message = (e: unknown) => (e instanceof ApiError ? e.message : "Unexpected error");

export const fetchDocuments = createAsyncThunk<DocumentPage, void, { rejectValue: string }>(
  "documents/fetchAll",
  async (_, { rejectWithValue }) => {
    try {
      return (await api.get<DocumentPage>("/documents", { params: { limit: 50 } })).data;
    } catch (e) {
      return rejectWithValue(message(e));
    }
  },
);

export const fetchDocument = createAsyncThunk<DocumentDetail, string, { rejectValue: string }>(
  "documents/fetchOne",
  async (id, { rejectWithValue }) => {
    try {
      return (await api.get<DocumentDetail>(`/documents/${id}`)).data;
    } catch (e) {
      return rejectWithValue(message(e));
    }
  },
);

export const uploadDocument = createAsyncThunk<
  DocumentSummary,
  File | { file: File; engine?: EngineId; model?: string | null },
  { rejectValue: string }
>(
  "documents/upload",
  async (arg, { rejectWithValue }) => {
    const { file, engine, model } = arg instanceof File ? { file: arg, engine: undefined, model: undefined } : arg;
    try {
      const form = new FormData();
      form.append("file", file);
      const params = engine ? { engine, ...(engine === "vlm" && model ? { model } : {}) } : undefined;
      return (await api.post<DocumentSummary>("/documents", form, { params, timeout: 120_000 })).data;
    } catch (e) {
      return rejectWithValue(message(e));
    }
  },
);

/** Queue a finished document again, optionally with the other extraction workflow. */
export const reprocessDocument = createAsyncThunk<
  DocumentSummary,
  { id: string; engine: EngineId; model?: string | null },
  { rejectValue: string }
>("documents/reprocess", async ({ id, engine, model }, { rejectWithValue }) => {
  try {
    const params = { engine, ...(engine === "vlm" && model ? { model } : {}) };
    return (await api.post<DocumentSummary>(`/documents/${id}/reprocess`, null, { params })).data;
  } catch (e) {
    return rejectWithValue(message(e));
  }
});

export const deleteDocument = createAsyncThunk<string, string, { rejectValue: string }>(
  "documents/delete",
  async (id, { rejectWithValue }) => {
    try {
      await api.delete(`/documents/${id}`);
      return id;
    } catch (e) {
      return rejectWithValue(message(e));
    }
  },
);

const slice = createSlice({
  name: "documents",
  initialState,
  reducers: {
    select(state, action: PayloadAction<string | null>) {
      state.selectedId = action.payload;
      if (action.payload !== state.selected?.id) state.selected = null;
    },
    clearError(state) {
      state.error = null;
    },
  },
  extraReducers: (b) => {
    b.addCase(fetchDocuments.pending, (s) => {
      s.listLoading = true;
    })
      .addCase(fetchDocuments.fulfilled, (s, a) => {
        s.listLoading = false;
        s.items = a.payload.items;
        s.total = a.payload.total;
      })
      .addCase(fetchDocuments.rejected, (s, a) => {
        s.listLoading = false;
        s.error = a.payload ?? "Failed to load documents";
      })
      .addCase(fetchDocument.fulfilled, (s, a) => {
        if (a.payload.id === s.selectedId) s.selected = a.payload;
      })
      .addCase(fetchDocument.rejected, (s, a) => {
        s.error = a.payload ?? "Failed to load document";
      })
      .addCase(uploadDocument.pending, (s) => {
        s.uploading = true;
        s.error = null;
      })
      .addCase(uploadDocument.fulfilled, (s, a) => {
        s.uploading = false;
        s.items.unshift(a.payload);
        s.total += 1;
        s.selectedId = a.payload.id;
        s.selected = null;
        toast.success(`${a.payload.filename} uploaded, reading started`);
      })
      .addCase(uploadDocument.rejected, (s, a) => {
        s.uploading = false;
        s.error = a.payload ?? "Upload failed";
      })
      .addCase(reprocessDocument.fulfilled, (s, a) => {
        s.items = s.items.map((d) => (d.id === a.payload.id ? a.payload : d));
        if (s.selected?.id === a.payload.id) s.selected = null;
        toast.success(`Re-reading ${a.payload.filename}`);
      })
      .addCase(reprocessDocument.rejected, (s, a) => {
        s.error = a.payload ?? "Could not re-run the document";
      })
      .addCase(deleteDocument.fulfilled, (s, a) => {
        s.items = s.items.filter((d) => d.id !== a.payload);
        s.total = Math.max(0, s.total - 1);
        toast.success("Document deleted");
        if (s.selectedId === a.payload) {
          s.selectedId = null;
          s.selected = null;
        }
      })
      .addCase(deleteDocument.rejected, (s, a) => {
        s.error = a.payload ?? "Delete failed";
      });
  },
});

export const { select, clearError } = slice.actions;
export default slice.reducer;
