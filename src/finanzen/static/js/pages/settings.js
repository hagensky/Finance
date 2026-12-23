import { api } from "../api.js";
import { Field, FormError, MoneyInput, Notice, PageHead, Segmented, Spinner, toast, useStore } from "../components.js";
import { html, useApi, useForm, useState, useSubmit } from "../util.js";

export function Settings() {
  const { session } = useStore();
  const { data, error } = useApi("/settings");
  if (error) return html`<${Notice} kind="error">${error}<//>`;
  if (!data) return html`<${Spinner} />`;
  return html`<${PageHead} title="Einstellungen" />
    <div class="grid"><div class="span-6 stack"><${Appearance} /><${LowBalance} value=${data.low_balance_cents} />${!session.demo && html`<${Password} /><${RecoveryKey} />`}</div>
      <div class="span-6 stack"><${Backups} /><section class="card stack" style="gap:8px"><h2>Über diese Anwendung</h2><p class="muted">Version ${session.version}</p><p>Alle Daten liegen in <code>${data.data_dir}</code></p>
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
  return html`<form class="card stack" onSubmit=${submit}><h2>Warnschwelle im Forecast</h2>
    <${Field} label="Warnen, wenn das verfügbare Geld unter diesen Betrag fällt"><${MoneyInput} value=${amount} onChange=${setAmount} /><//><${FormError} error=${error} /><div><button class="primary" disabled=${busy}>Speichern</button></div></form>`;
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
  const { data, reload } = useApi("/backups");
  const { busy, error, submit } = useSubmit(async () => { await api("/backups", { method: "POST" }); await reload(); toast("Sicherung angelegt."); });
  return html`<section class="card stack"><div class="row spread"><h2>Sicherungen</h2><button class="small" disabled=${busy} onClick=${submit}>Jetzt sichern</button></div>
    <p class="muted">Vor jedem Import und Bankabruf wird automatisch gesichert, die letzten 20 bleiben erhalten. Kopiere ab und zu eine auf ein anderes Laufwerk. Zum Öffnen braucht es das Passwort vom Zeitpunkt der Sicherung.</p><${FormError} error=${error} />
    ${data?.length ? html`<ul class="simple-list">${data.slice(0, 8).map((b) => html`<li key=${b.name}><span class="grow" title=${b.name}>${b.name}</span>${!b.encrypted && html`<span class="tag warning">Unverschlüsselt</span>`}<span class="muted">${Math.max(1, Math.round(b.size / 1024))} KB</span>
      <a href=${`api/backups/${b.name}`} download>Herunterladen</a></li>`)}</ul>` : html`<p class="empty">Noch keine Sicherung.</p>`}</section>`;
}
