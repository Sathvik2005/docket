import { createContext, useCallback, useContext, useRef, useState, type ReactNode } from "react";

interface Toast {
  id: number;
  message: string;
  detail?: string;
}

const ToastContext = createContext<((message: string, detail?: string) => void) | null>(null);

/**
 * Success notices. Call `notify` only with a value the server returned, never optimistically
 * (Prompt 14: no success state before the server confirms). Errors stay inline, next to the action.
 */
export function ToastProvider({ children }: { children: ReactNode }) {
  const [toasts, setToasts] = useState<Toast[]>([]);
  const nextId = useRef(1);
  const dismiss = useCallback((id: number) => setToasts((t) => t.filter((x) => x.id !== id)), []);
  const notify = useCallback(
    (message: string, detail?: string) => {
      const id = nextId.current++;
      setToasts((t) => [...t, { id, message, detail }]);
      window.setTimeout(() => dismiss(id), 8000);
    },
    [dismiss],
  );
  return (
    <ToastContext.Provider value={notify}>
      {children}
      <div className="toast-region" role="status" aria-live="polite">
        {toasts.map((t) => (
          <div key={t.id} className="toast">
            <div>
              <strong>{t.message}</strong>
              {t.detail && <div className="muted small">{t.detail}</div>}
            </div>
            <button type="button" className="btn-ghost" aria-label="Dismiss notification" onClick={() => dismiss(t.id)}>
              ×
            </button>
          </div>
        ))}
      </div>
    </ToastContext.Provider>
  );
}

// eslint-disable-next-line react-refresh/only-export-components
export function useToast() {
  const ctx = useContext(ToastContext);
  if (!ctx) throw new Error("useToast outside ToastProvider");
  return ctx;
}
