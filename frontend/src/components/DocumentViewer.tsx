import { useEffect, useMemo, useRef, useState, type ReactNode } from "react";
import { api } from "../api/client";
import type { DocumentDetail, DocumentSummary } from "../api/types";
import { Empty, Icon, Spinner, StatusTag, Tabs, Tag } from "./ui";

/** Syntax-coloured JSON (keys, strings, numbers), as in the mockup's dark code block. */
function highlightJson(text: string): ReactNode[] {
  const out: ReactNode[] = [];
  const re = /("(?:\\.|[^"\\])*")(\s*:)?|(-?\d+(?:\.\d+)?(?:[eE][+-]?\d+)?)/g;
  let last = 0;
  let m: RegExpExecArray | null;
  let i = 0;
  while ((m = re.exec(text))) {
    if (m.index > last) out.push(text.slice(last, m.index));
    if (m[1] != null) {
      out.push(<span key={i++} className={m[2] ? "k" : "s"}>{m[1]}</span>);
      if (m[2]) out.push(m[2]);
    } else {
      out.push(<span key={i++} className="n">{m[3]}</span>);
    }
    last = re.lastIndex;
  }
  if (last < text.length) out.push(text.slice(last));
  return out;
}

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
  const [activeId, setActiveId] = useState<string | null>(null);
  const canvasRef = useRef<HTMLDivElement>(null);
  const tableRef = useRef<HTMLTableSectionElement>(null);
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

  useEffect(() => setActiveId(null), [summary.id]);

  // Select a line from the table or the scan, and bring the other side into view.
  const select = (id: string, from: "table" | "scan") => {
    const next = activeId === id ? null : id;
    setActiveId(next);
    if (!next) return;
    if (from === "table") {
      const line = lines.find((l) => l.id === id);
      const canvas = canvasRef.current;
      if (!line || !canvas) return;
      const ys = line.polygon.map((p) => p[1]);
      const xs = line.polygon.map((p) => p[0]);
      const box = canvas.getBoundingClientRect();
      const scale = box.width / w;
      const cy = ((Math.min(...ys) + Math.max(...ys)) / 2) * scale;
      const cx = ((Math.min(...xs) + Math.max(...xs)) / 2) * scale;
      if (canvas.scrollHeight > canvas.clientHeight) {
        canvas.scrollTo({ top: cy - canvas.clientHeight / 2, left: cx - canvas.clientWidth / 2, behavior: "smooth" });
      } else {
        const top = box.top + cy;
        if (top < 80 || top > window.innerHeight - 40) window.scrollBy({ top: top - window.innerHeight / 2, behavior: "smooth" });
      }
    } else {
      tableRef.current?.querySelector(`[data-line="${id}"]`)?.scrollIntoView({ block: "center", behavior: "smooth" });
    }
  };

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

  const highlighted = useMemo(() => (tab === "json" && text ? highlightJson(text) : null), [tab, text]);
  const stroke = (on: boolean) => (on ? 2.4 : 1.2);

  return (
    <section className="wb-doc">
      <div className="page-head">
        <div>
          <h2>{summary.filename}</h2>
          <div className="row wb-meta">
            <StatusTag status={summary.status} />
            {summary.status === "completed" ? (
              <span className="muted small">
                {summary.line_count} lines · {summary.review_count} need review · {summary.processing_ms} ms
              </span>
            ) : summary.status === "failed" ? (
              <span className="small wb-err">{summary.error ?? "Nothing could be read from this file."}</span>
            ) : (
              <span className="muted small">Reading… this usually takes a few seconds.</span>
            )}
          </div>
        </div>
      </div>

      <div className="viewer wb-viewer">
        <div className="panel flush wb-scan-panel">
          <div className="panel-body">
            <div className="wb-scan" ref={canvasRef}>
              <div className="canvas-stage">
                <img src={`/api/v1/documents/${summary.id}/image`} alt={summary.filename} />
                {done && (
                  <svg viewBox={`0 0 ${w} ${h}`} preserveAspectRatio="none" className={activeId ? "has-active" : ""}>
                    {lines.map((l) => {
                      const on = l.id === activeId;
                      return (
                        <polygon
                          key={l.id}
                          className={`ocr-box poly${on ? " active" : l.needs_review ? " err" : ""}`}
                          points={l.polygon.map((p) => p.join(",")).join(" ")}
                          strokeWidth={stroke(on)}
                          vectorEffect="non-scaling-stroke"
                          onClick={() => select(l.id, "scan")}
                        >
                          <title>{`${l.text} · ${(l.confidence * 100).toFixed(0)}%`}</title>
                        </polygon>
                      );
                    })}
                    {activeId && lines.filter((l) => l.id === activeId).map((l) => (
                      <polygon key="top" className="poly active top" points={l.polygon.map((p) => p.join(",")).join(" ")}
                        strokeWidth={stroke(true)} vectorEffect="non-scaling-stroke" pointerEvents="none" />
                    ))}
                  </svg>
                )}
                {!done && summary.status !== "failed" && (
                  <div className="wb-reading"><span className="row"><Spinner /> Reading…</span></div>
                )}
              </div>
            </div>
            <p className="small muted wb-legend">
              Hover a box to see the text; click it to find the line in the table.{" "}
              <Tag tone="blue">read</Tag> <Tag tone="red">needs review</Tag> <Tag tone="amber">selected</Tag>
            </p>
          </div>
        </div>

        <div className="panel flush lines wb-lines">
          <div className="panel-head">
            <Tabs<Tab>
              label="Result"
              value={tab}
              onChange={setTab}
              items={[{ key: "lines", label: "Lines" }, { key: "json", label: isSheet ? "Extracted JSON" : "OCR JSON" }]}
            />
            {tab === "json" && done && json != null && (
              <div className="row">
                <button type="button" className="btn sm" onClick={copy}>{copied ? "✓ Copied" : "Copy"}</button>
                <button type="button" className="btn sm" onClick={download}><Icon name="download" size={14} /> Download</button>
              </div>
            )}
          </div>

          {!done ? (
            <Empty>{summary.status === "failed" ? summary.error ?? "Nothing could be read from this file." : "Loading…"}</Empty>
          ) : tab === "lines" ? (
            lines.length ? (
              <div className="tbl-wrap wb-tbl">
                <table className="tbl">
                  <thead>
                    <tr><th>#</th><th>Text</th><th className="right">Conf.</th></tr>
                  </thead>
                  <tbody ref={tableRef}>
                    {lines.map((l) => (
                      <tr key={l.id} data-line={l.id} onClick={() => select(l.id, "table")}
                          tabIndex={0}
                          onKeyDown={(e) => {
                            if (e.key === "Enter" || e.key === " ") {
                              e.preventDefault();
                              select(l.id, "table");
                            }
                          }}
                          className={`click line-row${l.needs_review ? " review" : ""}${l.id === activeId ? " activeline active" : ""}`}
                          aria-selected={l.id === activeId}>
                        <td className="muted num">{l.position + 1}</td>
                        <td>
                          {l.text}
                          {l.needs_review && <span className="wb-rev"><Tag tone="amber">review</Tag></span>}
                        </td>
                        <td className={`right num${l.needs_review ? " red" : ""}`}>{(l.confidence * 100).toFixed(0)}%</td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            ) : (
              <Empty>No lines were read.</Empty>
            )
          ) : recordError ? (
            <div className="panel-body"><p className="error">{recordError}</p></div>
          ) : json == null ? (
            <Empty>Loading…</Empty>
          ) : (
            <div className="panel-body">
              <pre className="json">{highlighted}</pre>
            </div>
          )}
        </div>
      </div>
    </section>
  );
}
