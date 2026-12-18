import { deleteDocument, select } from "../store/documentsSlice";
import { useAppDispatch, useAppSelector } from "../store";
import { DocIcon, StatusTag } from "./ui";

export default function DocumentList() {
  const dispatch = useAppDispatch();
  const { items, selectedId, listLoading } = useAppSelector((s) => s.documents);

  if (!items.length) return <div className="empty">{listLoading ? "Loading…" : "No documents yet."}</div>;

  return (
    <div className="doclist">
      {items.map((d) => {
        const on = d.id === selectedId;
        return (
          <div
            key={d.id}
            className={`docitem${on ? " sel" : ""}`}
            role="button"
            tabIndex={0}
            aria-pressed={on}
            onClick={() => dispatch(select(d.id))}
            onKeyDown={(e) => {
              if (e.target !== e.currentTarget) return;
              if (e.key === "Enter" || e.key === " ") {
                e.preventDefault();
                dispatch(select(d.id));
              }
            }}
          >
            <DocIcon file={d.filename} />
            <span className="name" title={d.filename}>{d.filename}</span>
            <StatusTag status={d.status} />
            <button
              type="button"
              className="del"
              aria-label={`Delete ${d.filename}`}
              title="Delete"
              onClick={(e) => {
                e.stopPropagation();
                if (confirm(`Delete ${d.filename}?`)) dispatch(deleteDocument(d.id));
              }}
            >
              ✕
            </button>
          </div>
        );
      })}
    </div>
  );
}
