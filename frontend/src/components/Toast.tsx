import { useCallback, useEffect, useRef, useState } from "react";

type Kind = "success" | "error" | "info";
interface Item { id: number; kind: Kind; text: string; leaving?: boolean }

const EVENT = "app:toast";
const send = (kind: Kind, text: string) => window.dispatchEvent(new CustomEvent(EVENT, { detail: { kind, text } }));
/** Show a message in the top-right corner from anywhere (no provider needed). */
export const toast = {
  success: (text: string) => send("success", text),
  error: (text: string) => send("error", text),
  info: (text: string) => send("info", text),
};

/** Drop-in for `useState<string | null>(null)` on an error: setError("text") shows a toast instead of storing it. */
export function useToastError(): [null, (message: string | null) => void] {
  const set = useCallback((message: string | null) => {
    if (message) toast.error(message);
  }, []);
  return [null, set];
}

/** Show `message` as an error toast whenever it becomes non-empty (use in place of an inline error box). */
export function useErrorToast(message: string | null | undefined) {
  useEffect(() => {
    if (message) toast.error(message);
  }, [message]);
}

const LIFETIME = { success: 3500, info: 4000, error: 6500 } as const;
const ICON = { success: "✓", error: "!", info: "i" } as const;

export default function Toaster() {
  const [items, setItems] = useState<Item[]>([]);
  const next = useRef(1);

  const dismiss = useCallback((id: number) => {
    setItems((l) => l.map((t) => (t.id === id ? { ...t, leaving: true } : t)));
    setTimeout(() => setItems((l) => l.filter((t) => t.id !== id)), 220);
  }, []);

  useEffect(() => {
    const on = (e: Event) => {
      const { kind, text } = (e as CustomEvent<{ kind: Kind; text: string }>).detail;
      setItems((l) => {
        if (l.some((t) => t.text === text && t.kind === kind && !t.leaving)) return l;  // no duplicates stacking up
        const id = next.current++;
        setTimeout(() => dismiss(id), LIFETIME[kind]);
        return [...l.slice(-3), { id, kind, text }];
      });
    };
    window.addEventListener(EVENT, on);
    return () => window.removeEventListener(EVENT, on);
  }, [dismiss]);

  return (
    <div className="toaster" aria-live="polite">
      {items.map((t) => (
        <div key={t.id} className={`toast ${t.kind} ${t.leaving ? "leaving" : ""}`} role={t.kind === "error" ? "alert" : "status"}>
          <span className="toast-icon" aria-hidden>{ICON[t.kind]}</span>
          <span className="toast-text">{t.text}</span>
          <button className="toast-x" onClick={() => dismiss(t.id)} aria-label="Dismiss">✕</button>
        </div>
      ))}
    </div>
  );
}
