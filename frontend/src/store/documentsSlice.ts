import { createAsyncThunk, createSlice, type PayloadAction } from "@reduxjs/toolkit";
import { ApiError, api } from "../api/client";
import type { DocumentDetail, DocumentPage, DocumentSummary } from "../api/types";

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

export const uploadDocument = createAsyncThunk<DocumentSummary, File, { rejectValue: string }>(
  "documents/upload",
  async (file, { rejectWithValue }) => {
    try {
      const form = new FormData();
      form.append("file", file);
      return (await api.post<DocumentSummary>("/documents", form, { timeout: 120_000 })).data;
    } catch (e) {
      return rejectWithValue(message(e));
    }
  },
);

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
      })
      .addCase(uploadDocument.rejected, (s, a) => {
        s.uploading = false;
        s.error = a.payload ?? "Upload failed";
      })
      .addCase(deleteDocument.fulfilled, (s, a) => {
        s.items = s.items.filter((d) => d.id !== a.payload);
        s.total = Math.max(0, s.total - 1);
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
