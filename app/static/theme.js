(() => {
  const KEY = "tb_theme";
  const root = document.documentElement;
  const mq = window.matchMedia ? window.matchMedia("(prefers-color-scheme: dark)") : null;

  const readSaved = () => {
    try {
      const value = localStorage.getItem(KEY);
      return value === "light" || value === "dark" ? value : null;
    } catch {
      return null;
    }
  };

  const detect = () => readSaved() || (mq && mq.matches ? "dark" : "light");

  const sync = (mode = root.dataset.theme || detect()) => {
    const dark = mode === "dark";
    const label = dark ? "Switch to light mode" : "Switch to dark mode";
    for (const btn of document.querySelectorAll("[data-theme-toggle]")) {
      btn.setAttribute("aria-pressed", String(dark));
      btn.setAttribute("aria-label", label);
      btn.title = label;
    }
  };

  const apply = (mode) => {
    root.dataset.theme = mode;
    root.style.colorScheme = mode;
    sync(mode);
    return mode;
  };

  apply(detect());
  if (document.readyState === "loading") {
    document.addEventListener("DOMContentLoaded", () => sync(), { once: true });
  }

  const onSystemChange = (event) => {
    if (!readSaved()) apply(event.matches ? "dark" : "light");
  };
  if (mq) {
    if (typeof mq.addEventListener === "function") mq.addEventListener("change", onSystemChange);
    else if (typeof mq.addListener === "function") mq.addListener(onSystemChange);
  }

  window.tbTheme = {
    current: () => (root.dataset.theme === "dark" ? "dark" : "light"),
    set: (mode) => {
      if (mode !== "light" && mode !== "dark") return window.tbTheme.current();
      try { localStorage.setItem(KEY, mode); } catch {}
      return apply(mode);
    },
    toggle: () => window.tbTheme.set(window.tbTheme.current() === "dark" ? "light" : "dark"),
    sync,
  };
})();
