import { useRef, useState } from "react";
import { Icon, Spinner } from "./ui";
import type { EngineId } from "../api/types";
import { uploadDocument } from "../store/documentsSlice";
import { useAppDispatch, useAppSelector } from "../store";

/** engine/model: extraction workflow (and VLM) for these uploads; omitted = server default. */
export default function UploadPanel({ engine, model }: { engine?: EngineId; model?: string | null } = {}) {
  const dispatch = useAppDispatch();
  const uploading = useAppSelector((s) => s.documents.uploading);
  const input = useRef<HTMLInputElement>(null);
  const [over, setOver] = useState(false);

  const onFiles = (files: FileList | null) => {
    if (!files) return;
    Array.from(files).forEach((f) => dispatch(uploadDocument({ file: f, engine, model })));
    if (input.current) input.current.value = "";
  };

  return (
    <label
      className={`drop${over ? " over" : ""}`}
      onDragOver={(e) => { e.preventDefault(); setOver(true); }}
      onDragLeave={() => setOver(false)}
      onDrop={(e) => {
        e.preventDefault();
        setOver(false);
        onFiles(e.dataTransfer.files);
      }}
    >
      <Icon name="upload" size={26} />
      <b>{uploading ? <span className="row"><Spinner /> Uploading…</span> : "Drop images here or choose files"}</b>
      <span className="small muted">PNG, JPG, TIFF, BMP or WebP · several at once</span>
      <input
        ref={input}
        type="file"
        multiple
        accept="image/png,image/jpeg,image/tiff,image/bmp,image/webp"
        aria-label="Choose image files to upload"
        onChange={(e) => onFiles(e.target.files)}
      />
    </label>
  );
}
