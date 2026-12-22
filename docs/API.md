# API reference

Base URL: `http://localhost:8000/api/v1`

Requests and responses are JSON. Times are in UTC. With the server running, <http://localhost:8000/docs> lets you try every endpoint. That page needs an internet connection; the rest of the interface does not.

## Authentication

By default the gateway is open. When `GATEWAY_ACCESS_TOKEN` is set, send it with every request in either form:

```text
Authorization: Bearer <token>
X-API-Key: <token>
```

`/health`, `/auth/status`, `/auth/login` and `/auth/logout` never need it.

## Chat completions

`POST /chat/completions`

Send either `messages`, the whole conversation, or `prompt`, a single message.

| Field | Type | Notes |
| --- | --- | --- |
| `provider` | string | Provider slug such as `groq`. Optional if the model name includes it. |
| `model` | string | Model ID. Leave out to use the provider's default. |
| `messages` | array | `{"role": "system" \| "user" \| "assistant", "content": "..."}`. The last must be from the user. |
| `prompt` | string | One user message, instead of `messages`. |
| `system_prompt` | string | Instructions for the model. Only with `prompt`. |
| `temperature` | number | 0 to 2. |
| `top_p` | number | Above 0, up to 1. |
| `max_tokens` | integer | Longest answer allowed. `max_completion_tokens` also works. |
| `save_session` | boolean | Save this exchange as a new conversation. Only with `prompt`. |
| `session_id` | string | Continue a saved conversation. Only with `prompt`. |
| `fallbacks` | array | Up to three models, as `provider/model`, to try in order if the first provider cannot answer. Leave out to use the backup model from Settings; send `[]` for none. |

### How the provider is chosen

1. `provider`, if you send it.
2. A provider prefix in `model`: `groq/llama-3.3-70b-versatile`.
3. The only connected provider that has a model with that exact name.
4. With no provider or model: the default from Settings, or else the first connected provider.

Some model IDs contain a slash themselves. `openai/gpt-oss-20b` is a Groq model, and the gateway finds it because OpenAI has no model called `gpt-oss-20b`. To be explicit, write `groq/openai/gpt-oss-20b`.

### Response

| Field | Notes |
| --- | --- |
| `id`, `object`, `created`, `model`, `choices`, `usage` | Same as the OpenAI format. |
| `provider` | The provider that answered. |
| `choices[0].finish_reason` | `stop`, `length`, `content_filter` or `tool_calls`. |
| `usage` | Thinking tokens count as completion tokens. |
| `latency_ms` | Time spent waiting for the provider, including retries. |
| `session_id` | The conversation, if one was saved or continued. |
| `fallback_from` | The model that was asked first, if a backup answered. Otherwise `null`. |
| `warnings` | For example, why a backup answered, or that a model did not accept `temperature`. |

Some models reject `temperature` and `top_p`. The gateway leaves them out for models known to do so, and adds a warning. If it meets a new one, it repeats the request without them and remembers.

### Fallback

A backup is tried after these errors: `invalid_api_key`, `access_denied`, `quota_exceeded`, `provider_rate_limited`, `provider_timeout`, `provider_unreachable`, `provider_unavailable`, `invalid_provider_response`, and `unsupported_model` when the provider itself reports it.

It is not used when the request is the problem (`provider_rejected_request`, `content_filtered`) or when the first provider was never called, for example because it has no key. If every model fails, the error of the first one is returned. Each attempt appears in the request log, with the same `request_id`.

### A saved conversation

```bash
curl http://localhost:8000/api/v1/chat/completions -H "Content-Type: application/json" \
  -d '{"provider": "gemini", "prompt": "My name is Asha.", "save_session": true}'

# Use the session_id from the answer. The provider can be a different one.
curl http://localhost:8000/api/v1/chat/completions -H "Content-Type: application/json" \
  -d '{"provider": "groq", "prompt": "What is my name?", "session_id": "SESSION_ID"}'
```

## Errors

Every error has the same shape:

```json
{
  "error": {
    "code": "provider_rate_limited",
    "message": "Groq is rate limiting this account.",
    "provider": "groq",
    "hint": "Try again in 9 seconds.",
    "retry_after": 9,
    "request_id": "24744e3e1d79451590dea73b81412b5e"
  }
}
```

`code` never changes for a given problem, so check that in code and show `message` and `hint` to people. `request_id` matches the entry in the log: `logs/gateway.log`, or your host's log viewer.

| Status | Code | Meaning |
| --- | --- | --- |
| 400 | `unsupported_model` | The model is unknown, turned off, or not offered to your account |
| 400 | `provider_rejected_request` | The provider refused the request, for example because the prompt is too long |
| 401 | `invalid_api_key` | The provider rejected the saved key |
| 401 | `gateway_auth_required` | The gateway's own access token is missing or wrong |
| 402 | `quota_exceeded` | The provider account is out of credit |
| 403 | `access_denied` | The key lacks permission, or the region is blocked |
| 404 | `provider_not_found`, `not_found` | Nothing has that name |
| 409 | `provider_not_configured`, `provider_disabled` | Add a key, or turn the provider on |
| 409 | `conflict` | That provider or model already exists |
| 422 | `invalid_request` | The body is not valid; `details` lists each field |
| 422 | `content_filtered` | The provider declined to answer |
| 429 | `provider_rate_limited` | The provider's limit; see `retry_after` |
| 429 | `gateway_rate_limited` | The gateway's own limit; see `retry_after` |
| 500 | `database_error`, `internal_error` | A problem inside the gateway; see the log |
| 502 | `provider_unreachable` | No connection to the provider |
| 502 | `empty_response`, `invalid_provider_response` | The answer was empty or unreadable |
| 503 | `provider_unavailable` | The provider is down |
| 503 | `setup_required` | On Vercel, required settings are missing; the message names them |
| 504 | `provider_timeout` | No answer in time |

`provider_unreachable` and `provider_unavailable` are retried automatically before they are reported (`PROVIDER_MAX_RETRIES`).

## Providers

| Method and path | Purpose |
| --- | --- |
| `GET /providers` | List providers with status, setup steps and a masked key hint |
| `POST /providers` | Add an OpenAI-compatible provider: `name`, `base_url`, `requires_api_key`, `api_key` |
| `PATCH /providers/{slug}` | Change `is_enabled` or `api_key`; `base_url` for custom providers and Ollama; `name` for custom ones |
| `DELETE /providers/{slug}` | Delete a custom provider. Built-in ones can only be turned off |
| `DELETE /providers/{slug}/api-key` | Forget the saved key |
| `POST /providers/{slug}/test` | Check the connection; the result is in `status` and `status_message` |

`status` is `connected`, `error`, `untested`, `not_configured` or `disabled`. Changing the address of a provider also removes its saved key, so the key is never sent somewhere new.

## Models

| Method and path | Purpose |
| --- | --- |
| `GET /models?provider=&enabled_only=` | List models in the OpenAI list format |
| `GET /providers/{slug}/available-models` | Read the provider's live list |
| `POST /providers/{slug}/models` | Add a model: `model_id`, `display_name`, `context_window` |
| `PATCH /models/{registry_id}` | Change `display_name`, `default_temperature`, `default_max_tokens`, `supports_temperature`, `is_enabled`, `is_default` |
| `DELETE /models/{registry_id}` | Remove a model from the gateway |

## Conversations

| Method and path | Purpose |
| --- | --- |
| `GET /sessions?limit=` | List conversations, most recent first |
| `GET /sessions/{id}` | One conversation with its messages |
| `PATCH /sessions/{id}` | Rename: `title` |
| `DELETE /sessions/{id}/messages` | Clear the messages but keep the conversation |
| `DELETE /sessions/{id}` | Delete one conversation |
| `DELETE /sessions` | Delete all conversations |

## Analytics

| Method and path | Purpose |
| --- | --- |
| `GET /analytics?range=&provider=` | Totals, timeline, and usage by provider and model. `range` is `24h`, `7d`, `30d`, `90d` or `all` |
| `GET /analytics/requests?provider=&status=&page=&page_size=` | Request log, newest first. `status` is `success` or `error` |
| `GET /analytics/requests.csv?provider=&status=` | The same log as a CSV file |
| `DELETE /analytics` | Clear all usage history |

Average response time counts successful requests only. Days follow the `TIMEZONE` setting, or the server's own time zone if it is empty.

## Settings and system

| Method and path | Purpose |
| --- | --- |
| `GET /settings` | Chat defaults, and the gateway's limits |
| `PUT /settings` | Save `default_provider`, `default_model`, `backup_model`, `system_prompt`, `temperature`, `max_tokens` |
| `GET /health` | `{"status": "ok", "version": "1.0.0", "database": "ok"}`, or status 503 if the database fails. Also at the top level: `http://localhost:8000/health` |
| `GET /auth/status` | Whether a token is needed and whether you are signed in |
| `POST /auth/login` | Exchange `access_token` for a browser cookie |
| `POST /auth/logout` | Remove the cookie |

## Rate limits

Limits apply to each client address. Successful chat responses carry `X-RateLimit-Limit` and `X-RateLimit-Remaining`. A refused request gets status 429 with a `Retry-After` header in seconds.
