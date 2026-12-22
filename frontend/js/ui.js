// Small building blocks shared by every page.

const SVG = "http://www.w3.org/2000/svg";

// Creates an element. Children are always added as text or nodes, never parsed as
// HTML, so model names, prompts and error messages cannot inject markup.
export function h(tag, props = {}, ...children) {
  const node = document.createElement(tag);
  for (const [key, value] of Object.entries(props)) {
    if (value === undefined || value === null || value === false) continue;
    if (key === "class") node.className = value;
    else if (key.startsWith("on")) node.addEventListener(key.slice(2), value);
    else if (key in node && !key.startsWith("aria") && key !== "list") node[key] = value;
    else node.setAttribute(key, value === true ? "" : value);
  }
  node.append(...children.flat(3).filter((child) => child !== null && child !== undefined && child !== false));
  return node;
}

export function svg(tag, attributes = {}, ...children) {
  const node = document.createElementNS(SVG, tag);
  for (const [key, value] of Object.entries(attributes)) node.setAttribute(key, value);
  node.append(...children);
  return node;
}

export function icon(name, className = "icon") {
  return svg("svg", { class: className, "aria-hidden": "true" }, svg("use", { href: `/static/vendor/icons.svg#${name}` }));
}

export function button(label, { iconName, kind = "secondary", ...props } = {}) {
  return h("button", { type: "button", class: `button ${kind}`, ...props }, iconName && icon(iconName), h("span", {}, label));
}

export function iconButton(label, iconName, props = {}) {
  const { class: extra = "", ...rest } = props;
  return h("button", { type: "button", class: `icon-button ${extra}`, "aria-label": label, title: label, ...rest }, icon(iconName));
}

// Runs an action while its button shows progress and cannot be pressed twice.
export async function busy(target, action) {
  if (target.getAttribute("aria-busy") === "true") return undefined;
  target.setAttribute("aria-busy", "true");
  target.disabled = true;
  try {
    return await action();
  } finally {
    target.removeAttribute("aria-busy");
    target.disabled = false;
  }
}

// --- Messages ------------------------------------------------------------------------

export function toast(message, tone = "good") {
  const node = h("div", { class: `toast ${tone}` }, icon(tone === "bad" ? "circle-alert" : "circle-check"), h("span", {}, message));
  const toasts = document.getElementById("toasts");
  toasts.append(node);
  while (toasts.children.length > 3) toasts.firstChild.remove();
  setTimeout(() => node.remove(), tone === "bad" ? 7000 : 3500);
}

export function toastError(error) {
  toast([error.message, error.hint].filter(Boolean).join(" "), "bad");
}

export function notice(tone, title, detail, ...actions) {
  return h(
    "div",
    { class: `notice ${tone}`, role: tone === "bad" ? "alert" : undefined },
    icon(tone === "bad" ? "circle-alert" : tone === "good" ? "circle-check" : "circle-dashed"),
    h("div", {}, h("strong", {}, title), detail && h("p", {}, detail), actions.length > 0 && h("div", { class: "actions" }, actions)),
  );
}

export function emptyState(title, detail, ...actions) {
  return h("div", { class: "empty" }, h("h2", {}, title), h("p", {}, detail), actions.length > 0 && h("div", { class: "actions" }, actions));
}

export function loading(label = "Loading") {
  return h("div", { class: "loading", role: "status" }, h("span", { class: "spinner" }), label);
}

// --- Dialogs -------------------------------------------------------------------------

export function openDialog(title, body, { wide = false } = {}) {
  const dialog = h(
    "dialog",
    { class: wide ? "wide" : "", "aria-label": title },
    h("header", {}, h("h2", {}, title), iconButton("Close", "x", { onclick: () => dialog.close() })),
    body,
  );
  dialog.addEventListener("close", () => dialog.remove());
  dialog.addEventListener("pointerdown", (event) => {
    if (event.target === dialog) dialog.close();
  });
  document.body.append(dialog);
  dialog.showModal();
  return dialog;
}

export function confirmDialog(title, detail, actionLabel) {
  return new Promise((resolve) => {
    let confirmed = false;
    const dialog = openDialog(
      title,
      h(
        "div",
        { class: "dialog-body" },
        h("p", {}, detail),
        h(
          "div",
          { class: "actions end" },
          button("Cancel", { onclick: () => dialog.close() }),
          button(actionLabel, {
            kind: "danger",
            onclick: () => {
              confirmed = true;
              dialog.close();
            },
          }),
        ),
      ),
    );
    dialog.addEventListener("close", () => resolve(confirmed));
  });
}

// --- Forms ---------------------------------------------------------------------------

let nextId = 0;

export function field(label, control, help) {
  control.id ||= `field-${(nextId += 1)}`;
  const helpId = help && `${control.id}-help`;
  if (helpId) control.setAttribute("aria-describedby", helpId);
  return h("div", { class: "field" }, h("label", { htmlFor: control.id }, label), control, help && h("small", { id: helpId }, help));
}

export function toggle(label, checked, onchange) {
  return h(
    "label",
    { class: "switch", title: label },
    h("input", { type: "checkbox", role: "switch", checked, "aria-label": label, onchange: (event) => onchange(event.target) }),
    h("span", { class: "track" }),
  );
}

export function segmented(label, options, selected, onselect) {
  const name = `segment-${(nextId += 1)}`;
  return h(
    "div",
    { class: "segmented", role: "radiogroup", "aria-label": label },
    options.map(([value, text, iconName]) =>
      h(
        "label",
        {},
        h("input", { type: "radio", name, value, checked: value === selected, onchange: () => onselect(value) }),
        h("span", {}, iconName && icon(iconName), text),
      ),
    ),
  );
}

export function numberOrNull(input) {
  return input.value.trim() === "" ? null : Number(input.value);
}

export async function copyText(text, trigger) {
  try {
    await navigator.clipboard.writeText(text);
  } catch {
    // The Clipboard API needs HTTPS or localhost; this works over a plain LAN address.
    const area = h("textarea", { value: text, class: "visually-hidden" });
    document.body.append(area);
    area.select();
    document.execCommand("copy");
    area.remove();
  }
  const use = trigger.querySelector("use");
  const label = trigger.querySelector("span");
  const before = label?.textContent;
  use.setAttribute("href", "/static/vendor/icons.svg#check");
  if (label) label.textContent = "Copied";
  setTimeout(() => {
    use.setAttribute("href", "/static/vendor/icons.svg#copy");
    if (label) label.textContent = before;
  }, 1600);
}

// --- Formatting ----------------------------------------------------------------------

const whole = new Intl.NumberFormat("en");
const compact = new Intl.NumberFormat("en", { notation: "compact", maximumSignificantDigits: 3 });

export const formatNumber = (value) => (value >= 10_000 ? compact : whole).format(value);
export const formatExact = (value) => whole.format(value);

export function formatDuration(ms) {
  if (ms === null || ms === undefined) return "–";
  if (ms < 1000) return `${whole.format(ms)} ms`;
  return `${(ms / 1000).toFixed(ms < 10_000 ? 1 : 0)} s`;
}

export function formatPercent(part, total) {
  if (!total) return "–";
  const value = (part / total) * 100;
  // Rounding must not turn "one failure in a thousand" into 100%.
  if (value > 99 && value < 100) return `${(Math.floor(value * 10) / 10).toFixed(1)}%`;
  return `${Math.round(value)}%`;
}

const relative = new Intl.RelativeTimeFormat("en", { numeric: "auto", style: "short" });

export function timeAgo(iso) {
  const date = new Date(iso);
  const seconds = Math.min(0, (date - Date.now()) / 1000);
  let text = "just now";
  if (seconds < -86_400 * 7) text = date.toLocaleDateString("en", { day: "numeric", month: "short", year: "numeric" });
  else if (seconds < -86_400) text = relative.format(Math.round(seconds / 86_400), "day");
  else if (seconds < -3600) text = relative.format(Math.round(seconds / 3600), "hour");
  else if (seconds < -45) text = relative.format(Math.min(-1, Math.round(seconds / 60)), "minute");
  return h("time", { dateTime: iso, title: date.toLocaleString() }, text);
}

// --- Providers -----------------------------------------------------------------------

const PROVIDER_SLOTS = { openai: 1, gemini: 2, anthropic: 3, groq: 4, openrouter: 5, ollama: 6 };

// Each provider keeps one colour on every page and chart. Custom providers take the
// two spare colours in the order they were added; any beyond that share a neutral grey.
export function assignColours(providers) {
  let next = 7;
  for (const { slug } of providers) {
    if (!(slug in PROVIDER_SLOTS)) PROVIDER_SLOTS[slug] = next <= 8 ? next++ : 9;
  }
}

export const providerSlot = (slug) => PROVIDER_SLOTS[slug] ?? 9;
export const providerKey = (slug) => h("span", { class: `key slot-${providerSlot(slug)}`, "aria-hidden": "true" });

const STATUS = {
  connected: ["Connected", "circle-check", "good"],
  untested: ["Not tested yet", "circle-dashed", "quiet"],
  not_configured: ["Needs an API key", "key-round", "quiet"],
  disabled: ["Turned off", "power-off", "quiet"],
  error: ["Not working", "circle-alert", "bad"],
};

// A local server that is not started is normal, not a fault to flag in red.
export const isLocalServerOff = (provider) =>
  provider.status === "error" && !provider.requires_api_key && provider.status_code === "provider_unreachable";

export function providerStatus(provider) {
  if (isLocalServerOff(provider)) return ["Not running", "circle-dashed", "quiet"];
  if (provider.status === "connected" && provider.enabled_model_count === 0) return ["No models yet", "circle-dashed", "quiet"];
  return STATUS[provider.status];
}

export function statusChip(provider) {
  const [label, iconName, tone] = providerStatus(provider);
  return h("span", { class: `chip ${tone}` }, icon(iconName), label);
}

export function resultChip(entry) {
  return entry.status === "success"
    ? h("span", { class: "chip good" }, icon("circle-check"), "Success")
    : h("span", { class: "chip bad", title: entry.error_message }, icon("circle-alert"), errorLabel(entry.error_code));
}

const ERROR_LABELS = {
  invalid_api_key: "Invalid API key",
  unsupported_model: "Unsupported model",
  provider_not_configured: "No API key",
  provider_disabled: "Provider off",
  provider_timeout: "Timed out",
  provider_unreachable: "Unreachable",
  provider_unavailable: "Provider down",
  provider_rate_limited: "Rate limited",
  provider_rejected_request: "Request rejected",
  quota_exceeded: "Out of credit",
  access_denied: "Access denied",
  content_filtered: "Declined",
  empty_response: "Empty answer",
};

export function errorLabel(code) {
  if (ERROR_LABELS[code]) return ERROR_LABELS[code];
  const words = (code ?? "error").replaceAll("_", " ");
  return words[0].toUpperCase() + words.slice(1);
}
