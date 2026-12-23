export class ApiError extends Error {
  constructor(message, status) {
    super(message);
    this.status = status;
  }
}

/** Anfrage an das Backend. `body` als JSON, `form` als FormData (Datei-Upload). */
export async function api(path, { method, body, form } = {}) {
  const options = { method: method || (body || form ? "POST" : "GET"), headers: { "X-Finanzen": "1" }, credentials: "same-origin" };
  if (form) options.body = form;
  else if (options.method !== "GET") {
    options.headers["Content-Type"] = "application/json";
    options.body = JSON.stringify(body ?? {});
  }
  let response;
  try {
    response = await fetch(`/api${path}`, options);
  } catch {
    throw new ApiError("Die Anwendung ist nicht erreichbar. Läuft „finanzen“ noch?", 0);
  }
  const data = await response.json().catch(() => null);
  if (!response.ok) {
    if (response.status === 401 && !["/login", "/recover"].includes(path)) dispatchEvent(new Event("finanzen:logged-out"));
    throw new ApiError(data?.detail || `Es ist ein Fehler aufgetreten (${response.status}).`, response.status);
  }
  return data;
}
