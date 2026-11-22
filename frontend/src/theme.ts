export type Theme = "light" | "dark";

const KEY = "dt-theme";

function systemTheme(): Theme {
  return window.matchMedia?.("(prefers-color-scheme: dark)").matches ? "dark" : "light";
}

/** 保存したテーマ。なければ OS の設定に従う（data-theme を付けない）。 */
export function loadTheme(): Theme | null {
  try {
    const v = localStorage.getItem(KEY);
    return v === "light" || v === "dark" ? v : null;
  } catch {
    return null;
  }
}

export function applyTheme(theme: Theme | null) {
  const root = document.documentElement;
  if (theme) root.dataset.theme = theme;
  else delete root.dataset.theme;
}

export function currentTheme(): Theme {
  return loadTheme() ?? systemTheme();
}

export function toggleTheme(): Theme {
  const next: Theme = currentTheme() === "dark" ? "light" : "dark";
  try {
    localStorage.setItem(KEY, next);
  } catch {
    /* 保存できなくても切り替えだけは行う */
  }
  applyTheme(next);
  return next;
}
