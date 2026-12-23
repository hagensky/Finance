// Dateien von PayPal und Amazon: Vorschau, unklare Zuordnungen und bisherige Dateien.
import { api } from "../api.js";
import { Field, FormError, Icon, Notice, Spinner, confirmAction, toast, useStore } from "../components.js";
import { count, dateDe, dateTimeDe, eur, html, link, signed, useApi, useEffect, useState } from "../util.js";

const NAMES = { paypal: "PayPal", amazon: "Amazon" };
const COLUMNS = {
  paypal: [["date", "Datum *"], ["name", "Name des Händlers *"], ["amount", "Betrag (Brutto) *"], ["currency", "Währung"], ["kind", "Typ"], ["status", "Status"], ["reference", "Transaktionscode"], ["related", "Zugehöriger Transaktionscode"],
    ["impact", "Auswirkung auf Guthaben"], ["item", "Artikel"], ["time", "Uhrzeit"]],
  amazon: [["date", "Bestelldatum *"], ["name", "Artikel *"], ["amount", "Betrag *"], ["shipped", "Versanddatum"], ["currency", "Währung"], ["status", "Status"], ["reference", "Bestellnummer"], ["parcel", "Sendungsnummer"]],
};

export const OrderHelp = () => html`<details class="card"><summary>Was steckt hinter „PayPal“ und „Amazon“?</summary>
  <p style="margin-top:10px">Auf dem Kontoauszug steht oft nur PayPal oder Amazon. Mit einer Datei von dort zeigt Finanzen, was du bei wem gekauft hast, und kann es besser zuordnen. Es entstehen keine zusätzlichen Umsätze.</p>
  <h3 style="margin-top:12px">PayPal</h3><ol><li>Im Browser bei PayPal anmelden und zu den Berichten oder Kontoauszügen gehen.</li><li>Unter „Aktivitäten herunterladen“ den Zeitraum wählen und als Format CSV.</li><li>Sobald PayPal den Bericht bereitstellt, herunterladen und hier ablegen.</li></ol>
  <h3 style="margin-top:12px">Amazon</h3><ol><li>Bei Amazon unter „Mein Konto“ die eigenen Daten anfordern, dort „Meine Bestellungen“ wählen.</li><li>Amazon schickt nach einiger Zeit eine E-Mail mit dem Link zum Herunterladen.</li><li>Die ZIP-Datei hier ablegen, sie muss nicht entpackt werden.</li></ol>
  <p class="hint">PayPal und Amazon benennen diese Seiten gelegentlich um.</p></details>`;

/** Vorschau einer Datei von PayPal oder Amazon. */
export function OrderPreview({ file, provider, onClose, onDone, onStatement }) {
  const [preview, setPreview] = useState(null);
  const [mapping, setMapping] = useState(null);
  const [error, setError] = useState(null);
  const [busy, setBusy] = useState(false);
  const form = () => {
    const data = new FormData();
    data.append("file", file);
    data.append("provider", provider);
    if (mapping) data.append("mapping", JSON.stringify(mapping));
    return data;
  };
  useEffect(() => {
    let current = true;
    setBusy(true);
    api("/orders/preview", { form: form() }).then((r) => { if (current) { setPreview(r); setError(null); } }, (e) => current && setError(e.message)).finally(() => current && setBusy(false));
    return () => { current = false; };
  }, [mapping]);
  const commit = async () => {
    setBusy(true);
    try { onDone(await api("/orders/commit", { form: form() })); } catch (e) { setError(e.message); setBusy(false); }
  };
  if (!preview) return html`<section class="card stack">${error ? html`<${FormError} error=${error} /><div><button onClick=${onClose}>Andere Datei</button></div>` : html`<${Spinner} text="Datei wird gelesen …" />`}</section>`;
  const { orders, complete, table } = preview;
  const fresh = orders.filter((o) => !o.known).length;
  const chosen = preview.mapping;
  const setColumn = (name, value) => setMapping({ ...chosen, columns: { ...chosen.columns, [name]: value === "" ? null : Number(value) } });
  return html`<section class="card stack" aria-busy=${busy}>
      <header class="card-head" style="margin:0"><div><h2>${file.name}</h2><p>Von ${NAMES[provider]}${complete ? `: ${count(orders.length, "Zahlung", "Zahlungen")}${orders.length > fresh ? `, ${orders.length - fresh} schon bekannt` : ""}` : ""}</p></div><button class="quiet small" onClick=${onClose}>Andere Datei</button></header>
      <p class="muted">Finanzen sucht zu jeder Zahlung den passenden Umsatz auf deinen Konten und zeigt dort ${provider === "paypal" ? "den eigentlichen Händler" : "die gekauften Artikel"}. Kontostände und Summen ändern sich dadurch nicht.</p>
      ${preview.unreadable > 0 && html`<${Notice} kind="warning">${count(preview.unreadable, "Zeile ließ sich nicht lesen und bleibt", "Zeilen ließen sich nicht lesen und bleiben")} außen vor.<//>`}
      ${preview.foreign > 0 && html`<${Notice}>${count(preview.foreign, "Zahlung in fremder Währung hat", "Zahlungen in fremder Währung haben")} keinen Betrag in Euro und ${preview.foreign === 1 ? "bleibt" : "bleiben"} außen vor.<//>`}
      ${!complete && html`<${Notice}>Bitte ordne unten mindestens Datum, ${provider === "paypal" ? "Name" : "Artikel"} und Betrag zu.<//>`}
      <details open=${!complete}><summary>Spalten der Datei</summary><div class="stack" style="gap:10px;margin-top:10px">
        <div class="form-grid" style="grid-template-columns:repeat(3,minmax(0,1fr))">${COLUMNS[provider].map(([name, label]) => html`<${Field} label=${label} key=${name}><select value=${chosen.columns[name] ?? ""} onChange=${(e) => setColumn(name, e.target.value)}>
          <option value="">Nicht vorhanden</option>${table.header.map((h, i) => html`<option value=${i} key=${i}>${h || `Spalte ${i + 1}`}</option>`)}</select><//>`)}</div>
        <div class="table-scroll" style="margin:0;padding:0"><table><thead><tr>${table.header.map((h, i) => html`<th key=${i}>${h || `Spalte ${i + 1}`}</th>`)}</tr></thead><tbody>${table.rows.map((r, i) => html`<tr key=${i}>${r.map((c, j) => html`<td key=${j}>${c}</td>`)}</tr>`)}</tbody></table></div></div></details>
      <${FormError} error=${error} />
      <div class="row"><button class="primary" disabled=${busy || !complete || !orders.length} onClick=${commit}>${fresh ? `${count(fresh, "Zahlung", "Zahlungen")} übernehmen` : "Erneut abgleichen"}</button><button onClick=${onClose}>Abbrechen</button></div>
      ${!file.name.toLowerCase().endsWith(".zip") && html`<p class="hint">${provider === "paypal" ? "Liegt Guthaben bei PayPal und du willst es wie ein Konto führen?" : "Ist das keine Bestellliste von Amazon, sondern die Umsatzliste eines Kontos?"} <button class="link" onClick=${onStatement}>${provider === "paypal" ? "Stattdessen als eigenes Konto einlesen" : "Stattdessen als Kontoauszug einlesen"}</button></p>`}
    </section>
    ${orders.length > 0 && html`<section class="card" aria-busy=${busy}><header class="card-head"><h2>Vorschau</h2></header><div class="table-scroll"><table class="tx-table"><thead><tr><th>Datum</th><th>${provider === "paypal" ? "Händler" : "Artikel"}</th><th></th><th class="num">Betrag</th></tr></thead>
      <tbody>${orders.slice(0, 500).map((o, i) => html`<tr key=${i} class=${o.known ? "faded" : ""}><td class="col-date">${dateDe(o.date)}</td><td class="col-main"><div class="tx-name">${provider === "paypal" ? o.merchant : o.items.join(" · ") || o.merchant}</div>${provider === "paypal" && o.items.length > 0 && html`<div class="tx-purpose">${o.items.join(" · ")}</div>`}</td>
        <td>${o.known && html`<span class="tag">Schon bekannt</span>`}</td><td class=${`num ${o.amount_cents > 0 ? "positive" : ""}`}>${signed(o.amount_cents)}</td></tr>`)}</tbody></table></div>
      ${orders.length > 500 && html`<p class="hint">Weitere ${orders.length - 500} Zahlungen werden ebenfalls übernommen.</p>`}</section>`}`;
}

const SHOWN = 20;

/** Unklare Zuordnungen und bisherige Dateien. `version` ändert sich nach jedem Einlesen. */
export function OrderOverview({ version }) {
  const imports = useApi("/orders/imports");
  const unclear = useApi("/orders/unclear");
  const { reload: reloadStore } = useStore();
  const refresh = () => Promise.all([imports.reload(), unclear.reload(), reloadStore()]);
  useEffect(() => { if (version) { imports.reload(); unclear.reload(); } }, [version]);
  if (!imports.data?.length) return null;
  const act = (promise, text) => promise.then(() => { toast(text); return refresh(); }, (e) => toast(e.message, { kind: "error" }));
  const undo = async (item) => {
    if (await confirmAction({ title: "Datei zurücknehmen?", text: `Alle Angaben aus „${item.label}“ verschwinden wieder von deinen Umsätzen, auch daraus entstandene Aufteilungen. Die Umsätze selbst bleiben. Vorher wird eine Sicherung angelegt.`, confirm: "Zurücknehmen" })) act(api(`/orders/imports/${item.id}`, { method: "DELETE" }), "Datei zurückgenommen.");
  };
  const open = unclear.data || [];
  return html`${open.length > 0 && html`<section class="card" aria-busy=${unclear.loading}><header class="card-head"><div><h2>Welcher Umsatz gehört dazu?</h2><p>Bei ${count(open.length, "Zahlung kommen", "Zahlungen kommen")} mehrere Umsätze in Frage.</p></div></header>
      <ul class="simple-list unclear">${open.slice(0, SHOWN).map((o) => html`<li key=${o.order_ids.join("-")}><div class="stack" style="gap:6px;width:100%">
        <div class="row spread"><span><strong>${o.merchant || NAMES[o.provider]}</strong> <span class="muted">${NAMES[o.provider]}, ${dateDe(o.date)}</span></span><span class="num">${signed(o.amount_cents)}</span></div>
        ${o.items.length > 0 && html`<p class="hint">${o.items.join(" · ")}</p>`}
        ${o.candidates.map((t) => html`<div class="row spread candidate" key=${t.id}><span class="grow">${dateDe(t.booking_date)} · ${t.account_name} · ${[t.counterparty, t.purpose].filter(Boolean).join(", ")}</span>
          <button class="small" onClick=${() => act(api("/orders/link", { body: { transaction_id: t.id, order_ids: o.order_ids } }), "Zugeordnet.")}>Dieser</button></div>`)}
        <div><button class="quiet small" onClick=${() => act(api("/orders/ignore", { body: { order_ids: o.order_ids } }), "Diese Zahlung bleibt ohne Umsatz.")}>Keiner davon</button></div></div></li>`)}</ul>
      ${open.length > SHOWN && html`<p class="hint">Danach folgen noch ${open.length - SHOWN} weitere.</p>`}</section>`}
    <section class="card"><header class="card-head"><h2>Dateien von PayPal und Amazon</h2></header><div class="table-scroll"><table>
      <thead><tr><th>Zeitpunkt</th><th>Quelle</th><th>Zeitraum</th><th class="num">Zahlungen</th><th class="num">Zugeordnet</th><th></th></tr></thead>
      <tbody>${imports.data.map((i) => html`<tr key=${i.id}><td>${dateTimeDe(i.created_at)}</td><td>${NAMES[i.provider]}<div class="tx-purpose">${i.label}</div></td><td>${i.first_date ? `${dateDe(i.first_date)} bis ${dateDe(i.last_date)}` : "–"}</td><td class="num">${i.order_count}</td><td class="num">${i.linked_count}</td>
        <td class="actions-cell"><button class="quiet small" onClick=${() => undo(i)}>Zurücknehmen</button></td></tr>`)}</tbody></table></div>
      ${imports.data.some((i) => i.linked_count < i.order_count) && html`<p class="hint">Nicht zugeordnet ist, was von einem anderen Konto, aus Guthaben oder vor deinen ersten Umsätzen bezahlt wurde. Neue Umsätze werden später von selbst abgeglichen. Von Hand geht es im jeweiligen <a href=${link("umsaetze", { q: "paypal", period: "all" })}>Umsatz</a>.</p>`}</section>`;
}
