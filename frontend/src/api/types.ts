export type DocumentStatus = "pending" | "processing" | "completed" | "failed";

export interface OcrLine {
  id: string;
  position: number;
  text: string;
  confidence: number;
  polygon: [number, number][];
  writer_id: number | null;
  needs_review: boolean;
}

export interface DocumentSummary {
  id: string;
  filename: string;
  status: DocumentStatus;
  error: string | null;
  width: number | null;
  height: number | null;
  line_count: number;
  review_count: number;
  writer_count: number;
  processing_ms: number | null;
  engine: EngineId;
  vlm_model: string | null;
  document_type: string | null;
  extraction: ExtractionSummary | null;
  created_at: string;
  completed_at: string | null;
}

export interface DocumentDetail extends DocumentSummary {
  lines: OcrLine[];
}

export interface DocumentPage {
  items: DocumentSummary[];
  total: number;
  limit: number;
  offset: number;
}

export type EngineId = "ocr" | "vlm";

export interface EngineInfo {
  id: EngineId;
  model: string | null; // VLM model name when id === "vlm"
  label: string;
  available: boolean;
  detail: string;
}

export interface EnginesOut {
  default: EngineId;
  engines: EngineInfo[];
}

export interface ExtractionSummary {
  engine?: EngineId;
  model?: string;
  vlm_ms?: number;
  form: string;
  table_rows: number;
  rotation_deg: number;
  warnings: string[];
  cell_count: number;
  review_count: number;
}

export interface SheetCell {
  id: string;
  position: number;
  section: "header" | "table" | "footer";
  field: string;
  row: number | null;
  text: string;
  confidence: number;
  needs_review: boolean;
  blank: boolean;
  flags: string[];
  polygon: [number, number][];
  ink_polygon: [number, number][] | null;
  writer_id: number | null;
  ocr_text: string;
  ocr_confidence: number | null;
  reread_text: string | null;
  reread_confidence: number | null;
  line_positions: number[];
}

export interface SheetCells {
  document_id: string;
  document_type: string | null;
  extraction: ExtractionSummary | null;
  cells: SheetCell[];
}
