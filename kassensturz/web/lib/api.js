// Thin fetch wrapper. Mutating requests carry the X-Kassensturz header (CSRF guard on the server).

export class ApiError extends Error {
  constructor(message, status, data) {
    super(message);
    this.status = status;
    this.data = data || {};
  }
}

const listeners = { unauthorized: [], locked: [] };

/** Subscribe to "unauthorized" (session gone) or "locked" (vault needs the password). */
export function onApi(event, fn) {
  listeners[event].push(fn);
}

async function request(method, path, body, { raw = false } = {}) {
  const options = { method, credentials: "same-origin", headers: {} };
  if (method !== "GET") options.headers["X-Kassensturz"] = "1";
  if (body instanceof FormData) {
    options.body = body;
  } else if (body !== undefined) {
    options.headers["Content-Type"] = "application/json";
    options.body = JSON.stringify(body);
  }
  let response;
  try {
    response = await fetch(path, options);
  } catch (error) {
    throw new ApiError("Keine Verbindung zum Kassensturz-Server.", 0);
  }
  if (raw && response.ok) return response;
  let data = null;
  const text = await response.text();
  try {
    data = text ? JSON.parse(text) : null;
  } catch {
    data = { detail: text };
  }
  if (!response.ok) {
    const message = (data && data.detail) || `Fehler ${response.status}`;
    if (response.status === 401 && data && data.login) listeners.unauthorized.forEach((fn) => fn());
    if (response.status === 423) listeners.locked.forEach((fn) => fn(message));
    throw new ApiError(typeof message === "string" ? message : JSON.stringify(message), response.status, data);
  }
  return data;
}

export const api = {
  get: (path) => request("GET", path),
  post: (path, body = {}) => request("POST", path, body),
  patch: (path, body = {}) => request("PATCH", path, body),
  put: (path, body = {}) => request("PUT", path, body),
  del: (path) => request("DELETE", path),
  upload: (path, formData) => request("POST", path, formData),
};

/** Build a query string, skipping empty values. */
export function qs(params) {
  const search = new URLSearchParams();
  for (const [key, value] of Object.entries(params)) {
    if (value !== undefined && value !== null && value !== "") search.set(key, value);
  }
  const text = search.toString();
  return text ? `?${text}` : "";
}
