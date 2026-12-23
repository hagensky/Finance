import { api } from "../api.js";
import { BarList, ChartCard, EXPENSE } from "../charts.js";
import { AccountFilter, Field, FormError, Modal, Notice, PeriodFilter, Spinner, confirmAction, resolvePeriod, toast, useStore } from "../components.js";
import { count, dateDe, eur, eur0, go, html, link, query, replaceRoute, signed, useApi, useForm, useState, useSubmit } from "../util.js";

export function TagReport({ params }) {
  const { tags, reload: reloadStore } = useStore();
  const [renaming, setRenaming] = useState(null);
  const period = { period: params.period || "12m", from: params.from || "", to: params.to || "" };
  const accounts = params.accounts || "";
  const set = (changes) => replaceRoute("auswertung", { ansicht: "schlagwoerter", ...period, accounts, ...changes });
  const range = resolvePeriod(period);
  const { data, error, loading, reload } = useApi(range && `/reports/tags${query({ from: range[0], to: range[1], accounts })}`);
  const refresh = () => Promise.all([reload(), reloadStore()]);
  if (!tags.length) {
    return html`<section class="card"><p class="empty">Noch keine Schlagwörter. Öffne unter <a href=${link("umsaetze")}>Umsätze</a> einen Umsatz und trage dort eines ein, zum Beispiel „Urlaub 2026“ oder „Umzug“.
      Für viele Umsätze auf einmal kannst du sie in der Liste ankreuzen, und Regeln vergeben Schlagwörter von selbst.</p></section>`;
  }
  const remove = async (tag) => {
    if (!(await confirmAction({ title: "Schlagwort löschen?", text: `„${tag.name}“ wird von ${count(tag.transaction_count, "Umsatz", "Umsätzen")} und aus allen Regeln entfernt. Die Umsätze selbst bleiben erhalten.`, confirm: "Löschen" }))) return;
    await api(`/tags/${tag.id}`, { method: "DELETE" }).then(refresh, (e) => toast(e.message, { kind: "error" }));
  };
  const show = (tag_id) => go("umsaetze", { tag: tag_id, period: "custom", from: range[0], to: range[1], accounts });
  const spent = (data || []).filter((t) => t.expense_cents > 0).sort((a, b) => b.expense_cents - a.expense_cents);
  return html`<div class="filters"><${PeriodFilter} value=${period} onChange=${set} /><${AccountFilter} value=${accounts} onChange=${(v) => set({ accounts: v })} /></div>
    ${error && html`<${Notice} kind="error">${error}<//>`}
    ${!data ? !error && html`<${Spinner} />` : html`<${ChartCard} title="Ausgaben je Schlagwort" loading=${loading} subtitle="Umsätze mit mehreren Schlagwörtern zählen bei jedem davon."
        table=${{ head: ["Schlagwort", "Ausgaben", "Einnahmen", "Saldo", "Umsätze"], rows: data.map((t) => [t.name, eur(t.expense_cents), eur(t.income_cents), signed(t.net_cents), t.count]) }}>
      <${BarList} color=${EXPENSE} limit=${12} onSelect=${(item) => show(item.tag)} items=${spent.map((t) => ({ key: t.tag_id, tag: t.tag_id, label: t.name, value: t.expense_cents,
        detail: `${count(t.count, "Umsatz", "Umsätze")} von ${dateDe(t.first)} bis ${dateDe(t.last)}`, children: t.categories.map((c) => ({ key: `${t.tag_id}-${c.category_id}`, tag: t.tag_id, label: c.name, value: c.amount_cents })) }))} />
    <//>`}
    <section class="card"><header class="card-head"><h2>Alle Schlagwörter</h2></header><div class="table-scroll"><table>
      <thead><tr><th>Schlagwort</th><th>Umsätze insgesamt</th><th>Im gewählten Zeitraum</th><th class="num">Saldo</th><th></th></tr></thead>
      <tbody>${tags.map((tag) => {
        const found = data?.find((t) => t.tag_id === tag.id);
        return html`<tr key=${tag.id}><td><a class="tx-name" href=${link("umsaetze", { tag: tag.id, period: "all" })}>${tag.name}</a></td><td>${tag.transaction_count}</td>
          <td class="muted">${found ? `${dateDe(found.first)} bis ${dateDe(found.last)}` : "–"}</td><td class="num">${found ? signed(found.net_cents, eur0) : "–"}</td>
          <td class="actions-cell"><button class="quiet small" onClick=${() => setRenaming(tag)}>Umbenennen</button><button class="quiet small" onClick=${() => remove(tag)}>Löschen</button></td></tr>`;
      })}</tbody></table></div></section>
    ${renaming && html`<${RenameForm} tag=${renaming} onClose=${() => setRenaming(null)} onSaved=${refresh} />`}`;
}

function RenameForm({ tag, onClose, onSaved }) {
  const { values, field } = useForm({ name: tag.name });
  const { busy, error, submit } = useSubmit(async () => {
    await api(`/tags/${tag.id}`, { method: "PATCH", body: values });
    await onSaved();
    onClose();
  });
  return html`<${Modal} title="Schlagwort umbenennen" onClose=${onClose} onSubmit=${submit} footer=${html`<button type="button" onClick=${onClose}>Abbrechen</button><button class="primary" disabled=${busy}>Speichern</button>`}>
    <${Field} label="Name"><input required maxlength="60" autofocus ...${field("name")} /><//><${FormError} error=${error} /><//>`;
}
