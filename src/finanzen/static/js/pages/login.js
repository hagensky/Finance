import { api } from "../api.js";
import { Check, DemoButton, Field, FormError, Icon, Notice } from "../components.js";
import { html, useForm, useState, useSubmit } from "../util.js";
import { EarlyHelp } from "./help.js";

const MISMATCH = "Die beiden Passwörter stimmen nicht überein.";

function Frame({ onSubmit, wide, children }) {
  const [help, setHelp] = useState(false);
  return html`<div class="login"><form class=${`card ${wide ? "wide" : ""}`} onSubmit=${onSubmit}>
    <div class="brand"><img src="favicon.svg" alt="" />Finanzen</div>${children}</form>
    <button type="button" class="quiet small" onClick=${() => setHelp(true)}><${Icon} name="help" />Hilfe</button>
    ${help && html`<${EarlyHelp} onClose=${() => setHelp(false)} />`}</div>`;
}

function NewPassword({ field, label = "Passwort", autofocus }) {
  return html`<${Field} label=${label} hint="Mindestens 10 Zeichen"><input type="password" autofocus=${autofocus} required minlength="10" autocomplete="new-password" ...${field("password")} /><//>
    <${Field} label=${`${label} wiederholen`}><input type="password" required autocomplete="new-password" ...${field("repeat")} /><//>`;
}

/** Anmelden, einrichten oder ein vergessenes Passwort ersetzen. `onDone` bekommt einen neuen Wiederherstellungsschlüssel, falls es einen gibt. */
export function Login({ session, onDone, onQuit }) {
  const [view, setView] = useState(null);
  const back = () => setView(null);
  if (view === "restore") return html`<${RestoreAtSetup} onDone=${onDone} onBack=${back} />`;
  if (session.damaged) return html`<${Damaged} backups=${session.backups} onDone=${onDone} onQuit=${onQuit} />`;
  if (session.setup_required) return html`<${Setup} session=${session} onDone=${onDone} onRestore=${() => setView("restore")} onQuit=${onQuit} />`;
  if (view === "forgotten") return html`<${Forgotten} onDone=${onDone} onBack=${back} />`;
  return html`<${SignIn} encrypts=${session.encrypts_on_login} onDone=${onDone} onForgotten=${() => setView("forgotten")} onQuit=${onQuit} />`;
}

const QuitButton = ({ onQuit }) => onQuit && html`<button type="button" class="quiet" onClick=${onQuit}><${Icon} name="power" />Beenden</button>`;

function Setup({ session, onDone, onRestore, onQuit }) {
  const { values, field } = useForm({ password: "", repeat: "" });
  const { busy, error, submit } = useSubmit(async () => {
    if (values.password !== values.repeat) throw new Error(MISMATCH);
    onDone((await api("/setup", { body: { password: values.password } })).recovery_key);
  });
  return html`<${Frame} onSubmit=${submit}>
    <h1>Willkommen</h1>
    <p>Lege zuerst ein Passwort fest. Damit werden deine Daten verschlüsselt, und du brauchst es bei jedem Start. Nimm nicht das Passwort deines Online-Bankings.</p>
    <input type="text" name="username" autocomplete="username" value="finanzen" hidden />
    <${NewPassword} field=${field} autofocus />
    <${FormError} error=${error} />
    <button class="primary" disabled=${busy}>${busy ? "Einen Moment …" : "Passwort festlegen"}</button>
    <div class="row login-links"><button type="button" class="quiet" onClick=${onRestore}>Ich habe schon eine Sicherung</button><${QuitButton} onQuit=${onQuit} /></div>
    ${session.demo_offered && html`<div class="login-demo"><p><strong>Erst einmal nur umsehen?</strong> Das geht ohne Passwort und ohne Bankverbindung.</p><div class="row"><${DemoButton} session=${session} /><${DemoButton} session=${session} tour>Rundgang starten<//></div></div>`}
  <//>`;
}

function RestoreAtSetup({ onDone, onBack }) {
  const { field, setFile, busy, error, submit } = useRestore("/setup/restore", onDone);
  return html`<${Frame} onSubmit=${submit}>
    <h1>Sicherung einspielen</h1>
    <p>Wähle eine Datei mit der Endung „.sicherung“, zum Beispiel vom bisherigen Rechner. Du findest sie dort in Finanzen unter „Einstellungen“ bei „Sicherungen“.</p>
    <${RestoreFields} field=${field} setFile=${setFile} />
    <${FormError} error=${error} />
    <button class="primary" disabled=${busy}>${busy ? "Einen Moment …" : "Einspielen"}</button>
    <button type="button" class="quiet" onClick=${onBack}>Zurück</button>
  <//>`;
}

function Damaged({ backups, onDone, onQuit }) {
  const [name, setName] = useState(backups[0] || "");
  const { field, setFile, busy, error, submit } = useRestore("/setup/restore", onDone, name);
  return html`<${Frame} onSubmit=${submit}>
    <${Notice} kind="error">Deine Datenbank lässt sich nicht öffnen. Die Schlüsseldatei fehlt, ist beschädigt oder passt nicht dazu.<//>
    <p>Mit einer Sicherung geht es weiter. Der jetzige Stand bleibt zusätzlich erhalten.</p>
    ${backups.length > 0 && html`<${Field} label="Sicherung"><select value=${name} onChange=${(e) => setName(e.target.value)}>
      ${backups.map((b) => html`<option key=${b} value=${b}>${backupLabel(b)}</option>`)}<option value="">Andere Datei …</option></select><//>`}
    <${RestoreFields} field=${field} setFile=${setFile} name=${name} />
    <${FormError} error=${error} />
    <button class="primary" disabled=${busy}>${busy ? "Einen Moment …" : "Einspielen"}</button><${QuitButton} onQuit=${onQuit} />
  <//>`;
}

const REASONS = { manuell: "von Hand", "vor-import": "vor einem Import", "vor-abruf": "vor einem Bankabruf", "vor-ruecknahme": "vor einer Rücknahme", "vor-wiederherstellung": "vor dem Einspielen" };

/** „finanzen-20261223-121541-948138-vor-import.sicherung“ → „23.12.2026, 12:15 Uhr, vor einem Import“ */
export function backupLabel(name) {
  const parts = name.match(/-(\d{4})(\d\d)(\d\d)-(\d\d)(\d\d)\d\d-\d+-([a-z-]+)\./);
  return parts ? `${parts[3]}.${parts[2]}.${parts[1]}, ${parts[4]}:${parts[5]} Uhr, ${REASONS[parts[6]] || parts[6]}` : name;
}

/** Sicherung hochladen (`file`) oder aus der Liste nehmen (`name`). */
export function useRestore(path, onDone, name = "") {
  const { values, field } = useForm({ secret: "" });
  const [file, setFile] = useState(null);
  const state = useSubmit(async () => {
    if (!name && !file) throw new Error("Bitte zuerst eine Datei auswählen.");
    const form = new FormData();
    form.append("secret", values.secret);
    if (name) form.append("name", name); else form.append("file", file);
    onDone((await api(path, { form })).recovery_key);
  });
  return { ...state, field, setFile };
}

export const RestoreFields = ({ field, setFile, name }) => html`
  ${!name && html`<${Field} label="Sicherungsdatei"><input type="file" required accept=".sicherung,.db" onChange=${(e) => setFile(e.target.files[0])} /><//>`}
  <${Field} label="Passwort dieser Sicherung" hint="Es gilt das Passwort von damals. Der Wiederherstellungsschlüssel geht auch."><input type="password" autofocus=${Boolean(name)} required autocomplete="current-password" ...${field("secret")} /><//>`;

function SignIn({ encrypts, onDone, onForgotten, onQuit }) {
  const { values, field } = useForm({ password: "" });
  const { busy, error, submit } = useSubmit(async () => onDone((await api("/login", { body: values })).recovery_key));
  return html`<${Frame} onSubmit=${submit}>
    ${encrypts && html`<p>Neu: Deine Daten werden ab jetzt verschlüsselt gespeichert. Das geschieht einmalig bei dieser Anmeldung, auch für die vorhandenen Sicherungen.</p>`}
    <input type="text" name="username" autocomplete="username" value="finanzen" hidden />
    <${Field} label="Passwort"><input type="password" autofocus required autocomplete="current-password" ...${field("password")} /><//>
    <${FormError} error=${error} />
    <button class="primary" disabled=${busy}>${busy ? (encrypts ? "Daten werden verschlüsselt …" : "Einen Moment …") : "Anmelden"}</button>
    ${encrypts ? html`<p class="hint">Passwort vergessen? Im Programmordner lässt es sich jetzt noch mit „uv run finanzen passwort“ neu setzen.</p><${QuitButton} onQuit=${onQuit} />`
      : html`<div class="row login-links"><button type="button" class="quiet" onClick=${onForgotten}>Passwort vergessen?</button><${QuitButton} onQuit=${onQuit} /></div>`}
  <//>`;
}

function Forgotten({ onDone, onBack }) {
  const { values, field } = useForm({ key: "", password: "", repeat: "" });
  const { busy, error, submit } = useSubmit(async () => {
    if (values.password !== values.repeat) throw new Error(MISMATCH);
    await api("/recover", { body: { recovery_key: values.key, password: values.password } });
    onDone(null);
  });
  return html`<${Frame} onSubmit=${submit}>
    <p>Mit dem Wiederherstellungsschlüssel kannst du ein neues Passwort setzen. Du hast ihn beim Einrichten notiert.</p>
    <${Field} label="Wiederherstellungsschlüssel" hint="Acht Gruppen mit je vier Zeichen"><input class="mono" autofocus required autocomplete="off" autocapitalize="characters" spellcheck="false" ...${field("key")} /><//>
    <${NewPassword} field=${field} label="Neues Passwort" />
    <${FormError} error=${error} />
    <button class="primary" disabled=${busy}>${busy ? "Einen Moment …" : "Passwort neu setzen"}</button>
    <button type="button" class="quiet" onClick=${onBack}>Zurück zur Anmeldung</button>
  <//>`;
}

/** Zeigt einen neuen Wiederherstellungsschlüssel, bis bestätigt ist, dass er notiert wurde. */
export function ShowRecoveryKey({ value, onDone }) {
  const [noted, setNoted] = useState(false);
  const { busy, error, submit } = useSubmit(async () => { await api("/recovery-key/confirm", { method: "POST" }); onDone(); });
  const save = () => {
    const text = `Wiederherstellungsschlüssel der Anwendung „Finanzen“\r\n\r\n${value}\r\n\r\nDamit lässt sich ein vergessenes Passwort neu setzen. Getrennt vom Rechner aufbewahren.\r\n`;
    const url = URL.createObjectURL(new Blob([text], { type: "text/plain" }));
    Object.assign(document.createElement("a"), { href: url, download: "Finanzen-Wiederherstellungsschluessel.txt" }).click();
    setTimeout(() => URL.revokeObjectURL(url), 1000);
  };
  return html`<${Frame} wide onSubmit=${submit}>
    <h1>Dein Wiederherstellungsschlüssel</h1>
    <p>Deine Daten sind verschlüsselt. Vergisst du das Passwort, kommst du nur mit diesem Schlüssel wieder an sie heran.</p>
    <p class="recovery-key mono">${value}</p>
    <div class="row"><button type="button" onClick=${() => print()}>Drucken</button><button type="button" onClick=${save}>Als Textdatei speichern</button></div>
    <${Notice} kind="warning">Er wird nur dieses eine Mal angezeigt. Bewahre ihn getrennt vom Rechner auf, zum Beispiel ausgedruckt oder in einem Passwortmanager. Wer ihn und deine Daten hat, kann alles lesen.<//>
    <${Check} label="Ich habe den Schlüssel sicher aufbewahrt." checked=${noted} onChange=${(e) => setNoted(e.target.checked)} />
    <${FormError} error=${error} />
    <button class="primary" disabled=${busy || !noted}>Weiter</button>
  <//>`;
}

/** Die Seite wurde geschlossen, bevor der Schlüssel notiert war: Der alte ist nicht mehr abrufbar, also gibt es einen neuen. */
export function RenewRecoveryKey({ onKey }) {
  const { values, field } = useForm({ password: "" });
  const { busy, error, submit } = useSubmit(async () => onKey((await api("/recovery-key", { body: values })).recovery_key));
  return html`<${Frame} onSubmit=${submit}>
    <p>Du hast noch nicht bestätigt, dass du deinen Wiederherstellungsschlüssel aufbewahrt hast. Erzeuge einen neuen, der bisherige gilt dann nicht mehr.</p>
    <${Field} label="Passwort"><input type="password" autofocus required autocomplete="current-password" ...${field("password")} /><//>
    <${FormError} error=${error} />
    <button class="primary" disabled=${busy}>${busy ? "Einen Moment …" : "Neuen Schlüssel erzeugen"}</button>
  <//>`;
}
