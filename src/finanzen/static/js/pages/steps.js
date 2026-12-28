import { api } from "../api.js";
import { toast, useStore } from "../components.js";
import { FIRST_STEPS } from "../help-texts.js";
import { html, link, useState } from "../util.js";

/** Checkliste für den Anfang. Was die Anwendung selbst erkennt, ist fest abgehakt. */
export function FirstSteps({ steps, reload }) {
  const { showHelp } = useStore();
  const [busy, setBusy] = useState(false);
  const run = async (path, body) => {
    setBusy(true);
    try { await api(path, { method: "PUT", body }); await reload(); } catch (e) { toast(e.message, { kind: "error" }); } finally { setBusy(false); }
  };
  const [marked, setMarked] = useState({}); // schon zeigen, während noch gespeichert wird
  const mark = async (id, done) => {
    setMarked((m) => ({ ...m, [id]: done }));
    await run(`/first-steps/${id}`, { done });
    setMarked(({ [id]: _, ...others }) => others);
  };
  const show = (visible) => run("/settings", { first_steps_visible: visible });
  const hide = async () => {
    await show(false);
    toast("Ausgeblendet. Unter „Einstellungen“ holst du die Liste zurück.", { action: { label: "Rückgängig", run: () => show(true) } });
  };
  const required = steps.filter((s) => !s.optional);
  const done = required.filter((s) => s.done).length;
  const complete = done === required.length;
  return html`<section class="card first-steps" aria-busy=${busy}><header class="card-head"><div><h2>Erste Schritte</h2>
      <p>${complete ? "Alles Wichtige ist eingerichtet." : `${done} von ${required.length} erledigt. Die Reihenfolge ist ein Vorschlag.`}</p></div>
      <button class=${`small ${complete ? "primary" : "quiet"}`} disabled=${busy} onClick=${hide}>${complete ? "Fertig, ausblenden" : "Ausblenden"}</button></header>
    <ul>${steps.map((s) => {
      const [title, text, page, topic] = FIRST_STEPS[s.id];
      return html`<li key=${s.id} class=${s.done ? "done" : ""}><label class="check"><input type="checkbox" checked=${marked[s.id] ?? s.done} disabled=${s.detected} onChange=${(e) => mark(s.id, e.target.checked)} />
          <span><strong>${title}</strong>${s.optional && html` <span class="tag">freiwillig</span>`}<span class="hint">${s.detected ? "Erledigt, von Finanzen erkannt." : text}</span></span></label>
        ${!s.done && html`<span class="row"><a href=${link(page)}>Dorthin</a><button class="help-button" aria-label=${`Hilfe zu: ${title}`} title="Anleitung" onClick=${() => showHelp(topic)}>?</button></span>`}</li>`;
    })}</ul></section>`;
}
