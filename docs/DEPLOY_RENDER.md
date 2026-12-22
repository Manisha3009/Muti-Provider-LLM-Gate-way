# GitHub and Render

An alternative to GitLab and Vercel. The [README](../README.md) covers those.

## Put it on GitHub

1. On GitHub, create an **empty** repository named `multi-provider-llm-gateway`. Do not add a README, `.gitignore` or licence there.
2. In the project folder, run:

   ```bash
   git init -b main
   git add .
   git status --short
   ```

3. Read the list. `.env`, `data/`, `logs/` and `.venv/` must **not** be in it. Then:

   ```bash
   git commit -m "Add Multi-Provider LLM Gateway"
   git remote add origin https://github.com/Manisha3009/multi-provider-llm-gateway.git
   git push -u origin main
   ```

For later changes: `git add .`, `git commit -m "What changed"`, `git push`.

If a real key ever reaches GitHub, delete that key at the provider and create a new one. Removing the file is not enough, because Git keeps the old version.

## Deploy to Render

[`render.yaml`](../render.yaml) describes the whole service, so there is almost nothing to type.

1. Push the project to GitHub (above).
2. In the [Render Dashboard](https://dashboard.render.com), choose **New > Blueprint** and connect the repository.
3. Give the Blueprint a name, check the summary, and choose **Deploy Blueprint**.
4. Open the new service, then its **Environment** tab. Copy the value of `GATEWAY_ACCESS_TOKEN`. This is your sign-in password.
5. In the same tab, add at least one provider key, for example `GROQ_API_KEY`, and choose **Save and deploy**.
6. Open the `onrender.com` address and sign in with the token.

### Settings, if you create the web service by hand

Choose **New > Web Service** and enter:

| Setting | Value |
| --- | --- |
| Language | Python 3 |
| Branch | `main` |
| Root Directory | leave empty |
| Build Command | `pip install -r requirements.txt` |
| Start Command | `python run.py` |
| Health Check Path | `/health` |

| Environment variable | Value |
| --- | --- |
| `PYTHON_VERSION` | `3.13.18` |
| `GATEWAY_ACCESS_TOKEN` | A long random password. Required: the gateway refuses to start without it |
| `GROQ_API_KEY`, or another provider's key | Your key. At least one |
| `ENCRYPTION_KEY` | Only needed with a disk. `.env.example` shows how to make one |

Do not set `PORT` or `HOST`. Render provides the port, and the gateway listens on `0.0.0.0` when it runs there. It also accepts its own `onrender.com` address automatically. For a custom domain, set `ALLOWED_HOSTS` to that domain.

### What to expect on the free plan

- **It sleeps.** After 15 minutes without visitors the service stops, and the next visit takes about a minute to load.
- **It forgets.** Every restart clears the database: conversations, usage history, and keys saved on the Providers page. Keys in the **Environment** tab stay.
- **No Ollama.** Ollama runs on your own computer, which Render cannot reach.

To keep data, either attach a disk on a paid plan (`render.yaml` has the lines ready to uncomment), or set `DATABASE_URL` to a PostgreSQL database such as a free one from Neon.
