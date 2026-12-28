import { api } from "../api.js";
import { AccountSelect, Check, Field, FormError, Icon, Notice, PageHead, Spinner, confirmAction, toast, useStore } from "../components.js";
import { count, dateDe, dateTimeDe, eur, html, link, signed, useApi, useRef, useState } from "../util.js";
import { receiptWarning } from "../receipts.js";
import { OrderOverview, OrderPreview } from "./orders.js";

const COLUMNS = [
  ["booking_date", "Buchungsdatum *"], ["amount", "Betrag *"], ["debit", "Soll (falls getrennt)"], ["credit", "Haben (falls getrennt)"], ["counterparty", "Empfänger oder Auftraggeber"],
  ["purpose", "Verwendungszweck"], ["counterparty_iban", "IBAN der Gegenseite"], ["value_date", "Wertstellung"], ["booking_type", "Umsatzart"],
];
const STATES = {
  new: "Neu", duplicate: "Schon vorhanden", merge: "Ergänzt eigenen Eintrag", similar: "Wohl schon vorhanden",
};

const GUIDES = [
  ["import", "So kommst du an die Datei deiner Bank", "Am Beispiel der DKB, bei anderen Banken geht es ähnlich."],
  ["paypal-amazon", "Was steckt hinter „PayPal“ und „Amazon“?", "Mit einer Datei von dort siehst du, was du bei wem gekauft hast."],
];

export function Imports() {
  const { data: history, reload } = useApi("/imports");
  const { session, showHelp, reload: reloadStore } = useStore();
  const [file, setFile] = useState(null);
  const [preview, setPreview] = useState(null);
  const [error, setError] = useState(null);
  const [busy, setBusy] = useState(false);
  const [orders, setOrders] = useState(null); // Datei von PayPal oder Amazon: {file, provider}
  const [ordersVersion, setOrdersVersion] = useState(0);

  const send = async (nextFile, changes = {}) => {
    setBusy(true);
    setError(null);
    const same = nextFile === file;
    const accountId = "account_id" in changes ? changes.account_id : same ? preview?.account_id : null;
    // „Neues Konto“ bleibt gewählt, auch wenn die Datei zu einem bekannten Konto passt.
    const newAccount = "account_id" in changes ? !changes.account_id : same && Boolean(preview?.new_account);
    const mapping = changes.mapping || (same ? preview?.mapping : null);
    const form = new FormData();
    form.append("file", nextFile);
    if (newAccount) form.append("new_account", "true");
    else if (accountId) form.append("account_id", accountId);
    if (mapping) form.append("mapping", JSON.stringify(mapping));
    if (changes.as_statement) form.append("as_statement", "true");
    try {
      const result = await api("/imports/preview", { form });
      if (result.provider) { close(); setOrders({ file: nextFile, provider: result.provider }); } else {
        setOrders(null);
        setPreview({ ...result, new_account: newAccount });
        setFile(nextFile);
      }
    } catch (e) { setError(e.message); }
    setBusy(false);
  };
  const close = () => { setFile(null); setPreview(null); setError(null); setOrders(null); };
  const undo = async (item) => {
    if (!(await confirmAction({ title: "Import zurücknehmen?", text: `Alles aus „${item.label}“ wird entfernt${item.current_count ? ` (${count(item.current_count, "Umsatz", "Umsätze")})` : ""}, auch der gemeldete Kontostand.${receiptWarning(item.receipt_count)} Von Hand erfasste Umsätze, die der Import ergänzt hat, bekommen ihre alten Angaben zurück. Vorher wird eine Sicherung angelegt.`, confirm: "Zurücknehmen" }))) return;
    try {
      const { deleted, restored } = await api(`/imports/${item.id}`, { method: "DELETE" });
      toast(`${count(deleted, "Umsatz", "Umsätze")} entfernt${restored ? `, ${count(restored, "eigener Eintrag", "eigene Einträge")} wiederhergestellt` : ""}.`);
      await Promise.all([reload(), reloadStore()]);
    } catch (e) { toast(e.message, { kind: "error" }); }
  };
  const done = async (result) => {
    close();
    await Promise.all([reload(), reloadStore()]);
    toast(`${count(result.new + result.merged, "Umsatz", "Umsätze")} übernommen${result.duplicates ? `, ${result.duplicates} schon vorhanden` : ""}.`, { action: { label: "Ansehen", run: () => { location.hash = link("umsaetze", { import_id: result.import_id, period: "all" }); } } });
  };

  const ordersDone = async (result) => {
    close();
    setOrdersVersion((v) => v + 1);
    await reloadStore();
    toast(`${result.new ? `${count(result.new, "Zahlung", "Zahlungen")} übernommen` : "Keine neuen Zahlungen"}, ${count(result.linked, "Umsatz", "Umsätze")} zugeordnet${result.unclear ? `, ${result.unclear} noch unklar` : ""}.`);
  };

  return html`<${PageHead} title="Datei-Import" text="Umsatzlisten der DKB (Girokonto und Visa, CSV), Dateien anderer Banken als CSV, CAMT.053 oder MT940, dazu Berichte von PayPal und Amazon. Nichts verlässt deinen Rechner." />
    <${FormError} error=${error} />
    ${orders ? html`<${OrderPreview} key=${`${orders.file.name}${orders.provider}`} ...${orders} onClose=${close} onDone=${ordersDone} onStatement=${() => send(orders.file, { as_statement: true })} />`
    : preview ? html`<${Preview} key=${file.name} file=${file} preview=${preview} busy=${busy} update=${(changes) => send(file, changes)} onClose=${close} onDone=${done} onOrders=${(provider) => { const from = file; close(); setOrders({ file: from, provider }); }} />` : html`<${Dropzone} busy=${busy} onFile=${send} />
      ${session.demo && html`<${SampleFiles} busy=${busy} onFile=${send} onError=${setError} />`}
      <section class="card"><ul class="simple-list">${GUIDES.map(([topic, title, text]) => html`<li key=${topic}><div class="grow">${title}<span class="hint">${text}</span></div><button class="small" onClick=${() => showHelp(topic)}>Anleitung</button></li>`)}</ul></section>`}
    <${OrderOverview} version=${ordersVersion} />
    <section class="card"><header class="card-head"><h2>Bisherige Importe und Abrufe</h2></header>
      ${!history ? html`<${Spinner} />` : !history.length ? html`<p class="empty">Noch nichts importiert.</p>` : html`<div class="table-scroll"><table>
        <thead><tr><th>Zeitpunkt</th><th>Quelle</th><th>Konto</th><th class="num">Neu</th><th class="num">Schon vorhanden</th><th></th></tr></thead>
        <tbody>${history.map((i) => html`<tr key=${i.id}><td>${dateTimeDe(i.created_at)}</td><td>${i.label}</td><td>${i.account_name || "–"}</td><td class="num">${i.new_count}</td><td class="num">${i.duplicate_count}</td>
          <td class="actions-cell">${i.current_count > 0 && html`<a class="button quiet small" style="border-color:transparent" href=${link("umsaetze", { import_id: i.id, period: "all" })}>Ansehen</a>`}${(i.current_count > 0 || i.has_balance > 0) && html`<button class="quiet small" onClick=${() => undo(i)}>Zurücknehmen</button>`}</td></tr>`)}</tbody></table></div>`}</section>`;
}

/** Nur in der Demo: erfundene Dateien, die zu ihren Konten passen. */
function SampleFiles({ busy, onFile, onError }) {
  const { data } = useApi("/demo/files");
  const read = async (name) => {
    try { onFile(new File([await (await fetch(`api/demo/files/${name}`)).blob()], name)); } catch { onError("Die Beispieldatei ließ sich nicht laden."); }
  };
  return html`<section class="card" data-tour="beispieldateien"><header class="card-head"><div><h2>Beispieldateien</h2><p>Erfunden und passend zu den Konten der Demo. Heruntergeladen kannst du sie auch selbst oben ablegen.</p></div></header>
    <ul class="simple-list">${(data || []).map((f) => html`<li key=${f.name}><div class="grow">${f.title}<span class="hint">${f.text}</span></div>
      <a href=${`api/demo/files/${f.name}`} download>Herunterladen</a><button class="small" disabled=${busy} onClick=${() => read(f.name)}>Einlesen</button></li>`)}</ul></section>`;
}

function Dropzone({ onFile, busy }) {
  const input = useRef(null);
  const [over, setOver] = useState(false);
  const drop = (e) => { e.preventDefault(); setOver(false); if (e.dataTransfer.files[0]) onFile(e.dataTransfer.files[0]); };
  return html`<div class=${`dropzone ${over ? "over" : ""}`} onDragOver=${(e) => { e.preventDefault(); setOver(true); }} onDragLeave=${() => setOver(false)} onDrop=${drop}>
    <${Icon} name="upload" /><strong>Datei hierher ziehen</strong><span class="muted">oder</span>
    <button class="primary" disabled=${busy} onClick=${() => input.current.click()}>${busy ? "Wird gelesen …" : "Datei auswählen"}</button>
    <input ref=${input} type="file" hidden accept=".csv,.txt,.xml,.sta,.mt940,.940,.zip" onChange=${(e) => { if (e.target.files[0]) onFile(e.target.files[0]); e.target.value = ""; }} />
  </div>`;
}

function Preview({ file, preview, busy, update, onClose, onDone, onOrders }) {
  const { mapping, table, items = [], suggested_account: suggested } = preview;
  const [name, setName] = useState(suggested?.name || file.name.replace(/\.[^.]+$/, ""));
  // Abweichungen vom Vorschlag: true = übernehmen, false = weglassen
  const [choices, setChoices] = useState({});
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState(null);
  const proposed = (item) => item.state === "new" || item.state === "merge";
  const chosen = (item) => choices[item.index] ?? proposed(item);
  const total = items.filter(chosen).length;
  const isNew = !preview.account_id;
  const commit = async () => {
    setSaving(true);
    setError(null);
    const form = new FormData();
    form.append("file", file);
    if (isNew) form.append("account_name", name);
    else form.append("account_id", preview.account_id);
    if (mapping) form.append("mapping", JSON.stringify(mapping));
    form.append("skip", JSON.stringify(items.filter((i) => !chosen(i)).map((i) => i.index)));
    form.append("force_new", JSON.stringify(items.filter((i) => !proposed(i) && chosen(i)).map((i) => i.index)));
    try { onDone(await api("/imports/commit", { form })); } catch (e) { setError(e.message); setSaving(false); }
  };
  const setMapping = (changes) => { setChoices({}); update({ mapping: { ...mapping, ...changes } }); };
  const summary = Object.keys(STATES).map((s) => [s, items.filter((i) => i.state === s).length]).filter(([, n]) => n);
  return html`<section class="card stack" aria-busy=${busy}>
      <header class="card-head" style="margin:0"><div><h2>${file.name}</h2><p>Erkannt als ${preview.format}${items.length ? `: ${summary.map(([s, n]) => `${n} ${STATES[s].toLowerCase()}`).join(", ")}` : ""}</p></div><button class="quiet small" onClick=${onClose}>Andere Datei</button></header>
      <div class="form-grid">
        <${Field} label="In welches Konto?"><${AccountSelect} value=${preview.account_id || ""} empty="Neues Konto anlegen" onChange=${(v) => { setChoices({}); update({ account_id: v ? Number(v) : "" }); }} /><//>
        ${isNew && html`<${Field} label="Name des neuen Kontos"><input required maxlength="100" value=${name} onInput=${(e) => setName(e.target.value)} /><//>`}
      </div>
      ${preview.balance_cents != null && html`<p class="muted">Kontostand laut Datei: ${eur(preview.balance_cents)}${preview.balance_date ? ` am ${dateDe(preview.balance_date)}` : ""}</p>`}
      ${preview.pending_skipped > 0 && html`<${Notice}>${count(preview.pending_skipped, "vorgemerkter Umsatz wurde", "vorgemerkte Umsätze wurden")} ausgelassen. Sobald sie gebucht sind, kommen sie beim nächsten Import mit.<//>`}
      ${(preview.warnings || []).map((w) => html`<${Notice} kind="warning" key=${w}>${w}<//>`)}
      ${mapping && html`<${Mapping} mapping=${mapping} table=${table} onChange=${setMapping} />`}
      <${FormError} error=${error} />
      <div class="row"><button class="primary" disabled=${saving || busy || (!total && preview.balance_cents == null)} onClick=${commit}>${saving ? "Wird übernommen …" : total ? `${count(total, "Umsatz", "Umsätze")} übernehmen` : "Nur Kontostand übernehmen"}</button><button onClick=${onClose}>Abbrechen</button></div>
      ${mapping && html`<p class="hint">Ist die Datei kein Kontoauszug, sondern eine Liste von Zahlungen oder Bestellungen? <button class="link" onClick=${() => onOrders("paypal")}>Als PayPal-Datei lesen</button> · <button class="link" onClick=${() => onOrders("amazon")}>Als Amazon-Datei lesen</button></p>`}
    </section>
    ${items.length > 0 && html`<section class="card" aria-busy=${busy}><header class="card-head"><h2>Vorschau</h2></header>
      <div class="table-scroll"><table class="tx-table"><thead><tr><th class="col-check"></th><th>Datum</th><th>Empfänger oder Auftraggeber</th><th>Einordnung</th><th class="num">Betrag</th></tr></thead>
        <tbody>${items.slice(0, 1000).map((i) => html`<tr key=${i.index} class=${chosen(i) ? "" : "faded"}><td class="col-check"><input type="checkbox" aria-label="Übernehmen" checked=${chosen(i)} onChange=${(e) => setChoices({ ...choices, [i.index]: e.target.checked })} /></td>
          <td class="col-date">${dateDe(i.booking_date)}</td><td class="col-main"><div class="tx-name">${i.counterparty || "Ohne Namen"}</div><div class="tx-purpose">${i.purpose}</div></td>
          <td><span class=${`tag ${proposed(i) ? "strong" : ""}`}>${STATES[i.state]}</span></td><td class=${`num ${i.amount_cents > 0 ? "positive" : ""}`}>${signed(i.amount_cents)}</td></tr>`)}</tbody></table></div>
      ${items.length > 1000 && html`<p class="hint">Weitere ${items.length - 1000} Umsätze werden ebenfalls übernommen.</p>`}</section>`}`;
}

function Mapping({ mapping, table, onChange }) {
  const names = new Map(COLUMNS.filter(([key]) => mapping[key] != null).map(([key, label]) => [mapping[key], label.replace(" *", "")]));
  return html`<div class="stack" style="gap:10px"><div><h3>Spalten zuordnen</h3><p class="hint">Die Zuordnung wird für Dateien mit denselben Spalten gemerkt.</p></div>
    <div class="form-grid" style="grid-template-columns:repeat(3,minmax(0,1fr))">${COLUMNS.map(([key, label]) => html`<${Field} label=${label} key=${key}>
      <select value=${mapping[key] ?? ""} onChange=${(e) => onChange({ [key]: e.target.value === "" ? null : Number(e.target.value) })}><option value="">Nicht vorhanden</option>
        ${table.header.map((h, i) => html`<option value=${i} key=${i}>${h || `Spalte ${i + 1}`}</option>`)}</select><//>`)}</div>
    <${Check} label="Vorzeichen umkehren" hint="Wenn Ausgaben in der Datei positiv sind." checked=${mapping.invert_sign} onChange=${(e) => onChange({ invert_sign: e.target.checked })} />
    <div class="table-scroll" style="margin:0;padding:0"><table><thead><tr>${table.header.map((h, i) => html`<th key=${i}>${h || `Spalte ${i + 1}`}${names.has(i) && html`<br /><span class="tag strong">${names.get(i)}</span>`}</th>`)}</tr></thead>
      <tbody>${table.rows.map((r, i) => html`<tr key=${i}>${r.map((c, j) => html`<td key=${j}>${c}</td>`)}</tr>`)}</tbody></table></div></div>`;
}
