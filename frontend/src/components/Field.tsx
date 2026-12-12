import { useId, type ReactNode } from "react";

/** Props to spread onto the control so the label, hint and error are wired up for assistive tech. */
export interface ControlProps {
  id: string;
  "aria-describedby"?: string;
  "aria-invalid"?: true;
  required?: boolean;
}

/**
 * One labelled form control. The control is rendered by the caller (`children(props)`), so any
 * input, select or textarea works and the label text stays exactly what the caller passes.
 * `required` is shown with a CSS marker, not text, so the accessible name is unchanged.
 */
export function Field({
  label,
  hint,
  error,
  required,
  className,
  children,
}: {
  label: string;
  hint?: ReactNode;
  error?: string | null;
  required?: boolean;
  className?: string;
  children: (props: ControlProps) => ReactNode;
}) {
  const id = useId();
  const hintId = `${id}-hint`;
  const errorId = `${id}-err`;
  const describedBy = [hint ? hintId : null, error ? errorId : null].filter(Boolean).join(" ") || undefined;
  const cls = ["field", required && "required", error && "invalid", className].filter(Boolean).join(" ");
  return (
    <div className={cls}>
      <label htmlFor={id}>{label}</label>
      {children({ id, "aria-describedby": describedBy, "aria-invalid": error ? true : undefined, required })}
      {hint && (
        <span id={hintId} className="field-hint">
          {hint}
        </span>
      )}
      {error && (
        <span id={errorId} className="field-error" role="alert">
          {error}
        </span>
      )}
    </div>
  );
}

/** A titled group of fields inside a larger form. */
export function FormSection({ title, description, children }: { title: string; description?: ReactNode; children: ReactNode }) {
  return (
    <section className="form-section">
      <h3>{title}</h3>
      {description && <p className="muted small">{description}</p>}
      {children}
    </section>
  );
}

/** Submit/cancel row, right-aligned and separated from the fields. */
export function FormActions({ children }: { children: ReactNode }) {
  return <div className="form-actions">{children}</div>;
}
