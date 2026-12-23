import { api } from "../api.js";
import { Check, DemoButton, Field, FormError, Icon, Modal, Notice, PageHead, Spinner, confirmAction, toast, useStore } from "../components.js";
import { addDays, dateTimeDe, html, link, today, useApi, useEffect, useForm, useState, useSubmit } from "../util.js";

export function Bank() {
  const { data, error, reload } = useApi("/bank/connections");
  const { session, reload: reloadStore } = useStore();
  const [dialog, setDialog] = useState(null);
  if (error) return html`<${Notice} kind="error">${error}<//>`;
  if (!data) return html`<${Spinner} />`;
  const ready = Boolean(data.product_id) || session.demo;
  const refresh = () => Promise.all([reload(), reloadStore()]);
  const act = (promise, text) => promise.then(() => { toast(text); return refresh(); }, (e) => toast(e.message, { kind: "error" }));
  const remove = async (c) => {
    if (await confirmAction({ title: "Bankverbindung entfernen?", text: "Der Zugang wird aus dieser Anwendung gelöscht. Konten und Umsätze bleiben erhalten.", confirm: "Entfernen" })) act(api(`/bank/connections/${c.id}`, { method: "DELETE" }), "Bankverbindung entfernt.");
  };
  const reset = async (c) => {
    if (await confirmAction({ title: "Freigabeverfahren zurücksetzen?", text: "Beim nächsten Abruf wählst du Verfahren und Gerät neu, zum Beispiel nach einem Handywechsel.", confirm: "Zurücksetzen", danger: false })) act(api(`/bank/connections/${c.id}/reset`, { method: "POST" }), "Zurückgesetzt.");
  };
  return html`<${PageHead} title="Bankverbindung" text="Umsätze per FinTS direkt von der Bank abrufen. Die Anwendung kann nur lesen, Überweisungen sind im Programm gesperrt.">
      ${ready && !session.demo && html`<button class=${data.connections.length ? "" : "primary"} onClick=${() => setDialog(["edit"])}><${Icon} name="plus" />Bank hinzufügen</button>`}<//>
    ${!session.demo && html`<${ProductId} value=${data.product_id} onSaved=${reload} />`}
    ${!ready && session.demo_offered && html`<section class="card demo-offer"><div><h2>Ohne Bankverbindung ausprobieren</h2><p class="muted">In der Demo spielst du einen Abruf mit einer simulierten Bank durch, samt Freigabe in der App. Deine eigenen Daten bleiben davon getrennt.</p></div>
      <${DemoButton} session=${session} page="bank">Abruf ausprobieren<//></section>`}
    ${data.connections.map((c) => html`<section class="card" key=${c.id}>
      <header class="card-head"><div><h2>${c.name}</h2><p>${c.last_sync_at ? `Zuletzt abgerufen am ${dateTimeDe(c.last_sync_at)}` : "Noch nie abgerufen"}</p></div>
        <div class="row" style="gap:6px">${!session.demo && html`<button class="quiet small" onClick=${() => setDialog(["edit", c])}>Bearbeiten</button><button class="quiet small" onClick=${() => reset(c)}>Verfahren zurücksetzen</button>`}
          <button class="quiet small" onClick=${() => remove(c)}>Entfernen</button><button class="primary" disabled=${!ready} onClick=${() => setDialog(["sync", c])}><${Icon} name="repeat" />Jetzt abrufen</button></div></header>
      ${c.last_status === "error" && html`<${Notice} kind="error" action=${c.has_diagnostics && html`<button class="link" onClick=${() => setDialog(["diagnostics", c])}>Diagnosebericht</button>`}>Letzter Versuch: ${c.last_message}<//>`}
      ${c.accounts.length ? html`<ul class="simple-list">${c.accounts.map((a) => html`<li key=${a.id}><a class="grow" href=${link("umsaetze", { accounts: a.id, period: "all" })}>${a.name}</a><span class="muted">${a.last_sync_at ? dateTimeDe(a.last_sync_at) : ""}</span></li>`)}</ul>`
        : html`<p class="muted">Beim ersten Abruf werden deine Konten automatisch angelegt oder bereits importierten Konten zugeordnet.</p>`}
      ${c.last_status !== "error" && c.has_diagnostics && !session.demo && html`<p style="margin-top:8px"><button class="link" onClick=${() => setDialog(["diagnostics", c])}>Diagnosebericht ansehen</button></p>`}</section>`)}
    ${ready && !data.connections.length && html`<section class="card"><p class="empty">Noch keine Bank eingerichtet.</p></section>`}
    <section class="card stack" style="gap:8px"><h2>Was mit deinen Zugangsdaten passiert</h2><ul>
      <li>Dein Passwort steht nur während des Abrufs im Arbeitsspeicher, auf Wunsch bis zum Beenden der Anwendung. Es wird nie gespeichert oder protokolliert.</li>
      <li>Der Anmeldename liegt in der Datenbank auf deinem Rechner. Die Verbindung geht direkt zum Server der Bank, ohne Dienstleister dazwischen.</li>
      <li>Schlägt eine Anmeldung fehl, wird sie nicht automatisch wiederholt, damit dein Zugang nicht gesperrt wird.</li></ul></section>
    ${dialog?.[0] === "edit" && html`<${ConnectionForm} connection=${dialog[1]} preset=${data.presets[0]} onClose=${() => setDialog(null)} onSaved=${reload} />`}
    ${dialog?.[0] === "sync" && html`<${SyncDialog} connection=${dialog[1]} demo=${session.demo} onClose=${() => { setDialog(null); refresh(); }} />`}
    ${dialog?.[0] === "diagnostics" && html`<${Diagnostics} connection=${dialog[1]} onClose=${() => setDialog(null)} />`}`;
}

function ProductId({ value, onSaved }) {
  const [editing, setEditing] = useState(!value);
  const { values, field } = useForm({ id: value });
  const { busy, error, submit } = useSubmit(async () => {
    await api("/settings", { method: "PUT", body: { fints_product_id: values.id } });
    await onSaved();
    setEditing(!values.id.trim());
  });
  if (!editing) return html`<p class="muted">FinTS-Registrierungsnummer ist hinterlegt. <button class="link" onClick=${() => setEditing(true)}>Ändern</button></p>`;
  return html`<section class="card stack"><h2>${value ? "FinTS-Registrierungsnummer ändern" : "Einmalig: FinTS-Registrierungsnummer (Produkt-ID) eintragen"}</h2>
    <p class="muted">Deutsche Banken verlangen, dass sich jedes Programm mit einer Nummer der Deutschen Kreditwirtschaft ausweist. Du beantragst sie kostenlos auf deinen Namen. Bis sie da ist, kannst du mit dem <a href=${link("import")}>Datei-Import</a> arbeiten.</p>
    <ol class="steps"><li>Auf <a href="https://www.fints.org/de/hersteller/produktregistrierung" target="_blank" rel="noreferrer">fints.org</a> das Formular zur Produktregistrierung herunterladen.</li>
      <li>Ausfüllen (Produktname frei wählbar, z. B. „Finanzen privat“) und so abschicken, wie es im Formular steht. Das Feld für die Registrierungsnummer bleibt leer.</li><li>Die Nummer aus der Antwort hier eintragen. Sie kommt meist nach 10 bis 15 Werktagen.</li></ol>
    <form class="row" onSubmit=${submit}><input style="width:320px" aria-label="Registrierungsnummer" placeholder="Registrierungsnummer" autocomplete="off" spellcheck="false" ...${field("id")} />
      <button class="primary" disabled=${busy || !values.id.trim()}>Speichern</button>${value && html`<button type="button" onClick=${() => setEditing(false)}>Abbrechen</button>`}</form>
    <${FormError} error=${error} /></section>`;
}

function ConnectionForm({ connection, preset, onClose, onSaved }) {
  const { values, field } = useForm({ name: "DKB", bank_code: preset.bank_code, url: preset.url, login_name: "", customer_id: "", ...connection });
  const { busy, error, submit } = useSubmit(async () => {
    const { name, bank_code, url, login_name, customer_id } = values;
    await api(connection ? `/bank/connections/${connection.id}` : "/bank/connections", { method: connection ? "PUT" : "POST", body: { name, bank_code, url, login_name, customer_id } });
    await onSaved();
    onClose();
  });
  return html`<${Modal} title=${connection ? "Bankverbindung bearbeiten" : "Bank hinzufügen"} onClose=${onClose} onSubmit=${submit} footer=${html`<button type="button" onClick=${onClose}>Abbrechen</button><button class="primary" disabled=${busy}>Speichern</button>`}>
    <${Field} label="Anmeldename" hint="Derselbe wie beim Login auf dkb.de. Das Passwort wird erst beim Abruf gefragt."><input required autofocus autocomplete="off" spellcheck="false" ...${field("login_name")} /><//>
    <${Field} label="Bezeichnung"><input required maxlength="60" ...${field("name")} /><//>
    <details><summary>Erweitert: Zugangsdaten des FinTS-Servers</summary><div class="form-grid" style="margin-top:12px">
      <${Field} label="Bankleitzahl"><input required pattern="\\d{8}" ...${field("bank_code")} /><//><${Field} label="Kunden-ID" hint="Bei der DKB leer lassen."><input autocomplete="off" ...${field("customer_id")} /><//>
      <${Field} label="Serveradresse" class="full" hint="Voreingestellt für die DKB. Andere Banken mit FinTS funktionieren meist auch."><input required type="url" pattern="https://.*" ...${field("url")} /><//></div></details>
    <${FormError} error=${error} /><//>`;
}

/** Abruf mit allen Rückfragen der Bank: Verfahren wählen, App-Freigabe, TAN. */
function SyncDialog({ connection, demo, onClose }) {
  const [state, setState] = useState(null);
  const { values, field, check, patch } = useForm({ pin: "", remember_pin: false, since: connection.default_since, tan: "" });
  const askPin = !demo && !connection.pin_remembered;
  const finished = ["done", "error", "cancelled"].includes(state?.status);
  const { busy, error, submit } = useSubmit(async () => {
    const next = await api(`/bank/connections/${connection.id}/sync`, { body: { pin: values.pin, remember_pin: values.remember_pin, since: values.since } });
    patch({ pin: "" });
    setState(next);
  });
  useEffect(() => {
    if (!state || finished) return;
    let active = true;
    const timer = setInterval(async () => {
      try {
        const next = await api(`/bank/sync/${state.id}`);
        if (active) setState(next);
      } catch (e) {
        if (active && e.status === 404) setState({ status: "error", message: e.message });
      }
    }, 900);
    return () => { active = false; clearInterval(timer); };
  }, [state?.id, finished]);
  const answer = async (value) => { patch({ tan: "" }); setState(await api(`/bank/sync/${state.id}/answer`, { body: { value } })); };
  const close = () => { if (state && !finished) api(`/bank/sync/${state.id}/cancel`, { method: "POST" }).catch(() => {}); onClose(); };

  if (!state) {
    return html`<${Modal} title=${`${connection.name} abrufen`} onClose=${onClose} onSubmit=${submit} footer=${html`<button type="button" onClick=${onClose}>Abbrechen</button><button class="primary" disabled=${busy}>Abrufen</button>`}>
      ${askPin && html`<${Field} label="Passwort fürs Online-Banking" hint="Wird nur für diesen Abruf verwendet und nicht gespeichert."><input type="password" required autofocus autocomplete="off" ...${field("pin")} /><//>
        <${Check} label="Bis zum Beenden der Anwendung merken" hint="Nur im Arbeitsspeicher, nie auf der Festplatte." ...${check("remember_pin")} />`}
      <${Field} label="Umsätze ab" hint=${connection.last_sync_at ? "Einige Tage Überlappung fangen nachträgliche Buchungen auf." : "Für mehr als 90 Tage verlangt die Bank meist eine zusätzliche Freigabe. Ältere Umsätze lassen sich auch als Datei importieren."}>
        <input type="date" required max=${today()} min=${addDays(today(), -3 * 365)} ...${field("since")} /><//>
      <${FormError} error=${error} /><//>`;
  }
  return html`<${Modal} title=${`${connection.name} abrufen`} onClose=${close} footer=${html`<button class=${finished ? "primary" : ""} onClick=${close}>${finished ? "Schließen" : "Abbrechen"}</button>`}>
    <div class="sync" aria-live="polite">
      ${state.status === "running" && html`<div class="spinner"></div><p>${state.message}</p>`}
      ${state.status === "app" && html`<${Icon} name="phone" /><p><strong>Freigabe in deiner Banking-App</strong></p><p>${state.message}</p>
        ${state.manual ? html`<button class="primary" onClick=${() => answer("ok")}>Ich habe freigegeben</button>` : html`<p class="muted">Es geht automatisch weiter, sobald du bestätigt hast.</p><button onClick=${() => answer("ok")}>Jetzt prüfen</button>`}`}
      ${state.status === "choose" && html`<p><strong>${state.message}</strong></p>${state.options.map((o) => html`<button key=${o.id} onClick=${() => answer(o.id)}>${o.label}</button>`)}`}
      ${state.status === "tan" && html`<p>${state.message}</p>${state.image && html`<img src=${state.image} alt="Grafik zum Scannen mit dem TAN-Generator" />`}
        <form class="row" onSubmit=${(e) => { e.preventDefault(); if (values.tan) answer(values.tan); }}><input style="width:160px" autofocus inputmode="numeric" autocomplete="one-time-code" aria-label="TAN" placeholder="TAN" ...${field("tan")} /><button class="primary">Bestätigen</button></form>`}
      ${finished && html`<div style="width:100%;text-align:left" class="stack"><${Notice} kind=${{ done: "success", error: "error", cancelled: "warning" }[state.status]}>${state.message}<//>
        ${state.accounts && html`<ul class="simple-list">${state.accounts.map((a) => html`<li key=${a.name}><span class="grow">${a.name}${a.created ? " (neu angelegt)" : ""}</span><span class=${a.error ? "" : "muted"}>${a.error || (a.new_count ? `${a.new_count} neu` : "aktuell")}</span></li>`)}</ul>`}</div>`}
    </div><//>`;
}

function Diagnostics({ connection, onClose }) {
  const { data, error } = useApi(`/bank/connections/${connection.id}/diagnostics`);
  const text = data ? JSON.stringify(data, null, 2) : "";
  const copy = () => navigator.clipboard.writeText(text).then(() => toast("Bericht kopiert."), () => toast("Kopieren nicht möglich. Bitte den Text markieren.", { kind: "error" }));
  return html`<${Modal} wide title="Diagnosebericht" onClose=${onClose} footer=${html`<button onClick=${copy} disabled=${!data}>Kopieren</button><button class="primary" onClick=${onClose}>Schließen</button>`}>
    <p class="muted">Technische Angaben zum letzten Abruf, ohne Kontonummern, Namen, Beträge und Umsätze. Lies ihn durch, bevor du ihn weitergibst.</p>
    ${error ? html`<${Notice} kind="error">${error}<//>` : html`<pre style="margin:0;overflow:auto;background:var(--sunken);padding:12px;border-radius:8px;font-size:12.5px">${text}</pre>`}<//>`;
}
