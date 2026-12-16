import { useState } from "react";
import type { DocumentDetail, DocumentSummary } from "../api/types";

const WRITER_COLORS = ["#2563eb", "#dc2626", "#16a34a", "#d97706", "#9333ea", "#0891b2"];
const color = (writer: number | null) => (writer ? WRITER_COLORS[(writer - 1) % WRITER_COLORS.length] : "#6b7280");

interface Props {
  summary: DocumentSummary;
  detail: DocumentDetail | null;
}

export default function DocumentViewer({ summary, detail }: Props) {
  const [writerFilter, setWriterFilter] = useState<number | null>(null);
  const done = summary.status === "completed" && detail;
  const lines = (detail?.lines ?? []).filter((l) => writerFilter === null || l.writer_id === writerFilter);
  const w = summary.width ?? 1;
  const h = summary.height ?? 1;

  return (
    <section>
      <h2>{summary.filename}</h2>
      <p className="muted">
        <span className={`badge ${summary.status}`}>{summary.status}</span>
        {summary.status === "completed" &&
          ` ${summary.line_count} lines · ${summary.writer_count} writer(s) · ${summary.review_count} need review · ${summary.processing_ms} ms`}
        {summary.error && ` ${summary.error}`}
      </p>

      <div className="viewer">
        <div className="canvas">
          <img src={`/api/v1/documents/${summary.id}/image`} alt={summary.filename} />
          {done && (
            <svg viewBox={`0 0 ${w} ${h}`} preserveAspectRatio="none">
              {lines.map((l) => (
                <polygon
                  key={l.id}
                  points={l.polygon.map((p) => p.join(",")).join(" ")}
                  fill={color(l.writer_id) + "22"}
                  stroke={color(l.writer_id)}
                  strokeWidth={Math.max(w, h) / 600}
                  strokeDasharray={l.needs_review ? `${Math.max(w, h) / 200}` : undefined}
                />
              ))}
            </svg>
          )}
        </div>

        {done && (
          <div className="lines">
            <div className="filters">
              <button className={writerFilter === null ? "on" : ""} onClick={() => setWriterFilter(null)}>All</button>
              {Array.from({ length: summary.writer_count }, (_, i) => i + 1).map((n) => (
                <button
                  key={n}
                  className={writerFilter === n ? "on" : ""}
                  style={{ borderColor: color(n) }}
                  onClick={() => setWriterFilter(n)}
                >
                  Writer {n}
                </button>
              ))}
            </div>
            <table>
              <thead>
                <tr><th>#</th><th>Writer</th><th>Text</th><th>Conf.</th></tr>
              </thead>
              <tbody>
                {lines.map((l) => (
                  <tr key={l.id} className={l.needs_review ? "review" : ""}>
                    <td>{l.position + 1}</td>
                    <td style={{ color: color(l.writer_id) }}>{l.writer_id ?? "–"}</td>
                    <td>{l.text}</td>
                    <td>{(l.confidence * 100).toFixed(0)}%</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
      </div>
    </section>
  );
}
