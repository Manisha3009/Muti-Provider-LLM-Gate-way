import { api } from "../api.js";
import { destroyCharts, requestsChart } from "../charts.js";
import {
  assignColours,
  button,
  emptyState,
  formatDuration,
  formatExact,
  formatNumber,
  formatPercent,
  h,
  providerKey,
  providerSlot,
  providerStatus,
  resultChip,
  segmented,
  svg,
  timeAgo,
} from "../ui.js";

const RANGES = [
  ["24h", "24 hours"],
  ["7d", "7 days"],
  ["30d", "30 days"],
  ["all", "All time"],
];
const REFRESH_MS = 30_000;

let range = "30d";

export async function render(root) {
  const content = h("div", { class: "stack" });
  const fetchAll = () =>
    Promise.all([
      api.get("/analytics", { range }),
      api.get("/providers"),
      api.get("/analytics/requests", { page_size: 8 }),
    ]);

  const show = ([report, providers, log]) => {
    assignColours(providers);
    destroyCharts();
    content.replaceChildren(
      routingBoard(report, providers),
      statStrip(report),
      ...(report.totals.requests ? [requestsChart(report)] : []),
      recentActivity(log, report.active_providers),
    );
  };
  const reload = async () => {
    content.classList.add("refreshing");
    try {
      show(await fetchAll());
    } finally {
      content.classList.remove("refreshing");
    }
  };

  root.append(
    h(
      "header",
      { class: "page-head" },
      h("h1", {}, "Dashboard"),
      segmented("Time range", RANGES, range, (value) => {
        range = value;
        reload().catch(() => {});
      }),
    ),
    content,
  );
  show(await fetchAll());

  const timer = setInterval(() => {
    // Skip a refresh that would close a table someone has opened or is reading.
    const readingTable = content.querySelector(".chart-table:not([hidden])");
    if (!document.hidden && !readingTable) reload().catch(() => {});
  }, REFRESH_MS);
  return () => {
    clearInterval(timer);
    boardObserver?.disconnect();
  };
}

// --- Routing board -------------------------------------------------------------------
// The gateway drawn as a telephone switchboard: one cord per working provider, as thick
// as its share of the traffic. A provider that is not ready is an empty jack.

let boardObserver = null;

function routingBoard(report, providers) {
  const usage = new Map(report.providers.map((item) => [item.provider, item]));
  const total = report.totals.requests;
  const registered = new Set(providers.map((provider) => provider.slug));
  // Deleted providers keep their history, so list them too or the shares would not add up.
  const removed = report.providers
    .filter((item) => !registered.has(item.provider))
    .map((item) => ({ slug: item.provider, name: item.provider_name, removed: true }));

  const rows = [...providers, ...removed].map((provider) => {
    const used = usage.get(provider.slug);
    const requests = used?.requests ?? 0;
    const jack = h("span", { class: `jack slot-${providerSlot(provider.slug)}${provider.is_ready ? " live" : ""}` });
    const row = h(
      "li",
      {},
      jack,
      h("span", { class: "board-name" }, provider.name, h("small", {}, provider.removed ? "Removed" : providerStatus(provider)[0])),
      requests > 0
        ? [
            h("span", { class: "board-count" }, formatNumber(requests), h("small", {}, requests === 1 ? "request" : "requests")),
            h("span", { class: "board-share" }, formatPercent(requests, total), h("small", {}, "of traffic")),
            h("span", { class: "board-time" }, formatDuration(used.avg_latency_ms), h("small", {}, "average")),
          ]
        : h(
            "span",
            { class: "board-idle" },
            provider.is_ready || provider.removed ? "No requests yet" : h("a", { href: `#/providers/${provider.slug}` }, provider.status === "disabled" ? "Turn on" : "Set up"),
          ),
    );
    return { row, jack, provider, share: total ? requests / total : 0 };
  });

  const socket = h("span", { class: "jack socket live" });
  const cords = svg("svg", { class: "cords", "aria-hidden": "true" });
  const board = h(
    "section",
    { class: "board", "aria-label": "Where requests went" },
    h(
      "div",
      { class: "board-total" },
      h("strong", {}, formatNumber(total)),
      h("span", {}, total === 1 ? "API request" : "API requests"),
      h("small", {}, rangeSentence()),
    ),
    socket,
    h("ul", {}, rows.map(({ row }) => row)),
    cords,
  );

  const draw = () => {
    const frame = board.getBoundingClientRect();
    const centre = (node) => {
      const box = node.getBoundingClientRect();
      return [box.left + box.width / 2 - frame.left, box.top + box.height / 2 - frame.top];
    };
    const [startX, startY] = centre(socket);
    cords.replaceChildren(
      ...rows
        .filter(({ provider }) => provider.is_ready)
        .sort((a, b) => a.share - b.share)
        .map(({ jack, provider, share }) => {
          const [endX, endY] = centre(jack);
          const reach = (endX - startX) * 0.5;
          const slack = 14;
          return svg("path", {
            d: `M${startX} ${startY}C${startX + reach} ${startY + slack} ${endX - reach} ${endY + slack} ${endX} ${endY}`,
            class: `cord slot-${providerSlot(provider.slug)}${share ? "" : " idle"}`,
            "stroke-width": share ? 2.5 + share * 11 : 1.5,
          });
        }),
    );
  };
  boardObserver?.disconnect();
  boardObserver = new ResizeObserver(draw);
  boardObserver.observe(board);
  return board;
}

function rangeSentence() {
  return { "24h": "in the last 24 hours", "7d": "in the last 7 days", "30d": "in the last 30 days", all: "since you started" }[range];
}

// --- Figures and recent activity -------------------------------------------------------

function statStrip({ totals, active_providers: active, total_providers: count }) {
  const stats = [
    ["Active providers", String(active), `of ${count}`],
    ["Tokens used", formatNumber(totals.total_tokens), `${formatNumber(totals.prompt_tokens)} in, ${formatNumber(totals.completion_tokens)} out`],
    ["Average response time", formatDuration(totals.avg_latency_ms), totals.max_latency_ms === null ? "No answers yet" : `Slowest ${formatDuration(totals.max_latency_ms)}`],
    ["Successful requests", formatPercent(totals.successes, totals.requests), totals.errors === 1 ? "1 failed" : `${formatExact(totals.errors)} failed`],
  ];
  return h("dl", { class: "stats" }, stats.map(([label, value, detail]) => h("div", {}, h("dt", {}, label), h("dd", {}, value, h("small", {}, detail)))));
}

function recentActivity(log, activeProviders) {
  if (log.total === 0 && activeProviders === 0) {
    return h(
      "section",
      { class: "panel" },
      emptyState(
        "Connect your first provider",
        "Add an API key for one provider, or start Ollama to run a model on this computer. One is enough to begin.",
        button("Set up a provider", { kind: "primary", onclick: () => (location.hash = "#/providers") }),
      ),
    );
  }
  if (log.total === 0) {
    return h(
      "section",
      { class: "panel" },
      emptyState(
        "No requests yet",
        "Send a prompt from the playground, or call the API from your own code. Every request appears here.",
        button("Open the playground", { kind: "primary", onclick: () => (location.hash = "#/playground") }),
      ),
    );
  }
  return h(
    "section",
    { class: "panel" },
    h("header", {}, h("h2", {}, "Recent activity"), h("a", { href: "#/analytics" }, "See all requests")),
    h(
      "div",
      { class: "table-wrap" },
      h(
        "table",
        {},
        h("thead", {}, h("tr", {}, h("th", {}, "Time"), h("th", {}, "Model"), h("th", {}, "Result"), h("th", { class: "number" }, "Tokens"), h("th", { class: "number" }, "Response time"))),
        h("tbody", {}, log.items.map(activityRow)),
      ),
    ),
  );
}

export function activityRow(entry) {
  return h(
    "tr",
    {},
    h("td", { class: "nowrap" }, timeAgo(entry.created_at)),
    h("td", {}, h("span", { class: "with-key" }, providerKey(entry.provider_slug), h("span", {}, entry.model_id, h("small", {}, entry.provider_name)))),
    h("td", {}, resultChip(entry)),
    h("td", { class: "number" }, entry.total_tokens ? formatExact(entry.total_tokens) : "–"),
    h("td", { class: "number nowrap" }, entry.latency_ms ? formatDuration(entry.latency_ms) : "–"),
  );
}
