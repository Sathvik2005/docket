import type { ReactNode } from "react";
import { Link } from "react-router";

export interface Crumb {
  label: string;
  to: string;
}

/** `breadcrumb` lists the parents (the current page is the h1); `status` sits beside the title. */
export function PageHeader({
  title,
  description,
  actions,
  breadcrumb,
  status,
}: {
  title: string;
  description?: ReactNode;
  actions?: ReactNode;
  breadcrumb?: Crumb[];
  status?: ReactNode;
}) {
  return (
    <div className="page-header">
      <div>
        {breadcrumb && breadcrumb.length > 0 && (
          <nav aria-label="Breadcrumb" className="breadcrumb">
            <ol>
              {breadcrumb.map((c) => (
                <li key={c.to}>
                  <Link to={c.to}>{c.label}</Link>
                </li>
              ))}
              <li aria-current="page">{title}</li>
            </ol>
          </nav>
        )}
        <div className="title-row">
          <h1>{title}</h1>
          {status}
        </div>
        {description && <p className="muted page-desc">{description}</p>}
      </div>
      {actions && <div className="page-actions">{actions}</div>}
    </div>
  );
}
