import { useRef } from "react";
import { uploadDocument } from "../store/documentsSlice";
import { useAppDispatch, useAppSelector } from "../store";

export default function UploadPanel() {
  const dispatch = useAppDispatch();
  const uploading = useAppSelector((s) => s.documents.uploading);
  const input = useRef<HTMLInputElement>(null);

  const onFiles = (files: FileList | null) => {
    if (!files) return;
    Array.from(files).forEach((f) => dispatch(uploadDocument(f)));
    if (input.current) input.current.value = "";
  };

  return (
    <div
      className="upload"
      onDragOver={(e) => e.preventDefault()}
      onDrop={(e) => {
        e.preventDefault();
        onFiles(e.dataTransfer.files);
      }}
    >
      <input
        ref={input}
        type="file"
        multiple
        accept="image/png,image/jpeg,image/tiff,image/bmp,image/webp"
        onChange={(e) => onFiles(e.target.files)}
      />
      <p>{uploading ? "Uploading…" : "Drop images here or choose files"}</p>
    </div>
  );
}
