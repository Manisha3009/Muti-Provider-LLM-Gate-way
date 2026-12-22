// Turns a model's Markdown answer into safe DOM nodes.

import DOMPurify from "../vendor/purify.es.js";
import { marked } from "../vendor/marked.esm.js";
import { copyText, h, icon } from "./ui.js";

DOMPurify.addHook("afterSanitizeAttributes", (node) => {
  if (node.tagName === "A") {
    node.setAttribute("target", "_blank");
    node.setAttribute("rel", "noopener noreferrer");
  }
});

export function renderMarkdown(text) {
  const html = marked.parse(text, { gfm: true, breaks: true, async: false });
  const fragment = DOMPurify.sanitize(html, {
    RETURN_DOM_FRAGMENT: true,
    USE_PROFILES: { html: true },
    FORBID_TAGS: ["style", "form", "button", "textarea", "select", "video", "audio"],
    FORBID_ATTR: ["style", "class", "id", "name"],
  });
  const node = h("div", { class: "markdown" });
  node.append(fragment);
  // Remote images are blocked for privacy, so show where they point instead.
  for (const image of node.querySelectorAll("img")) {
    const source = image.getAttribute("src") ?? "";
    if (source.startsWith("data:image/")) continue;
    image.replaceWith(h("a", { href: source, target: "_blank", rel: "noopener noreferrer" }, image.alt || "Open image"));
  }
  for (const table of node.querySelectorAll("table")) {
    const wrap = h("div", { class: "table-wrap" });
    table.replaceWith(wrap);
    wrap.append(table);
  }
  for (const block of node.querySelectorAll("pre")) {
    const wrap = h("div", { class: "code" });
    block.replaceWith(wrap);
    wrap.append(
      block,
      h("button", { type: "button", class: "button small", "aria-label": "Copy code", onclick: (event) => copyText(block.textContent, event.currentTarget) }, icon("copy"), h("span", {}, "Copy")),
    );
  }
  return node;
}
