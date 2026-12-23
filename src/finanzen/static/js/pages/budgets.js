import { api } from "../api.js";
import { CategorySelect, Field, FormError, Icon, Modal, MoneyInput, Notice, PageHead, Spinner, toast, useStore } from "../components.js";
import { eur0, html, monthEnd, monthName, monthStart, query, today, useApi, useForm, useState, useSubmit } from "../util.js";
import { BudgetLine } from "./dashboard.js";

export function Budgets() {
  const { data, error, reload } = useApi("/budgets");
  const now = today();
  const { data: past } = useApi(`/reports/summary${query({ from: monthStart(now, -3), to: monthEnd(now, -1) })}`);
  const [editing, setEditing] = useState(null);
  if (error) return html`<${Notice} kind="error">${error}<//>`;
  if (!data) return html`<${Spinner} />`;
  const total = data.reduce((s, b) => ({ spent: s.spent + b.spent_cents, limit: s.limit + b.amount_cents }), { spent: 0, limit: 0 });
  const averages = new Map((past?.expense_categories || []).flatMap((c) => [c, ...c.children]).map((c) => [c.category_id, Math.round(c.amount_cents / 3)]));
  const taken = new Set(data.map((b) => b.category_id));
  const ideas = (past?.expense_categories || []).filter((c) => c.category_id && !taken.has(c.category_id)).slice(0, 5);
  return html`<${PageHead} title="Budgets" text="Monatliche Obergrenzen je Kategorie. Eine Hauptkategorie schließt ihre Unterkategorien ein.">
      <button class="primary" onClick=${() => setEditing({})}><${Icon} name="plus" />Budget festlegen</button><//>
    <section class="card"><header class="card-head"><div><h2>${monthName(now)}</h2>${data.length > 0 && html`<p>${eur0(total.spent)} von ${eur0(total.limit)} ausgegeben. Der Strich zeigt, wie weit der Monat ist.</p>`}</div></header>
      ${data.length ? html`<div class="budget-grid">${data.map((b) => html`<div key=${b.category_id}><${BudgetLine} budget=${b} />
          <div class="row spread"><span class="hint">Zuletzt Ø ${eur0(b.average_cents)} im Monat</span><button class="quiet small" onClick=${() => setEditing(b)}>Ändern</button></div></div>`)}</div>`
        : html`<p class="empty">Noch keine Budgets festgelegt.</p>`}</section>
    ${ideas.length > 0 && html`<section class="card"><header class="card-head"><div><h2>Größte Kategorien ohne Budget</h2><p>Durchschnitt der letzten drei vollen Monate.</p></div></header>
      <ul class="simple-list">${ideas.map((c) => html`<li key=${c.category_id}><span class="grow">${c.name}</span><span class="num">${eur0(averages.get(c.category_id))}</span>
        <button class="small" onClick=${() => setEditing({ category_id: c.category_id, amount_cents: Math.ceil(averages.get(c.category_id) / 1000) * 1000 })}>Budget festlegen</button></li>`)}</ul></section>`}
    ${editing && html`<${BudgetForm} budget=${editing} exists=${taken.has(editing.category_id)} averages=${averages} onClose=${() => setEditing(null)} onSaved=${reload} />`}`;
}

function BudgetForm({ budget, exists, averages, onClose, onSaved }) {
  const { categories } = useStore();
  const { values, patch } = useForm({ category_id: budget.category_id ?? "", amount_cents: budget.amount_cents ?? null });
  const { busy, error, submit } = useSubmit(async () => {
    if (!values.category_id) throw new Error("Bitte eine Kategorie wählen.");
    if (!values.amount_cents || values.amount_cents < 0) throw new Error("Bitte einen Betrag über null eingeben.");
    await api(`/budgets/${values.category_id}`, { method: "PUT", body: { amount_cents: values.amount_cents } });
    await onSaved();
    onClose();
  });
  const average = averages.get(Number(values.category_id));
  const remove = () => api(`/budgets/${budget.category_id}`, { method: "DELETE" }).then(async () => { await onSaved(); onClose(); toast("Budget entfernt."); }, (e) => toast(e.message, { kind: "error" }));
  return html`<${Modal} title=${exists ? categories.find((c) => c.id === budget.category_id)?.name : "Budget festlegen"} onClose=${onClose} onSubmit=${submit} footer=${html`
      ${exists && html`<button type="button" class="quiet left" onClick=${remove}>Entfernen</button>`}
      <button type="button" onClick=${onClose}>Abbrechen</button><button class="primary" disabled=${busy}>Speichern</button>`}>
    ${!exists && html`<${Field} label="Kategorie"><${CategorySelect} kinds=${["expense"]} empty="Bitte wählen" value=${values.category_id} onChange=${(v) => patch({ category_id: v })} /><//>`}
    <${Field} label="Betrag pro Monat" hint=${average != null && `Zuletzt durchschnittlich ${eur0(average)} im Monat`}><${MoneyInput} autofocus value=${values.amount_cents} onChange=${(v) => patch({ amount_cents: v })} /><//>
    <${FormError} error=${error} /><//>`;
}
