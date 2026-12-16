import { deleteDocument, select } from "../store/documentsSlice";
import { useAppDispatch, useAppSelector } from "../store";

export default function DocumentList() {
  const dispatch = useAppDispatch();
  const { items, selectedId, listLoading } = useAppSelector((s) => s.documents);

  if (!items.length) return <p className="muted">{listLoading ? "Loading…" : "No documents yet."}</p>;

  return (
    <ul className="doc-list">
      {items.map((d) => (
        <li key={d.id} className={d.id === selectedId ? "active" : ""} onClick={() => dispatch(select(d.id))}>
          <span className="name" title={d.filename}>{d.filename}</span>
          <span className={`badge ${d.status}`}>{d.status}</span>
          <button
            className="link"
            aria-label={`Delete ${d.filename}`}
            onClick={(e) => {
              e.stopPropagation();
              if (confirm(`Delete ${d.filename}?`)) dispatch(deleteDocument(d.id));
            }}
          >
            ✕
          </button>
        </li>
      ))}
    </ul>
  );
}
