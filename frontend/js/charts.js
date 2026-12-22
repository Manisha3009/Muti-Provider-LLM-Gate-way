// Chart.js wrappers. Every chart has hover details and an equivalent table.

import { formatNumber, h, icon, providerSlot } from "./ui.js";

const live = new Set();

const token = (name) => getComputedStyle(document.documentElement).getPropertyValue(name).trim();
export const slotColour = (slug) => token(`--slot-${providerSlot(slug)}`);

function baseOptions({ stacked, horizontal, format, title }) {
  const ink = token("--ink-2");
  const category = {
    stacked,
    grid: { display: false },
    border: { color: token("--axis") },
    ticks: { color: ink, maxRotation: 0, autoSkipPadding: 16 },
  };
  const value = {
    stacked,
    beginAtZero: true,
    border: { display: false },
    grid: { color: token("--grid"), drawTicks: false },
    ticks: { color: ink, padding: 8, maxTicksLimit: 5, callback: (number) => format(number) },
  };
  return {
    responsive: true,
    maintainAspectRatio: false,
    animation: false,
    indexAxis: horizontal ? "y" : "x",
    interaction: { mode: "index", intersect: false, axis: horizontal ? "y" : "x" },
    scales: horizontal ? { x: value, y: category } : { x: category, y: value },
    plugins: {
      legend: { display: false },
      tooltip: {
        backgroundColor: token("--surface"),
        titleColor: ink,
        bodyColor: token("--ink"),
        borderColor: token("--line-strong"),
        borderWidth: 1,
        padding: 10,
        boxWidth: 10,
        boxHeight: 3,
        titleFont: { weight: 500 },
        bodyFont: { weight: 600 },
        filter: (item) => horizontal || item.raw > 0,
        callbacks: { label: (item) => ` ${format(item.raw)}  ${horizontal ? title : item.dataset.label}` },
      },
    },
  };
}

// series: [{ label, values, colour: () => string, key }]
export function barChart({ title, labels, series, horizontal = false, format = formatNumber, categoryName }) {
  const canvas = h("canvas", { role: "img", "aria-label": `${title}. Choose "Show as table" to read the values.` });
  const plot = h("div", { class: horizontal ? "plot horizontal" : "plot" }, canvas);
  if (horizontal) plot.style.height = `${labels.length * 40 + 40}px`;
  const legend =
    series.length > 1 &&
    h("ul", { class: "legend" }, series.map((item) => h("li", {}, h("span", { class: `key ${item.key}` }), item.label)));

  const table = h(
    "div",
    { class: "table-wrap chart-table", hidden: true, tabIndex: 0 },
    h(
      "table",
      {},
      h("thead", {}, h("tr", {}, h("th", {}, categoryName), series.map((item) => h("th", { class: "number" }, item.label)))),
      h(
        "tbody",
        {},
        labels.map((label, index) =>
          h("tr", {}, h("td", {}, label), series.map((item) => h("td", { class: "number" }, format(item.values[index])))),
        ),
      ),
    ),
  );
  const switcher = h(
    "button",
    {
      type: "button",
      class: "button plain small",
      onclick: () => {
        const showTable = table.hidden;
        table.hidden = !showTable;
        plot.hidden = showTable;
        if (legend) legend.hidden = showTable;
        switcher.lastChild.textContent = showTable ? "Show as chart" : "Show as table";
      },
    },
    icon("table-2"),
    h("span", {}, "Show as table"),
  );
  const node = h("section", { class: "panel chart" }, h("header", {}, h("h2", {}, title), switcher), legend, plot, table);

  const draw = () => {
    Chart.defaults.font.family = token("--font");
    Chart.defaults.font.size = 12;
    const surface = token("--surface");
    return new Chart(canvas, {
      type: "bar",
      data: {
        labels,
        datasets: series.map((item) => ({
          label: item.label,
          data: item.values,
          backgroundColor: item.colour(),
          borderColor: surface,
          borderWidth: series.length > 1 ? { top: 1, bottom: 1 } : 0,
          borderRadius: 4,
          maxBarThickness: 24,
        })),
      },
      options: baseOptions({ stacked: series.length > 1, horizontal, format, title }),
    });
  };
  const entry = { draw, chart: null };
  live.add(entry);
  // Pages are built off screen, so wait until the plot has a size before drawing in it.
  entry.observer = new ResizeObserver(([{ contentRect }]) => {
    if (contentRect.width === 0) return;
    entry.observer.disconnect();
    entry.chart = draw();
  });
  entry.observer.observe(plot);
  return node;
}

export function destroyCharts() {
  for (const entry of live) {
    entry.observer.disconnect();
    entry.chart?.destroy();
  }
  live.clear();
}

window.addEventListener("themechange", () => {
  for (const entry of live) {
    if (!entry.chart) continue;
    entry.chart.destroy();
    entry.chart = entry.draw();
  }
});

// --- Chart data shared by the dashboard and analytics pages ----------------------------

export function bucketLabels(report) {
  return report.timeline.map(({ start }) => {
    if (report.bucket === "hour") {
      return new Date(start).toLocaleTimeString("en", { hour: "numeric" });
    }
    // Dates arrive as plain days, so build them in local time to avoid shifting a day.
    const [year, month, day] = start.split("-").map(Number);
    return new Date(year, month - 1, day).toLocaleDateString("en", { day: "numeric", month: "short" });
  });
}

export function requestsChart(report) {
  // Series follow the fixed colour order, which keeps neighbouring colours distinct.
  const providers = [...report.providers].sort((a, b) => providerSlot(a.provider) - providerSlot(b.provider));
  return barChart({
    title: "Requests by provider",
    categoryName: report.bucket === "hour" ? "Hour" : "Day",
    labels: bucketLabels(report),
    series: providers.map((item) => ({
      label: item.provider_name,
      key: `slot-${providerSlot(item.provider)}`,
      colour: () => slotColour(item.provider),
      values: report.timeline.map((bucket) => bucket.requests_by_provider[item.provider] ?? 0),
    })),
  });
}
