// Routing, navigation and sign-in.

import { api } from "./api.js";
import { destroyCharts } from "./charts.js";
import { button, emptyState, field, h, icon, loading, notice } from "./ui.js";
import * as analytics from "./views/analytics.js";
import * as dashboard from "./views/dashboard.js";
import * as playground from "./views/playground.js";
import * as providers from "./views/providers.js";
import * as settings from "./views/settings.js";

const PAGES = [
  { id: "dashboard", label: "Dashboard", icon: "layout-dashboard", view: dashboard },
  { id: "playground", label: "Playground", icon: "messages-square", view: playground },
  { id: "providers", label: "Providers", icon: "plug", view: providers },
  { id: "analytics", label: "Analytics", icon: "chart-column", view: analytics },
  { id: "settings", label: "Settings", icon: "settings", view: settings },
];

const shell = document.getElementById("shell");
const main = document.getElementById("main");
const nav = document.getElementById("nav");
const navToggle = document.getElementById("nav-toggle");
const signIn = document.getElementById("sign-in");

let navigation = 0;
let cleanUp = null;

nav.append(
  ...PAGES.map((page) => h("a", { href: `#/${page.id}`, "data-page": page.id }, icon(page.icon), page.label)),
);

navToggle.addEventListener("click", () => setNavOpen(navToggle.getAttribute("aria-expanded") !== "true"));

function setNavOpen(open) {
  navToggle.setAttribute("aria-expanded", String(open));
  shell.classList.toggle("nav-open", open);
}

async function navigate() {
  const [id, ...params] = location.hash.replace(/^#\//, "").split("/");
  const page = PAGES.find((item) => item.id === id) ?? PAGES[0];
  const current = (navigation += 1);

  cleanUp?.();
  cleanUp = null;
  destroyCharts();
  setNavOpen(false);
  for (const dialog of document.querySelectorAll("dialog")) dialog.close();
  document.title = `${page.label} – LLM Gateway`;
  for (const link of nav.children) {
    if (link.dataset.page === page.id) link.setAttribute("aria-current", "page");
    else link.removeAttribute("aria-current");
  }

  // Each page builds itself off screen, so leaving early can never mix two pages.
  const root = h("div", { class: `page ${page.id}` });
  main.replaceChildren(loading());
  try {
    const dispose = await page.view.render(root, params.map(decodeURIComponent));
    if (current !== navigation) {
      dispose?.();
      return;
    }
    cleanUp = dispose;
    main.replaceChildren(root);
    root.dispatchEvent(new Event("shown"));
  } catch (error) {
    if (current !== navigation) return;
    if (error.code === "gateway_auth_required") return;
    main.replaceChildren(
      h("div", { class: "page" }, emptyState(error.message, error.hint ?? "Reload the page to try again.", button("Try again", { kind: "primary", onclick: navigate }))),
    );
    if (!error.code) console.error(error);
  }
}

function showSignIn() {
  navigation += 1;
  cleanUp?.();
  cleanUp = null;
  shell.hidden = true;
  const input = h("input", { type: "password", autocomplete: "current-password", required: true });
  const problem = h("div");
  const submit = button("Sign in", { kind: "primary", type: "submit" });
  const form = h(
    "form",
    {
      class: "sign-in panel",
      onsubmit: async (event) => {
        event.preventDefault();
        submit.disabled = true;
        try {
          await api.post("/auth/login", { access_token: input.value });
          start();
        } catch (error) {
          problem.replaceChildren(notice("bad", error.message, error.hint));
          input.select();
        } finally {
          submit.disabled = false;
        }
      },
    },
    h("h1", {}, "LLM Gateway"),
    h("p", {}, "Enter the access token for this gateway. It is the GATEWAY_ACCESS_TOKEN value from .env or from your host's environment variables."),
    field("Access token", input),
    problem,
    submit,
  );
  signIn.replaceChildren(form);
  signIn.hidden = false;
  input.focus();
}

async function start() {
  try {
    const status = await api.get("/auth/status");
    if (!status.signed_in) {
      showSignIn();
      return;
    }
  } catch (error) {
    signIn.replaceChildren(
      h("div", { class: "sign-in panel" }, emptyState(error.message, error.hint, button("Try again", { kind: "primary", onclick: start }))),
    );
    signIn.hidden = false;
    return;
  }
  signIn.hidden = true;
  signIn.replaceChildren();
  shell.hidden = false;
  navigate();
}

window.addEventListener("hashchange", navigate);
window.addEventListener("signed-out", showSignIn);
start();
