import { api } from "../api.js";
import { Check, DemoButton, Field, FormError, Modal, MoneyInput, Notice, PageHead, Segmented, Spinner, Term, toast, useStore } from "../components.js";
import { fileSize, html, useApi, useForm, useState, useSubmit } from "../util.js";
import { RestoreFields, backupLabel, useRestore } from "./login.js";

export function Settings() {
  const { session } = useStore();
  const { data, error } = useApi("/settings");
  if (error) return html`<${Notice} kind="error">${error}<//>`;
  if (!data) return html`<${Spinner} />`;
  return html`<${PageHead} title="Einstellungen" />
    <div class="grid"><div class="span-6 stack"><${Appearance} /><${LowBalance} value=${data.low_balance_cents} /><${NewCategories} value=${data.new_categories_ask_first} />${!session.demo && html`<${Checklist} value=${data.first_steps_visible} />`}${!session.demo && html`<${Password} /><${RecoveryKey} />`}</div>
      <div class="span-6 stack"><${Backups} />${session.demo_offered && html`<section class="card stack"><h2>Demo</h2><p>Alles gefahrlos ausprobieren, mit erfundenen Konten, einer simulierten Bank und Beispieldateien für den Import. Deine eigenen Daten bleiben davon getrennt.</p><div><${DemoButton} session=${session}>Demo öffnen<//></div></section>`}<section class="card stack" style="gap:8px"><h2>Über diese Anwendung</h2><p class="muted">Version ${session.version}</p><p>Alle Daten liegen in <code>${data.data_dir}</code></p>
        <p class="hint">Datenbank und Sicherungen sind verschlüsselt. Heruntergeladene Kontoauszüge und exportierte CSV-Dateien sind es nicht, sie schützt nur eine verschlüsselte Festplatte (BitLocker, FileVault, LUKS).</p></section></div></div>`;
}

function Appearance() {
  const [theme, setTheme] = useState(localStorage.getItem("finanzen-theme") || "auto");
  const choose = (value) => {
    setTheme(value);
    if (value === "auto") { localStorage.removeItem("finanzen-theme"); delete document.documentElement.dataset.theme; }
    else { localStorage.setItem("finanzen-theme", value); document.documentElement.dataset.theme = value; }
  };
  return html`<section class="card stack"><h2>Darstellung</h2><div><${Segmented} label="Darstellung" value=${theme} onChange=${choose} options=${[["auto", "Wie das System"], ["light", "Hell"], ["dark", "Dunkel"]]} /></div></section>`;
}

function LowBalance({ value }) {
  const [amount, setAmount] = useState(value);
  const { busy, error, submit } = useSubmit(async () => {
    await api("/settings", { method: "PUT", body: { low_balance_cents: amount ?? 0 } });
    toast("Warnschwelle gespeichert.");
  });
  return html`<form class="card stack" onSubmit=${submit}><h2>Warnschwelle im Forecast<${Term} id="warnschwelle" /></h2>
    <${Field} label="Warnen, wenn das Geld auf den Alltagskonten unter diesen Betrag fällt"><${MoneyInput} value=${amount} onChange=${setAmount} /><//><${FormError} error=${error} /><div><button class="primary" disabled=${busy}>Speichern</button></div></form>`;
}

/** Einstellung mit Häkchen, die sofort gespeichert wird. */
function useSwitch(key, value) {
  const [on, setOn] = useState(value);
  const change = async (e) => {
    const next = e.target.checked;
    setOn(next);
    try { await api("/settings", { method: "PUT", body: { [key]: next } }); toast("Gespeichert."); } catch (error) { setOn(!next); toast(error.message, { kind: "error" }); }
  };
  return { checked: on, onChange: change };
}

const Checklist = ({ value }) => html`<section class="card stack"><h2>Erste Schritte</h2>
  <${Check} label="Checkliste auf der Übersicht zeigen" hint="Führt durch die Einrichtung, vom ersten Konto bis zur Sicherung." ...${useSwitch("first_steps_visible", value)} /></section>`;

function NewCategories({ value }) {
  const ask = useSwitch("new_categories_ask_first", value);
  return html`<section class="card stack"><h2>Neue Kategorien</h2>
    <p class="muted">Fehlt für mehrere ähnliche Umsätze eine gebräuchliche Kategorie, zum Beispiel Kfz-Steuer oder Nachhilfe, legt Finanzen sie als Unterkategorie an und sagt dir Bescheid.</p>
    <${Check} label="Neue Kategorien immer erst vorschlagen" hint="Dann entsteht keine ohne deine Zustimmung." ...${ask} /></section>`;
}

function Password() {
  const empty = { current: "", next: "", repeat: "" };
  const { values, field, setValues } = useForm(empty);
  const { busy, error, submit } = useSubmit(async () => {
    if (values.next !== values.repeat) throw new Error("Die neuen Passwörter stimmen nicht überein.");
    await api("/password", { body: { current: values.current, new: values.next } });
    setValues(empty);
    toast("Passwort geändert. Andere Sitzungen sind abgemeldet.");
  });
  return html`<form class="card stack" onSubmit=${submit}><h2>Passwort ändern</h2>
    <${Field} label="Bisheriges Passwort"><input type="password" required autocomplete="current-password" ...${field("current")} /><//>
    <${Field} label="Neues Passwort" hint="Mindestens 10 Zeichen"><input type="password" required minlength="10" autocomplete="new-password" ...${field("next")} /><//>
    <${Field} label="Neues Passwort wiederholen"><input type="password" required autocomplete="new-password" ...${field("repeat")} /><//>
    <${FormError} error=${error} /><div><button class="primary" disabled=${busy}>Passwort ändern</button></div></form>`;
}

function RecoveryKey() {
  const { showRecoveryKey } = useStore();
  const { values, field } = useForm({ password: "" });
  const { busy, error, submit } = useSubmit(async () => showRecoveryKey((await api("/recovery-key", { body: values })).recovery_key));
  return html`<form class="card stack" onSubmit=${submit}><h2>Wiederherstellungsschlüssel</h2>
    <p class="muted">Damit setzt du ein vergessenes Passwort neu. Ist er verloren gegangen oder in falsche Hände geraten, erzeuge einen neuen. Der bisherige gilt dann nur noch für ältere Sicherungen.</p>
    <${Field} label="Passwort zur Bestätigung"><input type="password" required autocomplete="current-password" ...${field("password")} /><//>
    <${FormError} error=${error} /><div><button disabled=${busy}>Neuen Schlüssel erzeugen</button></div></form>`;
}

function Backups() {
  const { session } = useStore();
  const { data, reload } = useApi("/backups");
  const [restoring, setRestoring] = useState(null); // Name aus der Liste, "" für eine Datei
  const { busy, error, submit } = useSubmit(async () => { await api("/backups", { method: "POST" }); await reload(); toast("Sicherung angelegt."); });
  return html`<section class="card stack" data-tour="sicherungen"><div class="row spread"><h2>Sicherungen</h2><button class="small" disabled=${busy} onClick=${submit}>Jetzt sichern</button></div>
    <p class="muted">Vor jedem Import und Bankabruf wird automatisch gesichert, die letzten 20 bleiben erhalten. Lade ab und zu eine herunter und lege sie auf ein anderes Laufwerk.</p><${FormError} error=${error} />
    ${data?.length ? html`<ul class="simple-list">${data.slice(0, 8).map((b) => html`<li key=${b.name}><span class="grow" title=${b.name}>${backupLabel(b.name)}</span>${!b.encrypted && html`<span class="tag warning">Unverschlüsselt</span>`}<span class="muted">${fileSize(b.size)}</span>
      <a href=${`api/backups/${b.name}`} download onClick=${() => api("/first-steps/backup", { method: "PUT", body: { done: true } }).catch(() => {})}>Herunterladen</a>${!session.demo && html`<button class="link" onClick=${() => setRestoring(b.name)}>Einspielen</button>`}</li>`)}</ul>` : html`<p class="empty">Noch keine Sicherung.</p>`}
    ${!session.demo && html`<div><button onClick=${() => setRestoring("")}>Sicherung aus Datei einspielen</button></div>`}
    ${restoring != null && html`<${RestoreDialog} name=${restoring} onClose=${() => setRestoring(null)} />`}</section>`;
}

function RestoreDialog({ name, onClose }) {
  const { showRecoveryKey } = useStore();
  const { field, setFile, busy, error, submit } = useRestore("/restore", (recoveryKey) => {
    if (recoveryKey) showRecoveryKey(recoveryKey);
    else { location.hash = ""; location.reload(); }
  }, name);
  return html`<${Modal} title="Sicherung einspielen" onClose=${onClose} onSubmit=${submit} footer=${html`<button type="button" onClick=${onClose}>Abbrechen</button><button class="primary" disabled=${busy}>${busy ? "Einen Moment …" : "Einspielen"}</button>`}>
    <p>${name ? html`Finanzen kehrt zum Stand vom <strong>${backupLabel(name)}</strong> zurück.` : "Finanzen übernimmt den Stand aus der Datei."} Alles, was danach dazukam, verschwindet aus der Ansicht. Der jetzige Stand wird vorher gesichert und lässt sich genauso zurückholen.</p>
    <${RestoreFields} field=${field} setFile=${setFile} name=${name} /><${FormError} error=${error} /><//>`;
}
