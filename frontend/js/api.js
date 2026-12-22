// Talks to the gateway's own API. Provider keys never reach the browser: the API
// only ever returns a masked hint of them.

export class ApiError extends Error {
  constructor({ message, code, hint, provider }, status) {
    super(message);
    Object.assign(this, { code, hint, provider, status });
  }
}

async function request(method, path, body) {
  let response;
  try {
    response = await fetch(`/api/v1${path}`, {
      method,
      headers: body === undefined ? {} : { "Content-Type": "application/json" },
      body: body === undefined ? undefined : JSON.stringify(body),
    });
  } catch {
    throw new ApiError({
      code: "gateway_offline",
      message: "The gateway is not responding.",
      hint: "Check that it is still running, then try again.",
    });
  }
  if (response.status === 204) return null;
  const data = await response.json().catch(() => null);
  if (response.ok && data !== null) return data;

  const error = data?.error ?? {
    code: "http_error",
    message: `The gateway answered with an unexpected error (HTTP ${response.status}).`,
  };
  if (error.code === "gateway_auth_required" && path !== "/auth/login") {
    window.dispatchEvent(new Event("signed-out"));
  }
  throw new ApiError(error, response.status);
}

export const api = {
  get: (path, query) => request("GET", withQuery(path, query)),
  post: (path, body = {}) => request("POST", path, body),
  put: (path, body) => request("PUT", path, body),
  patch: (path, body) => request("PATCH", path, body),
  delete: (path) => request("DELETE", path),
};

export function withQuery(path, query = {}) {
  const entries = Object.entries(query).filter(([, value]) => value !== "" && value != null);
  return entries.length ? `${path}?${new URLSearchParams(entries)}` : path;
}
