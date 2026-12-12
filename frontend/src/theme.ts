export type ThemePref = "system" | "light" | "dark";
const KEY = "intakeflow.theme";

/** Light unless the user chose otherwise: "system" is an explicit choice, not the default. */
export function readTheme(): ThemePref {
  try {
    const v = localStorage.getItem(KEY);
    return v === "dark" || v === "system" ? v : "light";
  } catch {
    return "light";
  }
}

export function applyTheme(pref: ThemePref) {
  if (pref === "system") delete document.documentElement.dataset.theme;
  else document.documentElement.dataset.theme = pref;
  try {
    localStorage.setItem(KEY, pref);
  } catch {
    // Preference just won't persist.
  }
}
