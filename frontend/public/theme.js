/* Apply the saved theme before the first paint. */
try {
  const theme = localStorage.getItem("cadence.theme");
  if (theme === "light" || theme === "dark") document.documentElement.dataset.theme = theme;
} catch {
  // The default remains available when storage is blocked.
}
