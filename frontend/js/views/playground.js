import { api } from "../api.js";
import { renderMarkdown } from "../markdown.js";
import {
  assignColours,
  button,
  confirmDialog,
  copyText,
  emptyState,
  field,
  formatDuration,
  formatExact,
  h,
  icon,
  iconButton,
  notice,
  numberOrNull,
  openDialog,
  providerKey,
  toast,
  toastError,
} from "../ui.js";

// Errors that are fixed on the Providers page rather than by trying again.
const SETUP_ERRORS = new Set(["invalid_api_key", "access_denied", "provider_not_configured", "provider_disabled", "unsupported_model"]);

// Survives leaving the page, so a half-written prompt is not lost.
let draft = "";

export async function render(root, [sessionId]) {
  const [providers, modelList, settings, sessions, opened] = await Promise.all([
    api.get("/providers"),
    api.get("/models", { enabled_only: true }),
    api.get("/settings"),
    api.get("/sessions"),
    sessionId
      ? api.get(`/sessions/${encodeURIComponent(sessionId)}`).catch((error) => {
          if (error.status !== 404) throw error;
          toast("That conversation no longer exists.", "bad");
          history.replaceState(null, "", "#/playground");
          return null;
        })
      : null,
  ]);
  assignColours(providers);
  const names = new Map(modelList.data.map((model) => [model.id, model]));
  const usable = modelList.data.filter((model) => model.provider_ready);
  const { preferences } = settings;

  const state = {
    session: opened,
    modelId: pickModel(opened, preferences, usable),
    systemPrompt: opened ? (opened.system_prompt ?? "") : preferences.system_prompt,
    temperature: preferences.temperature,
    maxTokens: preferences.max_tokens,
    pending: false,
    left: false,
  };

  // --- Conversation list ---------------------------------------------------------------

  const history_ = h("ul", { class: "sessions" });
  const showSessions = (items) => {
    history_.replaceChildren(
      ...(items.length ? items.map(sessionItem) : [h("li", { class: "muted" }, "Your conversations appear here.")]),
    );
  };
  const refreshSessions = async () => showSessions(await api.get("/sessions"));

  function sessionItem(item) {
    return h(
      "li",
      { class: item.id === state.session?.id ? "current" : "" },
      h("a", { href: `#/playground/${item.id}`, "aria-current": item.id === state.session?.id ? "true" : undefined, title: item.title }, item.title),
      iconButton(`Rename ${item.title}`, "pencil", { onclick: () => renameSession(item) }),
      iconButton(`Delete ${item.title}`, "trash-2", { onclick: () => deleteSession(item) }),
    );
  }

  function renameSession(item) {
    const input = h("input", { type: "text", value: item.title, required: true, maxLength: 120 });
    const dialog = openDialog(
      "Rename conversation",
      h(
        "form",
        {
          class: "dialog-body",
          onsubmit: async (event) => {
            event.preventDefault();
            try {
              const renamed = await api.patch(`/sessions/${item.id}`, { title: input.value });
              if (state.session?.id === item.id) {
                state.session.title = renamed.title;
                title.textContent = renamed.title;
              }
              dialog.close();
              await refreshSessions();
            } catch (error) {
              toastError(error);
            }
          },
        },
        field("Name", input),
        h("div", { class: "actions end" }, button("Cancel", { onclick: () => dialog.close() }), button("Save name", { kind: "primary", type: "submit" })),
      ),
    );
    input.select();
  }

  async function deleteSession(item) {
    if (!(await confirmDialog("Delete this conversation?", `"${item.title}" and its messages are deleted for good.`, "Delete conversation"))) return;
    try {
      await api.delete(`/sessions/${item.id}`);
      if (state.session?.id === item.id) location.hash = "#/playground";
      else await refreshSessions();
    } catch (error) {
      toastError(error);
    }
  }

  // --- Header --------------------------------------------------------------------------

  const title = h("h1", {}, opened?.title ?? "New conversation");
  const modelSelect = h("select", { "aria-label": "Model", onchange: () => (state.modelId = modelSelect.value) });
  const providerSelect = h(
    "select",
    { "aria-label": "Provider", onchange: () => showModels() },
    providers.map((item) => h("option", { value: item.slug, disabled: !item.is_ready }, item.is_ready ? item.name : `${item.name} (not connected)`)),
  );
  // Keeps the chosen model if this provider has it, otherwise picks the provider's default.
  function showModels() {
    const own = usable.filter((model) => model.provider === providerSelect.value);
    modelSelect.replaceChildren(...own.map((model) => h("option", { value: model.id }, model.display_name)));
    if (!own.some((model) => model.id === state.modelId)) {
      state.modelId = (own.find((model) => model.is_default) ?? own[0])?.id;
    }
    modelSelect.value = state.modelId;
  }
  if (state.modelId) {
    providerSelect.value = names.get(state.modelId).provider;
    showModels();
  }
  const clear = iconButton("Clear conversation", "eraser", {
    onclick: async () => {
      if (!(await confirmDialog("Clear this conversation?", "All of its messages are deleted. The conversation itself stays in the list.", "Clear conversation"))) return;
      try {
        await api.delete(`/sessions/${state.session.id}/messages`);
        messages.replaceChildren(welcome());
        clear.disabled = true;
        toast("Conversation cleared.");
      } catch (error) {
        toastError(error);
      }
    },
  });
  clear.disabled = !opened?.messages.length;
  const historyToggle = iconButton("Conversations", "history", {
    class: "history-toggle",
    "aria-expanded": "false",
    onclick: () => historyToggle.setAttribute("aria-expanded", String(root.classList.toggle("history-open"))),
  });

  // --- Messages ------------------------------------------------------------------------

  const messages = h("div", { class: "messages", role: "log", "aria-label": "Conversation" });
  const scroller = h("div", { class: "scroller" }, messages);
  const scrollDown = () => (scroller.scrollTop = scroller.scrollHeight);

  const userMessage = (text) => h("article", { class: "message user", "aria-label": "You" }, h("div", {}, text));

  function assistantMessage({ content, provider, model, tokens, latency, finishReason, warnings = [] }) {
    const known = names.get(`${provider}/${model}`);
    return h(
      "article",
      { class: "message assistant", "aria-label": "Answer" },
      renderMarkdown(content),
      finishReason === "length" && h("p", { class: "muted" }, "The answer stopped at the token limit. Raise max tokens for longer answers."),
      warnings.map((text) => h("p", { class: "muted" }, text)),
      h(
        "footer",
        {},
        providerKey(provider),
        h("span", {}, known?.display_name ?? model),
        h("span", {}, `${formatExact(tokens ?? 0)} tokens`),
        h("span", {}, formatDuration(latency)),
        h("button", { type: "button", class: "button plain small", onclick: (event) => copyText(content, event.currentTarget) }, icon("copy"), h("span", {}, "Copy")),
      ),
    );
  }

  function welcome() {
    if (!usable.length) {
      return emptyState(
        "Connect a provider to start chatting",
        "Add an API key for OpenAI, Gemini, Claude, Groq or OpenRouter, or run a model on this computer with Ollama.",
        button("Set up a provider", { kind: "primary", onclick: () => (location.hash = "#/providers") }),
      );
    }
    return emptyState("Ask anything", "Choose a model above and write a prompt. You can switch models partway through; the next one sees the whole conversation.");
  }

  messages.append(
    ...(opened?.messages.length
      ? opened.messages.map((item) =>
          item.role === "user"
            ? userMessage(item.content)
            : assistantMessage({ content: item.content, provider: item.provider_slug, model: item.model_id, tokens: item.total_tokens, latency: item.latency_ms, finishReason: item.finish_reason }),
        )
      : [welcome()]),
  );

  // --- Sending -------------------------------------------------------------------------

  const input = h("textarea", {
    rows: 1,
    value: draft,
    placeholder: usable.length ? "Write a prompt" : "Connect a provider first",
    "aria-label": "Prompt",
    disabled: !usable.length,
    maxLength: 200_000,
    oninput: () => {
      draft = input.value;
      resizeInput();
      updateSend();
    },
    onkeydown: (event) => {
      if (event.key === "Enter" && !event.shiftKey && !event.isComposing) {
        event.preventDefault();
        submit();
      }
    },
  });
  const send = iconButton("Send", "arrow-up", { class: "send", type: "submit" });
  const updateSend = () => (send.disabled = state.pending || !input.value.trim() || !usable.length);
  const resizeInput = () => {
    input.style.height = "auto";
    input.style.height = `${Math.min(input.scrollHeight, 220)}px`;
  };

  function submit() {
    const prompt = input.value.trim();
    if (!prompt || state.pending || !usable.length) return;
    input.value = "";
    draft = "";
    resizeInput();
    messages.querySelector(".empty")?.remove();
    const mine = userMessage(prompt);
    messages.append(mine);
    ask(prompt, mine);
  }

  async function ask(prompt, mine) {
    state.pending = true;
    updateSend();
    const chosen = names.get(state.modelId);
    const seconds = h("span");
    const waiting = h("div", { class: "message waiting", role: "status" }, h("span", { class: "dots" }, h("i"), h("i"), h("i")), `Waiting for ${chosen.provider_name}`, seconds);
    messages.append(waiting);
    scrollDown();
    const started = Date.now();
    const timer = setInterval(() => (seconds.textContent = `${Math.round((Date.now() - started) / 1000)} s`), 1000);

    try {
      const reply = await api.post("/chat/completions", {
        provider: chosen.provider,
        model: chosen.model_id,
        prompt,
        system_prompt: state.systemPrompt.trim() || null,
        temperature: chosen.supports_temperature ? state.temperature : null,
        max_tokens: state.maxTokens,
        session_id: state.session?.id ?? null,
        save_session: true,
      });
      waiting.replaceWith(
        assistantMessage({
          content: reply.choices[0].message.content,
          provider: reply.provider,
          model: reply.model,
          tokens: reply.usage.total_tokens,
          latency: reply.latency_ms,
          finishReason: reply.choices[0].finish_reason,
          warnings: reply.warnings,
        }),
      );
      if (!state.left) await conversationSaved(reply.session_id);
    } catch (error) {
      waiting.replaceWith(failedMessage(error, prompt, mine));
    } finally {
      clearInterval(timer);
      state.pending = false;
      updateSend();
      scrollDown();
    }
  }

  async function conversationSaved(id) {
    clear.disabled = !id;
    if (id && !state.session) {
      state.session = { id, title: "" };
      // Point the address at this conversation without rebuilding the page.
      history.replaceState(null, "", `#/playground/${id}`);
    }
    const items = await api.get("/sessions").catch(() => null);
    if (!items) return;
    showSessions(items);
    const current = items.find((item) => item.id === state.session?.id);
    if (current) title.textContent = state.session.title = current.title;
  }

  function failedMessage(error, prompt, mine) {
    const failed = notice(
      "bad",
      error.message,
      error.hint,
      button("Try again", {
        iconName: "refresh-cw",
        kind: "secondary small",
        onclick: () => {
          if (state.pending) return;
          failed.remove();
          ask(prompt, mine);
        },
      }),
      button("Edit prompt", {
        iconName: "pencil",
        kind: "plain small",
        onclick: () => {
          failed.remove();
          mine.remove();
          input.value = draft = prompt;
          resizeInput();
          updateSend();
          input.focus();
        },
      }),
      SETUP_ERRORS.has(error.code) && button("Open provider settings", { kind: "plain small", onclick: () => (location.hash = `#/providers/${error.provider ?? ""}`) }),
    );
    return failed;
  }

  // --- Options -------------------------------------------------------------------------

  function openOptions() {
    const chosen = names.get(state.modelId);
    const system = h("textarea", { rows: 5, value: state.systemPrompt, maxLength: 20_000, placeholder: "For example: Answer in simple English." });
    const temperature = h("input", { type: "number", min: 0, max: 2, step: 0.1, value: state.temperature ?? "", placeholder: "Model default", disabled: chosen && !chosen.supports_temperature });
    const maxTokens = h("input", { type: "number", min: 1, max: 1_000_000, step: 1, value: state.maxTokens ?? "", placeholder: "Model default" });
    const dialog = openDialog(
      "Conversation options",
      h(
        "form",
        {
          class: "dialog-body",
          onsubmit: (event) => {
            event.preventDefault();
            state.systemPrompt = system.value;
            if (!temperature.disabled) state.temperature = numberOrNull(temperature);
            state.maxTokens = numberOrNull(maxTokens);
            dialog.close();
            toast("Options apply from your next message.");
          },
        },
        field("Instructions for the model", system, "Sent before every message in this conversation."),
        field("Temperature", temperature, temperature.disabled ? `${chosen.display_name} does not accept a temperature.` : "0 is the most predictable, 2 the most varied."),
        field("Max tokens", maxTokens, "The longest answer allowed. Some models also spend this on thinking."),
        h("div", { class: "actions end" }, button("Cancel", { onclick: () => dialog.close() }), button("Apply", { kind: "primary", type: "submit" })),
      ),
    );
  }

  // --- Layout --------------------------------------------------------------------------

  showSessions(sessions);
  updateSend();
  root.append(
    h("aside", { "aria-label": "Conversations" }, h("a", { class: "button secondary", href: "#/playground", onclick: startNew }, icon("plus"), h("span", {}, "New conversation")), history_),
    h(
      "section",
      { class: "conversation" },
      h("header", {}, historyToggle, title, h("div", { class: "actions" }, usable.length > 0 && [providerSelect, modelSelect], iconButton("Conversation options", "sliders-horizontal", { onclick: openOptions }), clear)),
      scroller,
      h(
        "form",
        {
          class: "composer",
          onsubmit: (event) => {
            event.preventDefault();
            submit();
          },
        },
        h("div", {}, input, send),
        h("small", {}, "Enter to send, Shift + Enter for a new line"),
      ),
    ),
  );
  root.addEventListener("shown", () => {
    scrollDown();
    resizeInput();
    if (usable.length && window.matchMedia("(hover: hover)").matches) input.focus();
  });

  function startNew(event) {
    // Already on the new-conversation address: the hash will not change, so reload the view.
    if (location.hash === "#/playground") {
      event.preventDefault();
      window.dispatchEvent(new HashChangeEvent("hashchange"));
    }
  }

  return () => (state.left = true);
}

function pickModel(session, preferences, usable) {
  const wanted = [
    session && `${session.provider_slug}/${session.model_id}`,
    preferences.default_provider && `${preferences.default_provider}/${preferences.default_model}`,
  ];
  for (const id of wanted) {
    if (usable.some((model) => model.id === id)) return id;
  }
  return (usable.find((model) => model.is_default) ?? usable[0])?.id;
}

export function modelOptions(providers, models) {
  return providers.map((provider) => {
    const own = models.filter((model) => model.provider === provider.slug);
    if (!own.length) return null;
    const label = provider.is_ready ? provider.name : `${provider.name} (not connected)`;
    return h("optgroup", { label, disabled: !provider.is_ready }, own.map((model) => h("option", { value: model.id }, model.display_name)));
  });
}
