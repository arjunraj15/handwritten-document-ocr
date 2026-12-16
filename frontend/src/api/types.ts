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
