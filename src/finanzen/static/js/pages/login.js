import { api } from "../api.js";
import { Field, FormError } from "../components.js";
import { html, useForm, useSubmit } from "../util.js";

export function Login({ setup, onDone }) {
  const { values, field } = useForm({ password: "", repeat: "" });
  const { busy, error, submit } = useSubmit(async () => {
    if (setup && values.password !== values.repeat) throw new Error("Die beiden Passwörter stimmen nicht überein.");
    await api(setup ? "/setup" : "/login", { body: { password: values.password } });
    onDone();
  });
  return html`<div class="login"><form class="card" onSubmit=${submit}>
    <div class="brand"><img src="favicon.svg" alt="" />Finanzen</div>
    ${setup && html`<p>Lege zuerst ein Passwort fest. Es schützt diese Anwendung und hat nichts mit deinem Online-Banking zu tun.</p>`}
    <input type="text" name="username" autocomplete="username" value="finanzen" hidden />
    <${Field} label="Passwort" hint=${setup && "Mindestens 10 Zeichen"}>
      <input type="password" autofocus required minlength=${setup ? 10 : null} autocomplete=${setup ? "new-password" : "current-password"} ...${field("password")} /><//>
    ${setup && html`<${Field} label="Passwort wiederholen"><input type="password" required autocomplete="new-password" ...${field("repeat")} /><//>`}
    <${FormError} error=${error} />
    <button class="primary" disabled=${busy}>${setup ? "Passwort festlegen" : "Anmelden"}</button>
    ${setup && html`<p class="hint">Vergessen? Auf deinem Rechner lässt es sich mit „finanzen passwort“ neu setzen.</p>`}
  </form></div>`;
}
