import { api } from "../api.js";
import { Check, Field, FormError, Notice } from "../components.js";
import { html, useForm, useState, useSubmit } from "../util.js";

const MISMATCH = "Die beiden Passwörter stimmen nicht überein.";

function Frame({ onSubmit, wide, children }) {
  return html`<div class="login"><form class=${`card ${wide ? "wide" : ""}`} onSubmit=${onSubmit}>
    <div class="brand"><img src="favicon.svg" alt="" />Finanzen</div>${children}</form></div>`;
}

function NewPassword({ field, label = "Passwort", autofocus }) {
  return html`<${Field} label=${label} hint="Mindestens 10 Zeichen"><input type="password" autofocus=${autofocus} required minlength="10" autocomplete="new-password" ...${field("password")} /><//>
    <${Field} label=${`${label} wiederholen`}><input type="password" required autocomplete="new-password" ...${field("repeat")} /><//>`;
}

/** Anmelden, erstes Passwort festlegen oder ein vergessenes ersetzen. `onDone` bekommt einen neuen Wiederherstellungsschlüssel, falls es einen gibt. */
export function Login({ session, onDone }) {
  const [forgotten, setForgotten] = useState(false);
  if (session.setup_required) return html`<${Setup} onDone=${onDone} />`;
  if (forgotten) return html`<${Forgotten} onDone=${onDone} onBack=${() => setForgotten(false)} />`;
  return html`<${SignIn} encrypts=${session.encrypts_on_login} onDone=${onDone} onForgotten=${() => setForgotten(true)} />`;
}

function Setup({ onDone }) {
  const { values, field } = useForm({ password: "", repeat: "" });
  const { busy, error, submit } = useSubmit(async () => {
    if (values.password !== values.repeat) throw new Error(MISMATCH);
    onDone((await api("/setup", { body: { password: values.password } })).recovery_key);
  });
  return html`<${Frame} onSubmit=${submit}>
    <p>Lege zuerst ein Passwort fest. Damit werden deine Daten verschlüsselt. Mit deinem Online-Banking hat es nichts zu tun.</p>
    <input type="text" name="username" autocomplete="username" value="finanzen" hidden />
    <${NewPassword} field=${field} autofocus />
    <${FormError} error=${error} />
    <button class="primary" disabled=${busy}>${busy ? "Einen Moment …" : "Passwort festlegen"}</button>
  <//>`;
}

function SignIn({ encrypts, onDone, onForgotten }) {
  const { values, field } = useForm({ password: "" });
  const { busy, error, submit } = useSubmit(async () => onDone((await api("/login", { body: values })).recovery_key));
  return html`<${Frame} onSubmit=${submit}>
    ${encrypts && html`<p>Neu: Deine Daten werden ab jetzt verschlüsselt gespeichert. Das geschieht einmalig bei dieser Anmeldung, auch für die vorhandenen Sicherungen.</p>`}
    <input type="text" name="username" autocomplete="username" value="finanzen" hidden />
    <${Field} label="Passwort"><input type="password" autofocus required autocomplete="current-password" ...${field("password")} /><//>
    <${FormError} error=${error} />
    <button class="primary" disabled=${busy}>${busy ? (encrypts ? "Daten werden verschlüsselt …" : "Einen Moment …") : "Anmelden"}</button>
    ${encrypts ? html`<p class="hint">Passwort vergessen? Im Programmordner lässt es sich jetzt noch mit „uv run finanzen passwort“ neu setzen.</p>`
      : html`<button type="button" class="quiet" onClick=${onForgotten}>Passwort vergessen?</button>`}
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
