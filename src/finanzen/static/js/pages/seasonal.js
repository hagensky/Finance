// Saisonales im Forecast: Vorschläge annehmen oder ablehnen, angenommene ändern. Wiederkehrende Einnahmen zählen von selbst.
import { api } from "../api.js";
import { Field, FormError, Icon, Modal, MoneyInput, toast } from "../components.js";
import { count, eur0, html, link, monthEnd, monthLong, monthName, signed, useApi, useForm, useState, useSubmit } from "../util.js";

const nameOf = (month) => monthName(`2000-${String(month).padStart(2, "0")}-01`);
const linkTo = (categoryId, month) => link("umsaetze", { category: categoryId, period: "custom", from: `${month}-01`, to: monthEnd(`${month}-01`) });

const decision = ({ category_id, month, amount_cents, based_on }, status) => api("/seasonal", { body: { category_id, month, amount_cents, based_on, status } });

export function Seasonal({ onChanged }) {
  const { data, loading, reload } = useApi("/seasonal");
  const [editing, setEditing] = useState(null);
  if (!data) return null;
  const { accepted, automatic, suggestions, rejected_count: rejected } = data;
  const refresh = () => Promise.all([reload(), onChanged()]);
  const act = (promise, text) => promise.then(() => { toast(text); return refresh(); }, (e) => toast(e.message, { kind: "error" }));
  const decide = (item, status) => act(decision(item, status),
    status === "accepted" ? `„${item.name}“ zählt ab jetzt jeden ${nameOf(item.month)} im Forecast.` : "Vorschlag ausgeblendet.");
  return html`<section class="card span-12 stack" aria-busy=${loading}><header class="card-head" style="margin:0"><div><h2>Saisonales</h2><p>Was nur in bestimmten Monaten anfällt. Ausgaben wie Weihnachten oder Urlaub kommen erst in den Forecast, wenn du sie annimmst. Einnahmen wie Weihnachtsgeld zählen von selbst, sobald es sie zwei Jahre in Folge gab.</p></div>
      ${rejected > 0 && html`<button class="quiet small" onClick=${() => act(api("/seasonal", { method: "DELETE" }), "Alle Vorschläge sind wieder da.")}>${count(rejected, "ausgeblendeten Vorschlag", "ausgeblendete Vorschläge")} wieder zeigen</button>`}</header>
    ${automatic.length > 0 && html`<ul class="simple-list">${automatic.map((s) => html`<li key=${`${s.category_id}-${s.month}`}><span class="grow">${s.name}: zusätzliche Einnahmen<span class="hint">jeden ${nameOf(s.month)}, <a href=${linkTo(s.category_id, s.based_on)}>nach ${monthLong(`${s.based_on}-01`)}</a> und dem Jahr davor</span></span><span class="num positive">${signed(s.amount_cents, eur0)}</span>
      <button class="quiet small" onClick=${() => setEditing(s)}>Betrag ändern</button><button class="quiet icon-only" aria-label=${`${s.name} im ${nameOf(s.month)} entfernen`} onClick=${() => act(decision(s, "rejected"), "Zählt nicht mehr im Forecast.")}><${Icon} name="close" /></button></li>`)}</ul>`}
    ${/* Eine Einnahme nur zu vergessen, brächte sie sofort von selbst zurück. */ accepted.length > 0 && html`<ul class="simple-list">${accepted.map((s) => html`<li key=${s.id}><span class="grow">${s.name}<span class="hint">jeden ${nameOf(s.month)}, <a href=${linkTo(s.category_id, s.based_on)}>nach ${monthLong(`${s.based_on}-01`)}</a></span></span><span class="num">${signed(s.amount_cents, eur0)}</span>
      <button class="quiet small" onClick=${() => setEditing(s)}>Betrag ändern</button><button class="quiet icon-only" aria-label=${`${s.name} im ${nameOf(s.month)} entfernen`} onClick=${() => act(s.amount_cents > 0 ? decision(s, "rejected") : api(`/seasonal/${s.id}`, { method: "DELETE" }), "Zählt nicht mehr im Forecast.")}><${Icon} name="close" /></button></li>`)}</ul>`}
    ${suggestions.items.length > 0 && html`<div><h3>Vorschläge aus dem letzten Jahr</h3><ul class="simple-list">${suggestions.items.map((s) => html`<li key=${`${s.category_id}-${s.month}`}><span class="grow">${s.name} im ${nameOf(s.month)}${s.amount_cents > 0 ? ": zusätzliche Einnahmen" : ""}
        <span class="hint"><a href=${linkTo(s.category_id, s.based_on)}>${eur0(s.spent_cents)} im ${monthLong(`${s.based_on}-01`)}</a>, ${s.typical_cents ? `üblich sind ${eur0(s.typical_cents)}` : "sonst meist nichts"}${s.year_before_cents != null ? `. Ein Jahr davor ${eur0(s.year_before_cents)}` : ""}.</span></span><span class="num">${signed(s.amount_cents, eur0)}</span>
      <button class="small" onClick=${() => decide(s, "accepted")}>Jedes Jahr einplanen</button><button class="quiet small" onClick=${() => decide(s, "rejected")}>War einmalig</button></li>`)}</ul></div>`}
    ${!suggestions.ready ? html`<p class="hint">Vorschläge gibt es, sobald zwölf volle Monate an Umsätzen da sind. Bisher ${suggestions.months_available === 1 ? "ist es einer" : `sind es ${suggestions.months_available}`}.</p>`
      : !suggestions.items.length && !accepted.length && !automatic.length && html`<p class="hint">Im letzten Jahr war kein Monat auffällig anders.</p>`}
    ${editing && html`<${AmountForm} item=${editing} onClose=${() => setEditing(null)} onSaved=${refresh} />`}</section>`;
}

function AmountForm({ item, onClose, onSaved }) {
  const income = item.amount_cents > 0;
  const { values, patch } = useForm({ amount: Math.abs(item.amount_cents) });
  const { busy, error, submit } = useSubmit(async () => {
    if (!values.amount) throw new Error("Bitte einen Betrag eingeben.");
    const amount_cents = income ? Math.abs(values.amount) : -Math.abs(values.amount);
    await (item.id ? api(`/seasonal/${item.id}`, { method: "PATCH", body: { amount_cents } }) : decision({ ...item, amount_cents }, "accepted"));
    await onSaved();
    onClose();
  });
  return html`<${Modal} title=${`${item.name} im ${nameOf(item.month)}`} onClose=${onClose} onSubmit=${submit} footer=${html`<button type="button" onClick=${onClose}>Abbrechen</button><button class="primary" disabled=${busy}>Speichern</button>`}>
    <${Field} label=${`Zusätzliche ${income ? "Einnahmen" : "Ausgaben"} in diesem Monat`}><${MoneyInput} autofocus value=${values.amount} onChange=${(amount) => patch({ amount })} /><//><${FormError} error=${error} /><//>`;
}
