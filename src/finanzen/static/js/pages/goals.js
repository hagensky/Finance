import { api } from "../api.js";
import { AccountSelect, Field, FormError, Icon, Modal, MoneyInput, Notice, PageHead, Spinner, toast, useStore } from "../components.js";
import { accountLink, dateDe, eur0, html, monthLong, today, useApi, useForm, useState, useSubmit } from "../util.js";

const STATES = { reached: "Erreicht", on_track: "Im Plan", behind: "Hinter dem Plan", overdue: "Termin überschritten", open: "Ohne Termin" };

/** Was als Nächstes zu tun ist, in einem Satz. */
function outlook(goal) {
  const until = goal.expected_date && `voraussichtlich im ${monthLong(goal.expected_date)}`;
  if (goal.status === "reached") return "Das Geld ist da.";
  if (goal.status === "overdue") return `Es fehlen noch ${eur0(goal.missing_cents)}.`;
  if (goal.status === "open") return until ? `Fertig ${until}, wenn es so weitergeht.` : "Zurzeit wächst das Konto nicht.";
  const needed = `Nötig sind ${eur0(goal.needed_monthly_cents)} im Monat bis zum ${dateDe(goal.target_date)}.`;
  if (goal.status === "on_track") return `${needed} Fertig ${until}.`;
  return `${needed} ${until ? `So wie bisher bist du ${until} fertig.` : "Zurzeit wächst das Konto nicht."}`;
}

export function GoalLine({ goal, children }) {
  const ratio = goal.saved_cents / goal.amount_cents;
  const late = goal.status === "behind" || goal.status === "overdue";
  return html`<div class="budget"><div class="budget-line"><span class="tx-name">${goal.name}</span><span class="num">${eur0(goal.saved_cents)} <span class="muted">von ${eur0(goal.amount_cents)}</span></span></div>
    <div class="meter" role="meter" aria-valuemin="0" aria-valuemax="100" aria-valuenow=${Math.floor(ratio * 100)} aria-label=${`${goal.name}: ${Math.floor(ratio * 100)} % gespart`}><div class="meter-fill" style=${`width:${ratio * 100}%`}></div></div>
    <span class="hint"><span class=${`tag ${late ? "warning" : ""}`}>${STATES[goal.status]}</span> ${outlook(goal)}</span>${children}</div>`;
}

export function Goals() {
  const { data, error, loading, reload } = useApi("/goals");
  const { accounts } = useStore();
  const [editing, setEditing] = useState(null);
  if (error) return html`<${Notice} kind="error">${error}<//>`;
  if (!data) return html`<${Spinner} />`;
  const move = (group, index, step) => {
    const ids = group.map((g) => g.id);
    [ids[index], ids[index + step]] = [ids[index + step], ids[index]];
    return api("/goals/order", { body: { ids } }).then(reload, (e) => toast(e.message, { kind: "error" }));
  };
  return html`<${PageHead} title="Sparziele" text="Worauf du sparst und ob es rechtzeitig reicht. Der Stand kommt direkt vom Sparkonto, die Aussicht aus dem Forecast.">
      <button class="primary" disabled=${!accounts.length} onClick=${() => setEditing({})}><${Icon} name="plus" />Sparziel anlegen</button><//>
    ${!data.goals.length && html`<section class="card"><p class="empty">Noch keine Sparziele. Lege eines an, zum Beispiel einen Notgroschen, den nächsten Urlaub oder ein Auto.</p></section>`}
    ${data.accounts.map((account) => {
      const group = data.goals.filter((g) => g.account_id === account.account_id);
      return html`<section class="card" key=${account.account_id} aria-busy=${loading}>
        <header class="card-head"><div><h2>${account.name}</h2><p>${eur0(account.balance_cents)} auf dem Konto${account.free_cents > 0 ? `, davon ${eur0(account.free_cents)} nicht verplant` : ""}${account.monthly_cents ? `. ${account.monthly_cents > 0 ? "Wächst" : "Schrumpft"} zurzeit um etwa ${eur0(Math.abs(account.monthly_cents))} im Monat.` : "."}</p></div>
          <a href=${accountLink(accounts.find((a) => a.id === account.account_id) || { id: account.account_id })}>Zum Konto</a></header>
        <div class="stack">${group.map((goal, i) => html`<${GoalLine} key=${goal.id} goal=${goal}><div class="row">
            <button class="quiet small" onClick=${() => setEditing(goal)}>Bearbeiten</button>
            ${group.length > 1 && html`<button class="quiet small icon-only" disabled=${i === 0} aria-label=${`${goal.name} wichtiger`} title="Wichtiger" onClick=${() => move(group, i, -1)}><${Icon} name="up" /></button>
              <button class="quiet small icon-only" disabled=${i === group.length - 1} aria-label=${`${goal.name} weniger wichtig`} title="Weniger wichtig" onClick=${() => move(group, i, 1)}><${Icon} name="down" /></button>`}</div><//>`)}</div>
        ${group.length > 1 && html`<p class="hint" style="margin-top:10px">Das Geld auf dem Konto zählt zuerst für das oberste Ziel, dann für das nächste.</p>`}</section>`;
    })}
    ${editing && html`<${GoalForm} goal=${editing.id ? editing : null} onClose=${() => setEditing(null)} onSaved=${reload} />`}`;
}

function GoalForm({ goal, onClose, onSaved }) {
  const { accounts } = useStore();
  const usable = (a) => !["credit_card", "loan"].includes(a.type);
  const first = accounts.find((a) => a.type === "savings" && !a.archived) || accounts.find((a) => usable(a) && !a.archived);
  const { values, field, patch } = useForm({ name: "", amount_cents: null, target_date: "", account_id: first?.id ?? "", ...goal });
  const { busy, error, submit } = useSubmit(async () => {
    if (!values.amount_cents || values.amount_cents < 0) throw new Error("Bitte einen Betrag über null eingeben.");
    if (!values.account_id) throw new Error("Bitte ein Konto wählen.");
    const body = { name: values.name, amount_cents: values.amount_cents, target_date: values.target_date || null, account_id: Number(values.account_id) };
    await api(goal ? `/goals/${goal.id}` : "/goals", { method: goal ? "PUT" : "POST", body });
    await onSaved();
    onClose();
  });
  const remove = () => api(`/goals/${goal.id}`, { method: "DELETE" }).then(async () => { await onSaved(); onClose(); toast("Sparziel gelöscht."); }, (e) => toast(e.message, { kind: "error" }));
  return html`<${Modal} title=${goal ? "Sparziel bearbeiten" : "Sparziel anlegen"} onClose=${onClose} onSubmit=${submit} footer=${html`
      ${goal && html`<button type="button" class="quiet left" onClick=${remove}>Löschen</button>`}
      <button type="button" onClick=${onClose}>Abbrechen</button><button class="primary" disabled=${busy}>Speichern</button>`}>
    <div class="form-grid">
      <${Field} label="Wofür?" class="full"><input required maxlength="100" autofocus placeholder="z. B. Notgroschen" ...${field("name")} /><//>
      <${Field} label="Betrag"><${MoneyInput} value=${values.amount_cents} onChange=${(v) => patch({ amount_cents: v })} /><//>
      <${Field} label="Bis wann?" hint="Optional"><input type="date" min=${goal ? null : today()} ...${field("target_date")} /><//>
      <${Field} label="Auf welchem Konto liegt das Geld?" class="full" hint="Es zählt, was auf dem Konto ist. Am besten eignet sich ein Konto nur zum Sparen."><${AccountSelect} filter=${usable} value=${values.account_id} onChange=${(v) => patch({ account_id: v })} /><//>
    </div><${FormError} error=${error} /><//>`;
}
