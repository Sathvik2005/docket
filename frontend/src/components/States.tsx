import type { ReactNode } from "react";

export function Loading({ label = "Loading…" }: { label?: string }) {
  return (
    <p role="status" className="state state-loading">
      <span className="spinner" aria-hidden="true" /> {label}
    </p>
  );
}

export function Empty({ title, children, action }: { title: string; children?: ReactNode; action?: ReactNode }) {
  return (
    <div className="state state-empty">
      <span className="empty-mark" aria-hidden="true" />
      <p>
        <strong>{title}</strong>
      </p>
      {children && <div className="muted">{children}</div>}
      {action && <div className="empty-action">{action}</div>}
    </div>
  );
}

export function ErrorState({
  message,
  correlationId,
  onRetry,
}: {
  message: string;
  correlationId?: string | null;
  onRetry?: () => void;
}) {
  return (
    <div role="alert" className="alert state-error">
      <p>{message}</p>
      {correlationId && <p className="small">Reference: {correlationId}</p>}
      {onRetry && (
        <button type="button" onClick={onRetry}>
          Try again
        </button>
      )}
    </div>
  );
}

export function InlineError({ error }: { error: { message: string; correlationId?: string | null } | null }) {
  if (!error) return null;
  return (
    <div role="alert" className="alert">
      {error.message}
      {error.correlationId && <span className="small"> (reference {error.correlationId})</span>}
    </div>
  );
}
