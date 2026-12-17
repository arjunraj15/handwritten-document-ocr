import { useEffect, useState } from "react";
import { api } from "../api/client";
import type { DocumentDetail, DocumentSummary } from "../api/types";

const LINE_COLOR = "#2563eb";
const REVIEW_COLOR = "#dc2626";

interface Props {
  summary: DocumentSummary;
  detail: DocumentDetail | null;
}

type Tab = "lines" | "json";

export default function DocumentViewer({ summary, detail }: Props) {
  const [tab, setTab] = useState<Tab>("lines");
  const [record, setRecord] = useState<unknown>(null);
  const [recordError, setRecordError] = useState<string | null>(null);
  const [copied, setCopied] = useState(false);
  const done = summary.status === "completed" && detail;
  const isSheet = summary.document_type === "routing_sheet";
  const lines = detail?.lines ?? [];
  const w = summary.width ?? 1;
  const h = summary.height ?? 1;

  // Routing sheets: the extracted record (typed fields + checks). Other documents: the OCR result.
  useEffect(() => {
    setRecord(null);
    setRecordError(null);
    if (!isSheet || summary.status !== "completed") return;
    let live = true;
    api
      .get(`/documents/${summary.id}/record`)
      .then((r) => live && setRecord(r.data))
      .catch((e: Error) => live && setRecordError(e.message));
    return () => {
      live = false;
    };
  }, [summary.id, summary.status, isSheet]);

  const json = isSheet ? record : detail;
  const text = json ? JSON.stringify(json, null, 2) : "";
  const baseName = summary.filename.replace(/\.[^.]+$/, "");

  const copy = async () => {
    await navigator.clipboard.writeText(text);
    setCopied(true);
    setTimeout(() => setCopied(false), 1500);
  };

  const download = () => {
    const url = URL.createObjectURL(new Blob([text], { type: "application/json" }));
    const a = document.createElement("a");
    a.href = url;
    a.download = `${baseName}${isSheet ? ".record" : ".ocr"}.json`;
    a.click();
    URL.revokeObjectURL(url);
  };

  return (
    <section>
      <h2>{summary.filename}</h2>
      <p className="muted">
        <span className={`badge ${summary.status}`}>{summary.status}</span>
        {summary.status === "completed" &&
          ` ${summary.line_count} lines · ${summary.review_count} need review · ${summary.processing_ms} ms`}
        {summary.error && ` ${summary.error}`}
      </p>

      <div className="viewer">
        <div className="canvas">
          <img src={`/api/v1/documents/${summary.id}/image`} alt={summary.filename} />
          {done && (
            <svg viewBox={`0 0 ${w} ${h}`} preserveAspectRatio="none">
              {lines.map((l) => {
                const c = l.needs_review ? REVIEW_COLOR : LINE_COLOR;
                return (
                  <polygon
                    key={l.id}
                    points={l.polygon.map((p) => p.join(",")).join(" ")}
                    fill={c + "22"}
                    stroke={c}
                    strokeWidth={Math.max(w, h) / 600}
                    strokeDasharray={l.needs_review ? `${Math.max(w, h) / 200}` : undefined}
                  />
                );
              })}
            </svg>
          )}
        </div>

        {done && (
          <div className="lines">
            <div className="filters">
              <button className={tab === "lines" ? "on" : ""} onClick={() => setTab("lines")}>Lines</button>
              <button className={tab === "json" ? "on" : ""} onClick={() => setTab("json")}>
                {isSheet ? "Extracted JSON" : "OCR JSON"}
              </button>
              {tab === "json" && json != null && (
                <>
                  <button onClick={copy}>{copied ? "Copied" : "Copy"}</button>
                  <button onClick={download}>Download</button>
                </>
              )}
            </div>

            {tab === "lines" && (
              <table>
                <thead>
                  <tr><th>#</th><th>Text</th><th>Conf.</th></tr>
                </thead>
                <tbody>
                  {lines.map((l) => (
                    <tr key={l.id} className={l.needs_review ? "review" : ""}>
                      <td>{l.position + 1}</td>
                      <td>{l.text}</td>
                      <td>{(l.confidence * 100).toFixed(0)}%</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            )}

            {tab === "json" &&
              (recordError ? (
                <p className="error">{recordError}</p>
              ) : json == null ? (
                <p className="muted">Loading…</p>
              ) : (
                <pre className="json-view">{text}</pre>
              ))}
          </div>
        )}
      </div>
    </section>
  );
}
