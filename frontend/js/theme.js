// Runs before the page paints, so a saved theme never flashes the wrong colours.
(() => {
  let saved = "system";
  try {
    saved = localStorage.getItem("gateway-theme") || "system";
  } catch {
    // Storage can be blocked; follow the system setting.
  }
  const systemDark = window.matchMedia("(prefers-color-scheme: dark)");
  const apply = (choice) => {
    const dark = choice === "dark" || (choice === "system" && systemDark.matches);
    document.documentElement.dataset.theme = dark ? "dark" : "light";
    document.documentElement.dataset.themeChoice = choice;
    window.dispatchEvent(new Event("themechange"));
  };
  window.setTheme = (choice) => {
    try {
      localStorage.setItem("gateway-theme", choice);
    } catch {
      // The choice still applies until the page is closed.
    }
    apply(choice);
  };
  systemDark.addEventListener("change", () => apply(document.documentElement.dataset.themeChoice));
  apply(saved);
})();
