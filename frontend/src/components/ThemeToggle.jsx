import { useEffect, useState } from "react";

function currentTheme() {
  return document.documentElement.dataset.theme === "light" ? "light" : "dark";
}

export default function ThemeToggle() {
  const [theme, setTheme] = useState(currentTheme);

  useEffect(() => {
    const sync = (event) => {
      if (event.key !== "cadence.theme" && event.key !== null) return;
      document.documentElement.dataset.theme = event.newValue === "light" ? "light" : "dark";
      setTheme(currentTheme());
    };
    window.addEventListener("storage", sync);
    return () => window.removeEventListener("storage", sync);
  }, []);

  function toggle() {
    const next = theme === "dark" ? "light" : "dark";
    document.documentElement.dataset.theme = next;
    setTheme(next);
    try {
      localStorage.setItem("cadence.theme", next);
    } catch {
      // Switching still works for this visit when storage is blocked.
    }
  }

  const next = theme === "dark" ? "Light" : "Dark";
  return (
    <button className="theme-toggle" type="button" onClick={toggle} aria-label={`Switch to ${next.toLowerCase()} theme`}>
      <span className="theme-icon" data-icon={next.toLowerCase()} aria-hidden="true" />
      <span>{next}</span>
    </button>
  );
}
