import { api } from "../api.js";
import {
  assignColours,
  button,
  busy,
  confirmDialog,
  copyText,
  field,
  formatExact,
  h,
  icon,
  numberOrNull,
  segmented,
  toast,
  toastError,
} from "../ui.js";
import { modelOptions } from "./playground.js";

export async function render(root) {
  const [settings, providers, models] = await Promise.all([
    api.get("/settings"),
    api.get("/providers"),
    api.get("/models", { enabled_only: true }),
  ]);
  assignColours(providers);
  root.append(
    h("header", { class: "page-head" }, h("h1", {}, "Settings")),
    h(
      "div",
      { class: "stack" },
      section(
        "Appearance",
        "Saved in this browser.",
        segmented("Theme", [["system", "System", "monitor"], ["light", "Light", "sun"], ["dark", "Dark", "moon"]], document.documentElement.dataset.themeChoice, window.setTheme),
      ),
      section("Chat defaults", "Used for new conversations. The default and backup models also apply to API calls.", defaultsForm(settings.preferences, providers, models.data)),
      section("Use it from your code", "The gateway accepts the OpenAI request format, so existing OpenAI code works with every provider.", codeExamples(settings.gateway, models.data)),
      section("Stored data", settings.gateway.storage_is_temporary ? "Kept on this server only, and lost each time it restarts because no disk is attached." : "Conversations and usage history are kept where the gateway runs, and nowhere else.", dataActions()),
      section("Gateway", "Change these in .env or in your host's environment variables, then restart or redeploy.", gatewayDetails(settings.gateway)),
    ),
  );
}

const section = (title, detail, ...children) =>
  h("section", { class: "panel setting" }, h("div", {}, h("h2", {}, title), h("p", { class: "muted" }, detail)), h("div", {}, children));

function defaultsForm(preferences, providers, models) {
  const model = h("select", {}, h("option", { value: "" }, "First connected provider"), modelOptions(providers, models));
  if (preferences.default_provider) model.value = `${preferences.default_provider}/${preferences.default_model}`;
  if (model.selectedIndex === -1) model.value = "";
  const backup = h("select", {}, h("option", { value: "" }, "None"), modelOptions(providers, models));
  backup.value = preferences.backup_model ?? "";
  if (backup.selectedIndex === -1) backup.value = "";
  const system = h("textarea", { rows: 4, value: preferences.system_prompt, maxLength: 20_000, placeholder: "For example: Answer in simple English." });
  const temperature = h("input", { type: "number", min: 0, max: 2, step: 0.1, value: preferences.temperature ?? "", placeholder: "Model default" });
  const maxTokens = h("input", { type: "number", min: 1, max: 1_000_000, step: 1, value: preferences.max_tokens ?? "", placeholder: "Model default" });
  const save = button("Save defaults", { kind: "primary", type: "submit" });
  return h(
    "form",
    {
      onsubmit: (event) => {
        event.preventDefault();
        const chosen = models.find((item) => item.id === model.value);
        busy(save, async () => {
          try {
            await api.put("/settings", {
              default_provider: chosen?.provider ?? null,
              default_model: chosen?.model_id ?? null,
              backup_model: backup.value || null,
              system_prompt: system.value,
              temperature: numberOrNull(temperature),
              max_tokens: numberOrNull(maxTokens),
            });
            toast("Defaults saved.");
          } catch (error) {
            toastError(error);
          }
        });
      },
    },
    field("Default model", model),
    field("Backup model", backup, "Answers when the chosen provider is down, too slow, out of credit or rejects its key."),
    field("Instructions for the model", system),
    h("div", { class: "field-row" }, field("Temperature", temperature), field("Max tokens", maxTokens)),
    h("div", { class: "actions" }, save),
  );
}

function codeExamples(gateway, models) {
  const base = `${location.origin}/api/v1`;
  const chosen = models.find((item) => item.provider_ready) ?? models[0];
  const model = chosen?.id ?? "openai/gpt-6-luna";
  const examples = {
    curl: [
      `curl ${base}/chat/completions \\`,
      gateway.auth_enabled && `  -H "Authorization: Bearer YOUR_ACCESS_TOKEN" \\`,
      `  -H "Content-Type: application/json" \\`,
      `  -d '{"model": "${model}", "messages": [{"role": "user", "content": "Hello"}]}'`,
    ],
    python: [
      "from openai import OpenAI",
      "",
      "client = OpenAI(",
      `    base_url="${base}",`,
      `    api_key="${gateway.auth_enabled ? "YOUR_ACCESS_TOKEN" : "not-needed"}",`,
      ")",
      "reply = client.chat.completions.create(",
      `    model="${model}",`,
      '    messages=[{"role": "user", "content": "Hello"}],',
      ")",
      "print(reply.choices[0].message.content)",
    ],
    javascript: [
      `const response = await fetch("${base}/chat/completions", {`,
      '  method: "POST",',
      "  headers: {",
      '    "Content-Type": "application/json",',
      gateway.auth_enabled && '    Authorization: "Bearer YOUR_ACCESS_TOKEN",',
      "  },",
      `  body: JSON.stringify({ model: "${model}", messages: [{ role: "user", content: "Hello" }] }),`,
      "});",
      "const reply = await response.json();",
      "console.log(reply.choices[0].message.content);",
    ],
  };
  const text = (name) => examples[name].filter((line) => line !== false).join("\n");
  const code = h("code", {}, text("curl"));
  const copy = h("button", { type: "button", class: "button small", "aria-label": "Copy code", onclick: (event) => copyText(code.textContent, event.currentTarget) }, icon("copy"), h("span", {}, "Copy"));
  return [
    segmented("Language", [["curl", "curl"], ["python", "Python"], ["javascript", "JavaScript"]], "curl", (name) => (code.textContent = text(name))),
    h("div", { class: "code" }, h("pre", { tabIndex: 0 }, code), copy),
    h("p", {}, h("a", { href: "/docs", target: "_blank" }, "Open the interactive API reference", icon("external-link"))),
  ];
}

function dataActions() {
  const remove = (label, question, detail, path, noun) =>
    button(label, {
      iconName: "trash-2",
      kind: "danger-plain",
      onclick: async () => {
        if (!(await confirmDialog(question, detail, label))) return;
        try {
          const { deleted } = await api.delete(path);
          toast(`Deleted ${formatExact(deleted)} ${noun}${deleted === 1 ? "" : "s"}.`);
        } catch (error) {
          toastError(error);
        }
      },
    });
  return h(
    "div",
    { class: "actions" },
    remove("Delete all conversations", "Delete all conversations?", "Every saved conversation is deleted for good. Usage history is kept.", "/sessions", "conversation"),
    remove("Clear usage history", "Clear usage history?", "The dashboard and analytics start again from zero. Conversations are kept.", "/analytics", "request"),
  );
}

function gatewayDetails(gateway) {
  const rows = [
    ["Access token", gateway.auth_enabled ? "Required" : "Not required. Anyone who can open this address can use the gateway."],
    ["Database", gateway.database],
    ["Days start in time zone", gateway.time_zone],
    ["Encryption key", gateway.encryption_key_source === "environment" ? "From ENCRYPTION_KEY" : "From data/secret.key. Back this file up together with the database."],
    ["Chat requests", `${formatExact(gateway.chat_rate_limit_per_minute)} per minute for each client`],
    ["All API requests", `${formatExact(gateway.api_rate_limit_per_minute)} per minute for each client`],
    ["Provider timeout", `${formatExact(gateway.provider_timeout_seconds)} seconds`],
    ["Retries after an outage", formatExact(gateway.provider_max_retries)],
    ["Messages sent as context", `The latest ${formatExact(gateway.chat_history_limit)}`],
    ["Version", gateway.version],
  ];
  return [
    h("dl", { class: "details" }, rows.map(([term, value]) => h("div", {}, h("dt", {}, term), h("dd", {}, value)))),
    gateway.auth_enabled &&
      button("Sign out", {
        iconName: "log-out",
        onclick: async () => {
          await api.post("/auth/logout").catch(toastError);
          window.dispatchEvent(new Event("signed-out"));
        },
      }),
  ];
}
