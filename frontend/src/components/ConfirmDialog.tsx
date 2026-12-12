import { useEffect, useId, useRef, useState, type KeyboardEvent, type ReactNode } from "react";

export interface ConfirmDialogProps {
  open: boolean;
  title: string;
  children?: ReactNode;
  confirmLabel: string;
  tone?: "primary" | "danger";
  /** When set, the user must type a reason of at least `minLength` characters. */
  reason?: { label: string; minLength: number };
  pending: boolean;
  /** Keeps confirm disabled while inputs passed as children are incomplete. */
  blocked?: boolean;
  error?: string | null;
  onConfirm: (reason: string) => void;
  onCancel: () => void;
}

const FOCUSABLE = 'button:not([disabled]), textarea:not([disabled]), input:not([disabled]), select:not([disabled]), [href], [tabindex]:not([tabindex="-1"])';

/**
 * Modal confirmation for consequential actions. Focus moves into the dialog, Tab is
 * trapped inside, Escape cancels (unless a request is in flight), and focus returns
 * to the element that opened it.
 */
export function ConfirmDialog(props: ConfirmDialogProps) {
  const { open, title, children, confirmLabel, tone = "primary", reason, pending, blocked = false, error, onConfirm, onCancel } = props;
  const titleId = useId();
  const reasonId = useId();
  const ref = useRef<HTMLDivElement>(null);
  const opener = useRef<Element | null>(null);
  const [text, setText] = useState("");
  // Depend on whether a reason is asked, not the prop object, so a parent re-render
  // (e.g. after a refused request) does not wipe what the user typed.
  const asksReason = reason !== undefined;

  useEffect(() => {
    if (!open) return;
    opener.current = document.activeElement;
    setText("");
    const first = ref.current?.querySelector<HTMLElement>(asksReason ? "textarea" : "[data-cancel]");
    first?.focus();
    return () => {
      if (opener.current instanceof HTMLElement) opener.current.focus();
    };
  }, [open, asksReason]);

  if (!open) return null;
  const reasonOk = !reason || text.trim().length >= reason.minLength;

  function onKeyDown(e: KeyboardEvent) {
    if (e.key === "Escape" && !pending) {
      e.stopPropagation();
      onCancel();
      return;
    }
    if (e.key !== "Tab" || !ref.current) return;
    const items = Array.from(ref.current.querySelectorAll<HTMLElement>(FOCUSABLE));
    if (items.length === 0) return;
    const first = items[0];
    const last = items[items.length - 1];
    if (e.shiftKey && document.activeElement === first) {
      e.preventDefault();
      last.focus();
    } else if (!e.shiftKey && document.activeElement === last) {
      e.preventDefault();
      first.focus();
    }
  }

  return (
    <div className="dialog-backdrop">
      <div ref={ref} className="dialog" role="dialog" aria-modal="true" aria-labelledby={titleId} onKeyDown={onKeyDown}>
        <h2 id={titleId}>{title}</h2>
        <div className="dialog-body">{children}</div>
        {reason && (
          <div className="field">
            <label htmlFor={reasonId}>{reason.label}</label>
            <textarea
              id={reasonId}
              rows={3}
              value={text}
              onChange={(e) => setText(e.target.value)}
              aria-describedby={`${reasonId}-hint`}
              disabled={pending}
            />
            <span id={`${reasonId}-hint`} className="muted small">
              Required, at least {reason.minLength} characters. Recorded in the audit log.
            </span>
          </div>
        )}
        {error && (
          <div role="alert" className="alert">
            {error}
          </div>
        )}
        <div className="dialog-actions">
          <button type="button" data-cancel onClick={onCancel} disabled={pending}>
            Cancel
          </button>
          <button
            type="button"
            className={tone === "danger" ? "btn-danger" : "btn-primary"}
            onClick={() => onConfirm(text.trim())}
            disabled={pending || !reasonOk || blocked}
            aria-busy={pending}
          >
            {pending ? "Working…" : confirmLabel}
          </button>
        </div>
      </div>
    </div>
  );
}
