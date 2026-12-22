import { api } from "../api.js";
import {
  assignColours,
  busy,
  button,
  confirmDialog,
  emptyState,
  field,
  formatNumber,
  h,
  icon,
  iconButton,
  isLocalServerOff,
  loading,
  notice,
  numberOrNull,
  openDialog,
  providerKey,
  statusChip,
  timeAgo,
  toast,
  toastError,
  toggle,
} from "../ui.js";

export async function render(root, [focusSlug]) {
  const list = h("div", { class: "stack" });
  const open = new Set(focusSlug ? [focusSlug] : []);
  const { gateway } = await api.get("/settings");

  async function refresh() {
    const [providers, models] = await Promise.all([api.get("/providers"), api.get("/models")]);
    assignColours(providers);
    list.replaceChildren(
      ...providers.map((provider) => providerPanel(provider, models.data.filter((model) => model.provider === provider.slug), { open, refresh })),
    );
  }

  root.append(
    h(
      "header",
      { class: "page-head" },
      h("div", {}, h("h1", {}, "Providers"), h("p", { class: "muted" }, "Connect the services you want to use. One is enough to start chatting.")),
      button("Add another provider", { iconName: "plus", onclick: () => addProviderDialog({ open, refresh }) }),
    ),
  );
  if (gateway.storage_is_temporary) {
    root.append(
      notice("quiet", "Keys saved here are lost when this server restarts", "Render clears the storage of services without a disk. To keep a key, set it in the Environment tab on Render, for example GROQ_API_KEY."),
    );
  }
  root.append(list);
  await refresh();
  if (focusSlug) {
    root.addEventListener("shown", () => document.getElementById(`provider-${focusSlug}`)?.scrollIntoView({ block: "start" }));
  }
}

function providerPanel(provider, models, context) {
  const { open, refresh } = context;
  const isOpen = open.has(provider.slug);
  const body = h("div", { class: "provider-body", id: `body-${provider.slug}`, hidden: !isOpen });
  const expand = button(isOpen ? "Hide details" : "Manage", {
    kind: "plain",
    "aria-expanded": String(isOpen),
    "aria-controls": body.id,
    onclick: () => {
      body.hidden = !body.hidden;
      if (body.hidden) open.delete(provider.slug);
      else open.add(provider.slug);
      expand.setAttribute("aria-expanded", String(!body.hidden));
      expand.lastChild.textContent = body.hidden ? "Manage" : "Hide details";
    },
  });
  body.append(connectionSection(provider, context), modelsSection(provider, models, context));

  const canTest = provider.status !== "not_configured";
  return h(
    "section",
    { class: "panel provider", id: `provider-${provider.slug}`, "aria-label": provider.name },
    h(
      "header",
      {},
      h(
        "div",
        { class: "provider-title" },
        providerKey(provider.slug),
        h("h2", {}, provider.name),
        statusChip(provider),
      ),
      h(
        "div",
        { class: "actions" },
        canTest && button("Test connection", { iconName: "refresh-cw", kind: "plain", onclick: (event) => busy(event.currentTarget, () => testConnection(provider, refresh)) }),
        expand,
        toggle(`${provider.name} is on`, provider.is_enabled, async (input) => {
          try {
            await api.patch(`/providers/${provider.slug}`, { is_enabled: input.checked });
            await refresh();
          } catch (error) {
            input.checked = !input.checked;
            toastError(error);
          }
        }),
      ),
    ),
    provider.status === "error" && notice(isLocalServerOff(provider) ? "quiet" : "bad", provider.status_message),
    body,
  );
}

async function testConnection(provider, refresh) {
  try {
    const result = await api.post(`/providers/${provider.slug}/test`);
    if (result.status === "connected") {
      toast(result.enabled_model_count ? `${provider.name} is connected.` : `${provider.name} is running but has no models yet.`);
    }
  } catch (error) {
    toastError(error);
  }
  await refresh();
}

// --- Connection ------------------------------------------------------------------------

function connectionSection(provider, { refresh }) {
  const children = [h("h3", {}, "Connection")];
  if (!provider.api_key_hint && provider.setup_steps.length && provider.status !== "connected") {
    children.push(
      h("ol", { class: "steps" }, provider.setup_steps.map((step) => h("li", {}, step))),
      h("p", {}, h("a", { href: provider.setup_url, target: "_blank", rel: "noopener noreferrer" }, provider.requires_api_key ? "Get an API key" : "Download Ollama", icon("external-link"))),
    );
  }
  if (provider.requires_api_key || !provider.is_builtin) children.push(keyForm(provider, refresh));
  children.push(provider.base_url_editable ? addressForm(provider, refresh) : h("p", { class: "muted" }, `Requests go to ${provider.base_url}`));
  if (provider.last_checked_at) children.push(h("p", { class: "muted" }, "Last checked ", timeAgo(provider.last_checked_at)));
  if (!provider.is_builtin) {
    children.push(
      button("Delete provider", {
        iconName: "trash-2",
        kind: "danger-plain",
        onclick: async () => {
          const sure = await confirmDialog(`Delete ${provider.name}?`, "Its API key and models are removed. Usage history is kept.", "Delete provider");
          if (!sure) return;
          try {
            await api.delete(`/providers/${provider.slug}`);
            toast(`${provider.name} was deleted.`);
          } catch (error) {
            toastError(error);
          }
          await refresh();
        },
      }),
    );
  }
  return h("div", { class: "connection" }, children);
}

function keyForm(provider, refresh) {
  const input = h("input", { type: "password", autocomplete: "off", required: true, spellcheck: false, placeholder: provider.api_key_hint ? "Paste a new key to replace it" : "Paste your API key" });
  const save = button("Save and test", { kind: "primary", type: "submit" });
  const sources = {
    saved: `Using the saved key ${provider.api_key_hint}. It is stored encrypted.`,
    environment: `Using the key ${provider.api_key_hint} from the ${provider.env_var} setting. A key saved here is used instead.`,
  };
  const noKey = provider.requires_api_key
    ? "Keys are encrypted before they are stored and are never sent back to the browser."
    : "This provider was added without a key. Save one here if it asks for it.";
  return h(
    "form",
    {
      onsubmit: (event) => {
        event.preventDefault();
        busy(save, async () => {
          try {
            await api.patch(`/providers/${provider.slug}`, { api_key: input.value });
            await testConnection(provider, refresh);
          } catch (error) {
            toastError(error);
          }
        });
      },
    },
    field("API key", input, sources[provider.api_key_source] ?? noKey),
    h(
      "div",
      { class: "actions" },
      save,
      provider.api_key_source === "saved" &&
        button("Remove key", {
          kind: "danger-plain",
          onclick: async () => {
            if (!(await confirmDialog(`Remove the ${provider.name} key?`, "The gateway forgets this key. You can paste it again later.", "Remove key"))) return;
            try {
              await api.delete(`/providers/${provider.slug}/api-key`);
              toast("The key was removed.");
            } catch (error) {
              toastError(error);
            }
            await refresh();
          },
        }),
    ),
  );
}

function addressForm(provider, refresh) {
  const input = h("input", { type: "url", value: provider.base_url, required: true, spellcheck: false });
  const save = button("Save address", { type: "submit" });
  return h(
    "form",
    {
      onsubmit: (event) => {
        event.preventDefault();
        busy(save, async () => {
          try {
            const result = await api.patch(`/providers/${provider.slug}`, { base_url: input.value });
            if (result.status === "not_configured") {
              toast("Address saved. Enter the API key for the new address.");
              await refresh();
            } else {
              await testConnection(provider, refresh);
            }
          } catch (error) {
            toastError(error);
          }
        });
      },
    },
    field("Address", input, provider.is_builtin ? undefined : "Changing the address also removes the saved key, so it is never sent somewhere new."),
    h("div", { class: "actions" }, save),
  );
}

// --- Models ----------------------------------------------------------------------------

function modelsSection(provider, models, { refresh }) {
  const act = async (action, done) => {
    try {
      await action();
      if (done) toast(done);
    } catch (error) {
      toastError(error);
    }
    await refresh();
  };
  const row = (model) =>
    h(
      "tr",
      { class: model.is_enabled ? "" : "off" },
      h(
        "td",
        {},
        h("span", { class: "model-name" }, model.display_name, model.is_default && h("span", { class: "chip quiet" }, icon("star"), "Default")),
        h("small", {}, model.model_id),
      ),
      h("td", { class: "number" }, model.context_window ? formatNumber(model.context_window) : "–"),
      h(
        "td",
        {},
        h(
          "div",
          { class: "actions end" },
          !model.is_default && iconButton(`Make ${model.display_name} the default`, "star", { onclick: () => act(() => api.patch(`/models/${model.registry_id}`, { is_default: true }), `${model.display_name} is now the default.`) }),
          iconButton(`Edit ${model.display_name}`, "sliders-horizontal", { onclick: () => modelDialog(model, refresh) }),
          iconButton(`Remove ${model.display_name}`, "trash-2", {
            onclick: async () => {
              if (await confirmDialog(`Remove ${model.display_name}?`, "It disappears from the model list. You can add it again from Browse models.", "Remove model")) {
                act(() => api.delete(`/models/${model.registry_id}`), `${model.display_name} was removed.`);
              }
            },
          }),
          toggle(`${model.display_name} is available`, model.is_enabled, (input) => act(() => api.patch(`/models/${model.registry_id}`, { is_enabled: input.checked }))),
        ),
      ),
    );

  const canBrowse = provider.status !== "not_configured";
  return h(
    "div",
    { class: "models" },
    h(
      "div",
      { class: "section-head" },
      h("h3", {}, "Models"),
      h(
        "div",
        { class: "actions" },
        button("Browse models", {
          iconName: "search",
          kind: "secondary small",
          disabled: !canBrowse,
          title: canBrowse ? "" : "Add an API key first",
          onclick: () => browseDialog(provider, refresh),
        }),
        button("Add by ID", { iconName: "plus", kind: "secondary small", onclick: () => addModelDialog(provider, refresh) }),
      ),
    ),
    models.length
      ? h(
          "div",
          { class: "table-wrap" },
          h("table", {}, h("thead", {}, h("tr", {}, h("th", {}, "Model"), h("th", { class: "number" }, "Context"), h("th", {}, h("span", { class: "visually-hidden" }, "Actions")))), h("tbody", {}, models.map(row))),
        )
      : h("p", { class: "muted" }, provider.requires_api_key ? "No models yet. Browse the provider's list or add one by its ID." : "No models yet. They are added when you test the connection."),
  );
}

function modelDialog(model, refresh) {
  const name = h("input", { type: "text", value: model.display_name, required: true, maxLength: 200 });
  const temperature = h("input", { type: "number", min: 0, max: 2, step: 0.1, value: model.default_temperature ?? "", placeholder: "Provider default" });
  const maxTokens = h("input", { type: "number", min: 1, max: 1_000_000, step: 1, value: model.default_max_tokens ?? "", placeholder: "Provider default" });
  const accepts = h("input", { type: "checkbox", checked: model.supports_temperature, onchange: () => (temperature.disabled = !accepts.checked) });
  temperature.disabled = !model.supports_temperature;
  formDialog(
    model.model_id,
    [
      field("Name", name),
      h("label", { class: "check" }, accepts, "This model accepts temperature and top_p"),
      field("Default temperature", temperature, "0 is the most predictable, 2 the most varied."),
      field("Default max tokens", maxTokens, "The longest answer allowed when a request does not say."),
    ],
    "Save changes",
    async () => {
      await api.patch(`/models/${model.registry_id}`, {
        display_name: name.value,
        supports_temperature: accepts.checked,
        default_temperature: numberOrNull(temperature),
        default_max_tokens: numberOrNull(maxTokens),
      });
      toast("Changes saved.");
      await refresh();
    },
  );
}

function addModelDialog(provider, refresh) {
  const id = h("input", { type: "text", required: true, spellcheck: false, maxLength: 200 });
  const name = h("input", { type: "text", maxLength: 200, placeholder: "Same as the ID" });
  formDialog(
    `Add a ${provider.name} model`,
    [field("Model ID", id, "Exactly as the provider writes it."), field("Name", name)],
    "Add model",
    async () => {
      const added = await api.post(`/providers/${provider.slug}/models`, { model_id: id.value, display_name: name.value.trim() || null });
      toast(`${added.display_name} was added.`);
      await refresh();
    },
  );
}

async function browseDialog(provider, refresh) {
  const results = h("ul", { class: "browse-list" });
  const search = h("input", { type: "search", "aria-label": "Search models", placeholder: "Search models" });
  const content = h("div", { class: "dialog-body" }, loading(`Asking ${provider.name} for its models`));
  let changed = false;
  const dialog = openDialog(`${provider.name} models`, content, { wide: true });
  dialog.addEventListener("close", () => changed && refresh());

  let models;
  try {
    models = await api.get(`/providers/${provider.slug}/available-models`);
  } catch (error) {
    content.replaceChildren(notice("bad", error.message, error.hint));
    return;
  }
  const LIMIT = 100;
  const show = () => {
    const words = search.value.toLowerCase().split(/\s+/).filter(Boolean);
    const matches = models.filter((model) => words.every((word) => `${model.model_id} ${model.display_name}`.toLowerCase().includes(word)));
    results.replaceChildren(
      ...matches.slice(0, LIMIT).map((model) =>
        h(
          "li",
          {},
          h("span", {}, model.display_name, model.display_name !== model.model_id && h("small", {}, model.model_id)),
          h("span", { class: "muted number" }, model.context_window ? `${formatNumber(model.context_window)} context` : ""),
          model.is_added
            ? h("span", { class: "chip quiet" }, icon("check"), "Added")
            : button("Add", {
                kind: "secondary small",
                "aria-label": `Add ${model.display_name}`,
                onclick: (event) =>
                  busy(event.currentTarget, async () => {
                    try {
                      await api.post(`/providers/${provider.slug}/models`, model);
                      model.is_added = true;
                      changed = true;
                      show();
                    } catch (error) {
                      toastError(error);
                    }
                  }),
              }),
        ),
      ),
      ...(matches.length > LIMIT ? [h("li", { class: "muted" }, `${formatNumber(matches.length - LIMIT)} more. Search to narrow the list.`)] : []),
      ...(matches.length === 0 ? [h("li", { class: "muted" }, "No models match.")] : []),
    );
  };
  search.addEventListener("input", show);
  content.replaceChildren(...(models.length ? [search, results] : [emptyState("No models found", "The provider answered but listed no chat models.")]));
  show();
  search.focus();
}

function addProviderDialog({ open, refresh }) {
  const name = h("input", { type: "text", required: true, minLength: 2, maxLength: 60, placeholder: "Mistral" });
  const address = h("input", { type: "url", required: true, spellcheck: false, placeholder: "https://api.example.com/v1" });
  const key = h("input", { type: "password", autocomplete: "off", required: true });
  const needsKey = h("input", {
    type: "checkbox",
    checked: true,
    onchange: () => {
      key.disabled = !needsKey.checked;
      key.required = needsKey.checked;
    },
  });
  formDialog(
    "Add another provider",
    [
      h("p", { class: "muted" }, "Works with any service that offers an OpenAI-compatible API, including LM Studio and vLLM."),
      field("Name", name),
      field("Address", address, "The part before /chat/completions."),
      h("label", { class: "check" }, needsKey, "This provider needs an API key"),
      field("API key", key),
    ],
    "Add provider",
    async () => {
      const provider = await api.post("/providers", {
        name: name.value,
        base_url: address.value,
        requires_api_key: needsKey.checked,
        api_key: needsKey.checked ? key.value : null,
      });
      open.add(provider.slug);
      await testConnection(provider, refresh);
    },
  );
}

function formDialog(title, fields, actionLabel, submit) {
  const problem = h("div");
  const save = button(actionLabel, { kind: "primary", type: "submit" });
  const dialog = openDialog(
    title,
    h(
      "form",
      {
        class: "dialog-body",
        onsubmit: (event) => {
          event.preventDefault();
          busy(save, async () => {
            try {
              await submit();
              dialog.close();
            } catch (error) {
              problem.replaceChildren(notice("bad", error.message, error.hint));
            }
          });
        },
      },
      fields,
      problem,
      h("div", { class: "actions end" }, button("Cancel", { onclick: () => dialog.close() }), save),
    ),
  );
}
