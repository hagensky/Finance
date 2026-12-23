export class ApiError extends Error {
  constructor(message, status) {
    super(message);
    this.status = status;
  }
}

/** Anfrage an das Backend. `body` als JSON, `form` als FormData, `file` als Datei ohne Formular. Die Adresse ist relativ, weil die Demo unter /demo/ läuft. */
export async function api(path, { method, body, form, file, base = "api" } = {}) {
  const options = { method: method || (body || form || file ? "POST" : "GET"), headers: { "X-Finanzen": "1" }, credentials: "same-origin" };
  if (form) options.body = form;
  else if (file) options.body = file;
  else if (options.method !== "GET") {
    options.headers["Content-Type"] = "application/json";
    options.body = JSON.stringify(body ?? {});
  }
  let response;
  try {
    response = await fetch(`${base}${path}`, options);
  } catch {
    throw new ApiError("Finanzen läuft nicht mehr. Bitte neu starten.", 0);
  }
  const data = await response.json().catch(() => null);
  if (!response.ok) {
    if (response.status === 410) location.replace("../"); // Das Programm wurde neu gestartet, die Demo gibt es nicht mehr.
    if (response.status === 401 && !["/login", "/recover"].includes(path)) dispatchEvent(new Event("finanzen:logged-out"));
    throw new ApiError(data?.detail || `Es ist ein Fehler aufgetreten (${response.status}).`, response.status);
  }
  return data;
}
