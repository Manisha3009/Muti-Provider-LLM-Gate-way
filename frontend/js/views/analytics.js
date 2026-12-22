import { api, withQuery } from "../api.js";
import { barChart, bucketLabels, destroyCharts, requestsChart } from "../charts.js";
import {
  assignColours,
  button,
  emptyState,
  formatDuration,
  formatExact,
  formatNumber,
  formatPercent,
  h,
  icon,
  iconButton,
  providerKey,
  segmented,
  toastError,
} from "../ui.js";
import { activityRow } from "./dashboard.js";

const RANGES = [
  ["24h", "24 hours"],
  ["7d", "7 days"],
  ["30d", "30 days"],
  ["90d", "90 days"],
  ["all", "All time"],
];
const PAGE_SIZE = 15;
const TOP_MODELS = 8;

const token = (name) => getComputedStyle(document.documentElement).getPropertyValue(name).trim();

export async function render(root) {
  const filters = { range: "30d", provider: "" };
  const content = h("div", { class: "stack" });
  const providers = await api.get("/providers");
  assignColours(providers);

  const load = async () => {
    content.classList.add("refreshing");
    try {
      const report = await api.get("/analytics", filters);
      destroyCharts();
      content.replaceChildren(...(report.totals.requests ? reportSections(report) : [nothingYet(filters)]));
    } finally {
      content.classList.remove("refreshing");
    }
  };
  const log = requestLog(filters);
  const refresh = () => Promise.all([load(), log.load(1)]).catch(toastError);

  root.append(
    h(
      "header",
      { class: "page-head" },
      h("h1", {}, "Analytics"),
      h(
        "div",
        { class: "filters" },
        segmented("Time range", RANGES, filters.range, (value) => {
          filters.range = value;
          refresh();
        }),
        h(
          "select",
          {
            "aria-label": "Provider",
            onchange: (event) => {
              filters.provider = event.target.value;
              refresh();
            },
          },
          h("option", { value: "" }, "All providers"),
          providers.map((item) => h("option", { value: item.slug }, item.name)),
        ),
      ),
    ),
    content,
    log.node,
  );
  await Promise.all([load(), log.load(1)]);
}

function nothingYet({ range, provider }) {
  const filtered = provider || range !== "all";
  return h(
    "section",
    { class: "panel" },
    emptyState(
      filtered ? "No requests match these filters" : "No requests yet",
      filtered ? "Choose a longer time range or another provider." : "Charts appear here after your first request.",
      button("Open the playground", { onclick: () => (location.hash = "#/playground") }),
    ),
  );
}

function reportSections(report) {
  const { totals } = report;
  const stats = [
    ["Requests", formatNumber(totals.requests), `${formatExact(totals.errors)} failed`],
    ["Successful", formatPercent(totals.successes, totals.requests), `${formatNumber(totals.successes)} answered`],
    ["Tokens", formatNumber(totals.total_tokens), `${formatNumber(totals.prompt_tokens)} in, ${formatNumber(totals.completion_tokens)} out`],
    ["Average response time", formatDuration(totals.avg_latency_ms), totals.max_latency_ms === null ? "No answers yet" : `Slowest ${formatDuration(totals.max_latency_ms)}`],
  ];
  const answered = report.providers.filter((item) => item.avg_latency_ms !== null).sort((a, b) => a.avg_latency_ms - b.avg_latency_ms);
  const hungriest = report.models.filter((item) => item.total_tokens > 0).sort((a, b) => b.total_tokens - a.total_tokens).slice(0, TOP_MODELS);

  return [
    h("dl", { class: "stats" }, stats.map(([label, value, detail]) => h("div", {}, h("dt", {}, label), h("dd", {}, value, h("small", {}, detail))))),
    h(
      "div",
      { class: "chart-grid" },
      requestsChart(report),
      barChart({
        title: "Tokens in and out",
        categoryName: report.bucket === "hour" ? "Hour" : "Day",
        labels: bucketLabels(report),
        series: [
          { label: "Prompt tokens", key: "tokens-in", colour: () => token("--tokens-in"), values: report.timeline.map((item) => item.prompt_tokens) },
          { label: "Completion tokens", key: "tokens-out", colour: () => token("--tokens-out"), values: report.timeline.map((item) => item.completion_tokens) },
        ],
      }),
      answered.length > 0 &&
        barChart({
          title: "Average response time",
          categoryName: "Provider",
          horizontal: true,
          format: formatDuration,
          labels: answered.map((item) => item.provider_name),
          series: [{ label: "Average response time", key: "tokens-out", colour: () => token("--tokens-out"), values: answered.map((item) => item.avg_latency_ms) }],
        }),
      hungriest.length > 0 &&
        barChart({
          title: "Tokens by model",
          categoryName: "Model",
          horizontal: true,
          labels: hungriest.map((item) => item.model),
          series: [{ label: "Tokens", key: "tokens-out", colour: () => token("--tokens-out"), values: hungriest.map((item) => item.total_tokens) }],
        }),
    ),
    modelTable(report.models),
  ];
}

function modelTable(models) {
  const heads = ["Model", "Requests", "Successful", "Prompt tokens", "Completion tokens", "Average time", "Slowest"];
  return h(
    "section",
    { class: "panel" },
    h("header", {}, h("h2", {}, "Usage by model")),
    h(
      "div",
      { class: "table-wrap" },
      h(
        "table",
        {},
        h("thead", {}, h("tr", {}, heads.map((text, index) => h("th", { class: index ? "number" : "" }, text)))),
        h(
          "tbody",
          {},
          models.map((item) =>
            h(
              "tr",
              {},
              h("td", {}, h("span", { class: "with-key" }, providerKey(item.provider), h("span", {}, item.model, h("small", {}, item.provider_name)))),
              h("td", { class: "number" }, formatExact(item.requests)),
              h("td", { class: "number" }, formatPercent(item.successes, item.requests)),
              h("td", { class: "number" }, formatExact(item.prompt_tokens)),
              h("td", { class: "number" }, formatExact(item.completion_tokens)),
              h("td", { class: "number nowrap" }, formatDuration(item.avg_latency_ms)),
              h("td", { class: "number nowrap" }, formatDuration(item.max_latency_ms)),
            ),
          ),
        ),
      ),
    ),
  );
}

function requestLog(filters) {
  let status = "";
  let page = 1;
  const rows = h("tbody");
  const summary = h("span", { class: "muted" });
  const previous = iconButton("Newer requests", "chevron-left", { onclick: () => load(page - 1).catch(toastError) });
  const next = iconButton("Older requests", "chevron-right", { onclick: () => load(page + 1).catch(toastError) });
  const download = h("a", { class: "button secondary small", download: "gateway-requests.csv" }, icon("download"), h("span", {}, "Download CSV"));

  async function load(target) {
    const query = { provider: filters.provider, status };
    const result = await api.get("/analytics/requests", { ...query, page: target, page_size: PAGE_SIZE });
    page = target;
    download.href = withQuery("/api/v1/analytics/requests.csv", query);
    rows.replaceChildren(
      ...(result.items.length ? result.items.map(activityRow) : [h("tr", {}, h("td", { colSpan: 5, class: "muted" }, "No requests to show."))]),
    );
    const first = (page - 1) * PAGE_SIZE + 1;
    summary.textContent = result.total ? `${formatExact(first)} to ${formatExact(first + result.items.length - 1)} of ${formatExact(result.total)}` : "";
    previous.disabled = page === 1;
    next.disabled = page * PAGE_SIZE >= result.total;
  }

  const node = h(
    "section",
    { class: "panel" },
    h(
      "header",
      {},
      h("h2", {}, "Request log"),
      h(
        "div",
        { class: "actions" },
        h(
          "select",
          {
            "aria-label": "Result",
            onchange: (event) => {
              status = event.target.value;
              load(1).catch(toastError);
            },
          },
          h("option", { value: "" }, "All results"),
          h("option", { value: "success" }, "Successful"),
          h("option", { value: "error" }, "Failed"),
        ),
        download,
      ),
    ),
    h("p", { class: "muted" }, "Every request ever made, newest first. Prompts and answers are not stored here."),
    h(
      "div",
      { class: "table-wrap" },
      h(
        "table",
        {},
        h("thead", {}, h("tr", {}, h("th", {}, "Time"), h("th", {}, "Model"), h("th", {}, "Result"), h("th", { class: "number" }, "Tokens"), h("th", { class: "number" }, "Response time"))),
        rows,
      ),
    ),
    h("footer", { class: "pager" }, summary, previous, next),
  );
  return { node, load };
}
