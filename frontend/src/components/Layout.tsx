import { useEffect, useState } from "react";
import { NavLink, Outlet, useLocation } from "react-router";
import { isMockLayerActive } from "../api/mockStatus";
import { useAuth, useMe } from "../auth/AuthContext";
import { applyTheme, readTheme, type ThemePref } from "../theme";
import { NAV } from "./nav";

const COLLAPSED_KEY = "intakeflow.nav.collapsed";
const NEXT_THEME: Record<ThemePref, ThemePref> = { light: "dark", dark: "system", system: "light" };

function readCollapsed(): string[] {
  try {
    const v: unknown = JSON.parse(localStorage.getItem(COLLAPSED_KEY) ?? "[]");
    return Array.isArray(v) ? v.filter((x): x is string => typeof x === "string") : [];
  } catch {
    return [];
  }
}

function initials(name: string): string {
  const parts = name.trim().split(/\s+/).filter(Boolean);
  return ((parts[0]?.[0] ?? "?") + (parts.length > 1 ? (parts[parts.length - 1]?.[0] ?? "") : "")).toUpperCase();
}

export function Layout() {
  const { signOut, can } = useAuth();
  const me = useMe();
  const [navOpen, setNavOpen] = useState(false);
  const [collapsed, setCollapsed] = useState<string[]>(readCollapsed);
  const [theme, setTheme] = useState<ThemePref>(readTheme);
  const location = useLocation();
  useEffect(() => setNavOpen(false), [location.pathname]);

  function toggleGroup(group: string) {
    setCollapsed((c) => {
      const next = c.includes(group) ? c.filter((g) => g !== group) : [...c, group];
      try {
        localStorage.setItem(COLLAPSED_KEY, JSON.stringify(next));
      } catch {
        // The choice just won't persist.
      }
      return next;
    });
  }
  function cycleTheme() {
    const next = NEXT_THEME[theme];
    applyTheme(next);
    setTheme(next);
  }

  return (
    <div className="shell">
      <a className="skip-link" href="#main">
        Skip to content
      </a>
      <header className="topbar">
        <div className="topbar-left">
          <button
            type="button"
            className="nav-toggle"
            aria-expanded={navOpen}
            aria-controls="primary-nav"
            onClick={() => setNavOpen((o) => !o)}
          >
            Menu
          </button>
          <span className="brand">IntakeFlow Studio</span>
          <span className="env-pill" title="All data in this environment is synthetic">
            Synthetic data
          </span>
          {isMockLayerActive() && (
            <span className="badge badge-warn" title="Endpoints not yet built are answered by the dev mock layer">
              Mock API<span className="hide-sm"> layer on</span>
            </span>
          )}
        </div>
        <div className="topbar-right">
          <button
            type="button"
            className="btn-quiet"
            onClick={cycleTheme}
            aria-label={`Theme: ${theme}. Switch to ${NEXT_THEME[theme]}`}
            title={`Theme: ${theme}`}
          >
            {theme === "dark" ? "Dark" : theme === "light" ? "Light" : "System"}
          </button>
          <span className="user-chip" title={`${me.email} · ${me.roles.join(", ")}`}>
            <span className="avatar" aria-hidden="true">
              {initials(me.display_name)}
            </span>
            <span className="user-meta">
              <span className="user">{me.display_name}</span>
              <span className="user-role">{me.roles.join(", ")}</span>
            </span>
          </span>
          <button type="button" onClick={() => signOut()}>
            Sign out
          </button>
        </div>
      </header>
      <div className="body">
        <nav id="primary-nav" className={`sidenav${navOpen ? " open" : ""}`} aria-label="Primary">
          {NAV.map((g) => {
            const items = g.items.filter((i) => !i.permission || can(i.permission));
            if (items.length === 0) return null;
            const holdsActive = items.some((i) => (i.to === "/" ? location.pathname === "/" : location.pathname.startsWith(i.to)));
            const open = holdsActive || !collapsed.includes(g.group);
            const listId = `nav-${g.group.replace(/\W+/g, "-").toLowerCase()}`;
            return (
              <div key={g.group} className="nav-group">
                <h2 className="nav-group-title">
                  <button
                    type="button"
                    className="nav-group-toggle"
                    aria-expanded={open}
                    aria-controls={listId}
                    disabled={holdsActive}
                    onClick={() => toggleGroup(g.group)}
                  >
                    {g.group}
                    <span className="chevron" aria-hidden="true" />
                  </button>
                </h2>
                <ul id={listId} hidden={!open}>
                  {items.map((i) => (
                    <li key={i.to}>
                      <NavLink to={i.to} end={i.to === "/"}>
                        {i.label}
                      </NavLink>
                      {i.soon && <span className="nav-soon">Soon</span>}
                    </li>
                  ))}
                </ul>
              </div>
            );
          })}
        </nav>
        <main id="main" className="content" tabIndex={-1}>
          <Outlet />
        </main>
      </div>
    </div>
  );
}
