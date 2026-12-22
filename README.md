# Multi-Provider LLM Gateway

One interface and one API for OpenAI, Google Gemini, Anthropic Claude, Groq, OpenRouter and local Ollama models.

Each provider has its own request format, error codes and token counts. The gateway hides those differences: you send one kind of request, choose a provider and model, and always get the same JSON back. It also records what every request cost in time and tokens.

![Dashboard](docs/screenshots/dashboard.png)

**Contents:** [Run it in VS Code](#run-it-in-vs-code) · [Environment variables](#environment-variables) · [Using the API](#using-the-api) · [Push to GitLab](#push-to-gitlab) · [Deploy to Vercel](#deploy-to-vercel) · [Architecture](#architecture) · [Tests](#tests) · [Troubleshooting](#troubleshooting)

## Prerequisites

- [Python](https://www.python.org/downloads/) 3.11 or newer. On Windows, tick **Add python.exe to PATH** in the installer
- [Git](https://git-scm.com/downloads)
- [VS Code](https://code.visualstudio.com/) with the Python extension. VS Code offers to install it when you open the project
- An API key from one provider, or [Ollama](https://ollama.com/download) for a model on your own computer

There is one program to run. It serves both the API and the web interface, so there is no separate frontend to install or build.

## Run it in VS Code

1. Choose **File > Open Folder** and select `multi-provider-llm-gateway`.
2. Open a terminal with **Terminal > New Terminal**.
3. Install and start the gateway.

**Windows PowerShell**

```powershell
py -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install -r requirements-dev.txt
Copy-Item .env.example .env
code .env
python run.py
```

**macOS and Linux**

```bash
python3 -m venv .venv
source .venv/bin/activate
python -m pip install -r requirements-dev.txt
cp .env.example .env
python run.py
```

4. Open <http://localhost:8000>, go to **Providers**, paste one API key and choose **Save and test**. You can also put the key in `.env`, for example `GROQ_API_KEY=...`, and restart.
5. Open the **Playground** and send a prompt.
6. Test every connected provider at once. Leave the gateway running and open a second terminal:

   ```powershell
   python scripts/check_gateway.py
   ```

   It sends one very short prompt to each connected provider and shows `OK` or `FAIL` for each.

Press **Ctrl + C** to stop the gateway. After the first time you only need to activate the environment and run `python run.py`, or press **F5** in VS Code and choose **Run the gateway**.

If PowerShell refuses to run the activation script, run this once in the same terminal and try again: `Set-ExecutionPolicy -Scope Process RemoteSigned`

## Environment variables

On your computer, settings go in the `.env` file. Online, the same names go in the environment variables of your Vercel project. `.env` is never uploaded, because Git ignores it.

| Variable | Purpose | Where to get it | On your computer | On Vercel |
| --- | --- | --- | --- | --- |
| `OPENAI_API_KEY` | OpenAI models | <https://platform.openai.com/api-keys> | Any one key | Any one key |
| `GEMINI_API_KEY` | Google Gemini models | <https://aistudio.google.com/apikey> | Any one key | Any one key |
| `ANTHROPIC_API_KEY` | Claude models | <https://platform.claude.com/settings/keys> | Any one key | Any one key |
| `GROQ_API_KEY` | Models hosted by Groq | <https://console.groq.com/keys> | Any one key | Any one key |
| `OPENROUTER_API_KEY` | Models through OpenRouter | <https://openrouter.ai/settings/keys> | Any one key | Any one key |
| `OLLAMA_BASE_URL` | Address of a local Ollama server | Already filled in | Optional | Not used |
| `GATEWAY_ACCESS_TOKEN` | The password for your gateway | Make one, see below | Optional | **Required** |
| `ENCRYPTION_KEY` | Encrypts API keys saved in the interface | Make one, see below | Optional | **Required** |
| `DATABASE_URL` | Address of the PostgreSQL database | Vercel fills it in when you connect Neon | Leave empty | **Required** |
| `TIMEZONE` | When a day starts in the usage charts | For example `Asia/Kolkata` | Optional | Recommended |

Make a password and an encryption key with these two commands:

```powershell
python -c "import secrets; print(secrets.token_urlsafe(32))"
python -c "from cryptography.fernet import Fernet; print(Fernet.generate_key().decode())"
```

Use different values online than on your computer, and keep a copy of the online encryption key: without it, saved API keys cannot be read. `.env.example` explains the remaining settings, such as rate limits and timeouts.

## Features

- **Dashboard:** total requests, active providers, tokens, response time, success rate and recent activity. A routing board shows how traffic is split between providers.
- **Provider management:** add, test, replace and remove keys, turn providers on and off, and see why a connection fails.
- **Model selection:** browse a provider's live model list, set a default, and give each model its own temperature and token limit.
- **Playground:** saved conversations, Markdown answers, copy buttons, a loading indicator, and errors that say what to do next. You can switch provider in the middle of a conversation.
- **Unified API:** `POST /api/v1/chat/completions`, compatible with the official OpenAI SDKs.
- **Automatic fallback:** choose a backup model, and it answers when a provider is down, too slow, out of credit or rejects its key.
- **Analytics:** usage by provider, model, hour and day, a filterable request log, and CSV export.
- **Custom providers:** connect any service with an OpenAI-compatible API (Mistral, DeepSeek, Together, LM Studio, vLLM) from the interface, with no code.
- **Settings:** light and dark themes, chat defaults, data deletion, and ready-to-copy code examples.

## Using the API

```bash
curl http://localhost:8000/api/v1/chat/completions \
  -H "Content-Type: application/json" \
  -d '{"model": "groq/llama-3.3-70b-versatile", "messages": [{"role": "user", "content": "Hello"}]}'
```

```json
{
  "id": "chatcmpl-9f2c...",
  "object": "chat.completion",
  "created": 1797849300,
  "provider": "groq",
  "model": "llama-3.3-70b-versatile",
  "choices": [
    {"index": 0, "message": {"role": "assistant", "content": "Hello! How can I help?"}, "finish_reason": "stop"}
  ],
  "usage": {"prompt_tokens": 36, "completion_tokens": 8, "total_tokens": 44},
  "latency_ms": 412,
  "session_id": null,
  "warnings": []
}
```

Existing OpenAI code works after changing two lines:

```python
from openai import OpenAI

client = OpenAI(base_url="http://localhost:8000/api/v1", api_key="not-needed")
reply = client.chat.completions.create(
    model="anthropic/claude-haiku-5-5",
    messages=[{"role": "user", "content": "Hello"}],
)
print(reply.choices[0].message.content)
```

| Method | Path | Purpose |
| --- | --- | --- |
| POST | `/api/v1/chat/completions` | Send a prompt to any provider |
| GET, POST | `/api/v1/providers` | List providers, add a custom one |
| PATCH, DELETE | `/api/v1/providers/{slug}` | Change or delete a provider |
| POST | `/api/v1/providers/{slug}/test` | Check the connection and key |
| GET | `/api/v1/models` | List models |
| GET | `/api/v1/sessions` | List saved conversations |
| GET | `/api/v1/analytics` | Usage report |
| GET | `/api/v1/analytics/requests` | Request log |

[docs/API.md](docs/API.md) covers every endpoint and error code. An interactive reference runs at <http://localhost:8000/docs>.

### Fallback

```json
{
  "model": "groq/llama-3.3-70b-versatile",
  "messages": [{"role": "user", "content": "Hello"}],
  "fallbacks": ["gemini/gemini-3.8-flash"]
}
```

If Groq cannot answer, Gemini does, and the response says so in `fallback_from` and `warnings`. To apply one backup to every request, choose it under **Settings > Backup model**. A prompt that a provider refuses is not sent to another one.

## Push to GitLab

1. On <https://gitlab.com>, choose **New project > Create blank project** and name it `multi-provider-llm-gateway`. Create it under **your own username**, and clear **Initialize repository with a README**.

   A free Vercel account cannot deploy a private project that belongs to a GitLab group.

2. In the VS Code terminal, check whether the folder already uses Git:

   ```powershell
   git remote -v
   ```

3. **If that shows "not a git repository"**, set it up. Use the email address of your GitLab account:

   ```powershell
   git init
   git config user.name "Your Name"
   git config user.email "you@example.com"
   git add .
   git status --short
   ```

   Read the list. `.env`, `.venv`, `data` and `logs` must **not** be in it. Then:

   ```powershell
   git commit -m "Add Multi-Provider LLM Gateway"
   git branch -M main
   git remote add origin https://gitlab.com/YOUR_USERNAME/multi-provider-llm-gateway.git
   git push -u origin main
   ```

   **If it already lists a remote**, such as GitHub, keep it and add GitLab next to it:

   ```powershell
   git add .
   git status --short
   git commit -m "Add Vercel deployment, PostgreSQL support and fallback"
   git remote add gitlab https://gitlab.com/YOUR_USERNAME/multi-provider-llm-gateway.git
   git push -u gitlab main
   ```

4. **Signing in.** On Windows, Git normally opens a browser window where you sign in to GitLab. If it asks for a password instead, create a token in GitLab under **your avatar > Edit profile > Access tokens** with only the `write_repository` scope, and paste it as the password. Never put a token in the repository address or in a file.

If GitLab rejects the push because the project is not empty, stop. Do not use `--force`: it would erase what is there. Create a new empty project instead.

For later changes: `git add .`, then `git commit -m "Describe the change"`, then `git push`.

### GitLab CI/CD

[`.gitlab-ci.yml`](.gitlab-ci.yml) checks every push:

| Stage | What it does |
| --- | --- |
| install | Installs the packages and checks that they fit together |
| lint | Checks the Python and JavaScript code |
| test | Runs all tests twice, on SQLite and on PostgreSQL |
| build | Starts the app the way Vercel does and checks that it responds |
| check | Makes sure no secret files were committed |

There is no deployment job, because Vercel deploys by itself. A push to `main` goes live even if the pipeline is still running, so make changes on a branch and merge them when the pipeline is green.

**The pipeline needs no variables or keys.** One optional job, `check-production`, tests your live site when you start it by hand. To use it, go to **Settings > CI/CD > Variables > Add variable** and add:

| Key | Value | Visibility | Protect variable |
| --- | --- | --- | --- |
| `PRODUCTION_URL` | `https://your-project.vercel.app` | Visible | Yes |
| `GATEWAY_ACCESS_TOKEN` | The same value as on Vercel | **Masked and hidden** | Yes |

Clear **Expand variable reference** for the token. Do not add provider API keys here; nothing in the pipeline uses them.

## Deploy to Vercel

1. **Import the project.** Sign in at <https://vercel.com/new>, connect GitLab and import `multi-provider-llm-gateway`. Keep the detected **FastAPI** preset, and leave the root directory, build command and output directory as they are.
2. **Add the settings** under **Environment Variables** on the same page, before deploying. Mark the first three as secret if you are asked:
   - `GATEWAY_ACCESS_TOKEN`
   - `ENCRYPTION_KEY`
   - one provider key, such as `GROQ_API_KEY`
   - `TIMEZONE`, for example `Asia/Kolkata`
3. **Deploy.** The site opens with a page called "some settings are missing". That is expected: the database comes next.
4. **Add the database.** In the project, open **Storage**, create a **Neon** Postgres database, and connect it to the project. Choose a region in the eastern United States, because Vercel runs the app there by default. Vercel adds `DATABASE_URL` for you.
5. **Redeploy.** Open **Deployments**, choose the latest one, and select **Redeploy**. Changed settings only apply to new deployments.
6. **Check it.** Open your `vercel.app` address and sign in with your `GATEWAY_ACCESS_TOKEN`. Then run this on your computer:

   ```powershell
   python scripts/check_gateway.py https://your-project.vercel.app
   ```

From now on every push to `main` updates the live site, and every other branch gets its own preview address. For previews to work, tick **Preview** as well as **Production** when you add the settings.

### After deploying

- [ ] `https://your-project.vercel.app/health` shows `"status": "ok"`
- [ ] The site asks for the access token, and a wrong one is refused
- [ ] **Providers** shows **Connected** after **Test connection**
- [ ] A prompt in the **Playground** gets an answer
- [ ] The answer is still there after reloading the page
- [ ] **Dashboard** and **Analytics** count the request
- [ ] A backup model is chosen in **Settings**

### How it fits Vercel

Vercel runs short-lived copies of the app and does not keep files, so a few parts work differently there. Nothing is removed.

| Part | On your computer | On Vercel |
| --- | --- | --- |
| Entry point | `run.py` | `index.py` |
| Database | SQLite file | PostgreSQL |
| Encryption key | Created in `data/secret.key` | `ENCRYPTION_KEY` |
| Rate limits for chat and sign-in | In memory | In the database, shared by all copies |
| Logs | Console and `logs/` | Vercel's log viewer |
| Provider checks at startup | Yes | No, use **Test connection** |
| Ollama | Yes | No, Vercel cannot reach your computer |
| Longest request | No limit | 5 minutes |

The frontend and API share one address, so no CORS setup is needed. To call the API from a different website, list that site in `CORS_ORIGINS`.

To use GitHub and Render instead, see [docs/DEPLOY_RENDER.md](docs/DEPLOY_RENDER.md).

## Architecture

```mermaid
flowchart LR
    UI[Web interface] --> API[API routes]
    Code[Your code or OpenAI SDK] --> API
    API --> GW[Gateway service]
    GW --> REG[Provider registry]
    REG --> A1[OpenAI format:<br>OpenAI, Groq, OpenRouter, custom]
    REG --> A2[Anthropic]
    REG --> A3[Gemini]
    REG --> A4[Ollama]
    GW --> DB[(SQLite or PostgreSQL)]
```

What happens to a chat request:

1. The route validates the body and applies the rate limit.
2. The gateway service picks the provider and model, and adds model defaults and saved history.
3. The provider's adapter translates the request, calls the provider, and translates the answer or error back.
4. The gateway retries short outages, then moves to the backup model if there is one.
5. It records tokens and timing, saves the conversation if asked, and replies.

Every adapter implements the same small interface, `ChatProvider` in `app/providers/base.py`: `auth_headers`, `chat` and `list_models`. The rest of the application never sees provider-specific formats.

### Adding a provider

- **It speaks the OpenAI format:** choose **Add another provider** on the Providers page. To ship it built in, add an entry to `app/providers/catalog.py`.
- **It has its own format:** write an adapter class next to `app/providers/gemini.py`, name it in `app/providers/registry.py`, and add a catalog entry.

### Database

| Table | Holds |
| --- | --- |
| `providers` | Address, encrypted key, on or off, result of the last check |
| `models` | Models of each provider, with their defaults |
| `api_requests` | One row per gateway request: provider, model, status, tokens, time |
| `usage_analytics` | Daily totals per provider and model |
| `chat_sessions` | Saved conversations |
| `chat_messages` | Prompts and answers in each conversation |
| `app_settings` | Chat defaults from the Settings page |
| `rate_limits` | Requests per client in the current minute, used only on Vercel |

Foreign keys, unique constraints and checks are enforced. Deleting a provider removes its models but keeps its usage history.

## Folder structure

```text
multi-provider-llm-gateway/
├── run.py                  Starts the gateway on your computer or on Render
├── index.py                Entry point for Vercel
├── app/
│   ├── main.py             Application factory, middleware, error handling
│   ├── setup_page.py       Page shown on Vercel until the settings are complete
│   ├── api/                Routes and shared dependencies
│   ├── core/               Settings, security, errors, logging, rate limits
│   ├── db/                 Tables, connections, starter data
│   ├── providers/          One adapter per provider format, registry, catalog
│   ├── schemas/            Request and response models
│   └── services/           Gateway, providers, usage, conversations, settings
├── frontend/
│   ├── index.html
│   ├── css/                Styles and themes
│   ├── js/                 One module per page in js/views/
│   └── vendor/             Chart.js, Markdown, icons and font, stored locally
├── tests/                  Automated tests and stand-in providers
├── scripts/                check_gateway.py tests a running gateway
├── docs/                   API reference, Render guide, screenshots
├── .vscode/                Run and test buttons for VS Code
├── .gitlab-ci.yml          GitLab pipeline
├── vercel.json             Vercel settings
├── render.yaml             Render settings
├── requirements.txt        Packages the gateway needs
├── requirements-dev.txt    The same, plus test and lint tools
└── .env.example            Every setting, explained
```

`data/` (database and encryption key) and `logs/` are created on first run and stay out of Git.

Do not add a `pyproject.toml` without listing the packages in it: Vercel would then ignore `requirements.txt`.

## Tests

```powershell
python -m pytest
ruff check .
```

The tests cover endpoints, provider selection and routing, fallback, response normalisation, invalid keys, error handling, security, the database, and starting up as Render and Vercel do. Stand-in providers answer in each provider's real wire format, so no keys, credit or network are needed.

To run them on PostgreSQL, set `TEST_DATABASE_URL` to an **empty** database. Its tables are deleted before each test.

## Security

- API keys saved in the interface are encrypted before they reach the database. The API only ever returns their last four characters.
- Keys never appear in frontend code, URLs or logs. Log lines are redacted, and prompts are never logged.
- Usage records hold no prompt text. Conversations are stored in the database in readable form, so protect the database as you would any private file.
- On your computer, only you can connect by default. Online, the gateway refuses to run without an access token.
- To back up a local installation, stop the gateway and copy the whole `data/` folder. Without `data/secret.key`, saved keys must be entered again.

If a real key ever reaches GitLab, delete that key at the provider and create a new one. Removing the file is not enough, because Git keeps the old version.

## Troubleshooting

| What you see | What to do |
| --- | --- |
| "No matching distribution found for fastapi" | Your Python is older than 3.11. Install a newer one and create `.venv` again. |
| "running scripts is disabled on this system" | Run `Set-ExecutionPolicy -Scope Process RemoteSigned`, then activate again. |
| "No module named uvicorn" | The environment is not active. Run `.\.venv\Scripts\Activate.ps1`. |
| Port 8000 is in use | Set `PORT=8001` in `.env`. |
| "rejected the API key" | Copy the key again, without spaces, and save it on the Providers page. |
| "does not offer this model to your account" | Use **Browse models** and add one your account can use. |
| Ollama shows "Not running" | Start Ollama, then choose **Test connection**. |
| Vercel: "some settings are missing" | Add the settings the page names, then redeploy. |
| Vercel: 404 on every page | In the project settings, set the framework preset to **FastAPI** and redeploy. |
| Vercel: "FUNCTION_INVOCATION_FAILED" | Open the deployment's logs. The usual cause is a wrong `DATABASE_URL`. |
| Vercel: the repository is not listed | You need the Maintainer role in GitLab. On a free account, a private project must be under your own username. |
| Vercel: a push does not deploy | The commit's email must belong to your GitLab account. Check with `git log -1 --format=%ae`. |
| Vercel: saved keys show "Needs an API key" | `ENCRYPTION_KEY` was changed. Restore the old value, or enter the keys again. |
| GitLab: "HTTP Basic: Access denied" | Use an access token with the `write_repository` scope as the password. |

## Screenshots

These use sample data and stand-in providers. The answer text is not from a real model.

| | |
| --- | --- |
| ![Playground](docs/screenshots/playground.png) | ![Providers](docs/screenshots/providers.png) |
| ![Analytics](docs/screenshots/analytics.png) | ![Dark theme](docs/screenshots/dashboard-dark.png) |

## Current limits

- Answers arrive complete, not word by word. `stream: true` is refused with a clear message.
- Text only: no images, files or tool calling.
- One access token for everyone; there are no separate user accounts.
- The built-in model lists are starting points from December 2026. Use **Browse models** to see what your account offers now.
- Tables are created automatically, but later schema changes would need a migration tool.

## Future enhancements

- Streaming answers
- Cost estimates and monthly budgets
- User accounts with their own keys and limits
- Images and tool calling
- Database migrations with Alembic
