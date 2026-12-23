import { api } from "../api.js";
import { ChartCard, LineChart } from "../charts.js";
import { AccountFilter, Field, Icon, MoneyInput, Notice, PageHead, Segmented, Spinner, Stat, confirmAction, toast } from "../components.js";
import { addDays, count, dateDe, eur0, html, monthLong, monthStart, query, replaceRoute, signed, today, useApi, useDebounced, useState } from "../util.js";
import { ContractForm } from "./contracts.js";
import { Seasonal } from "./seasonal.js";

const HISTORY_MONTHS = 3;

export function Forecast({ params }) {
  const months = Number(params.months || 6);
  const accounts = params.accounts || "";
  const [variable, setVariable] = useState(0);
  const [extra, setExtra] = useState(null);
  const [planning, setPlanning] = useState(null);
  const scenario = useDebounced(`${variable}|${extra ?? 0}`, 200).split("|");
  const set = (changes) => replaceRoute("forecast", { months, accounts, ...changes });
  const { data, error, loading, reload } = useApi(`/forecast${query({ months, accounts, variable: scenario[0], extra: scenario[1] })}`);
  const changed = scenario.some((v) => Number(v) !== 0);
  const { data: base } = useApi(changed ? `/forecast${query({ months, accounts })}` : null);
  const start = monthStart(today(), -HISTORY_MONTHS);
  const { data: past } = useApi(data?.accounts.length ? `/reports/balance${query({ from: start, to: today(), accounts: data.accounts.join(",") })}` : null);
  const { data: settings } = useApi("/settings");
  if (error && !data) return html`<${Notice} kind="error">${error}<//>`;
  if (!data) return html`<${Spinner} />`;
  if (!data.points.length) return html`<${PageHead} title="Forecast" /><section class="card"><p class="empty">Für einen Forecast braucht es mindestens ein Konto, das in den Forecast einbezogen ist.</p></section>`;

  const limit = settings?.low_balance_cents ?? 0;
  const history = (past?.points || []).map((p) => ({ date: p.date, value: p.balance_cents }));
  const future = data.points.map((p) => ({ date: p.date, value: p.balance_cents }));
  const dates = [...history.filter((p) => p.date < future[0].date), ...future].map((p) => p.date);
  const below = data.points.find((p) => p.balance_cents < limit);
  const atRisk = !below && data.points.find((p) => p.low_cents < limit);
  const net = data.months.filter((m) => !m.partial);
  const average = net.length ? net.reduce((s, m) => s + m.net_cents, 0) / net.length : 0;
  const eventsOn = new Map();
  data.events.forEach((e) => eventsOn.set(e.date, [...(eventsOn.get(e.date) || []), e]));
  const seasonal = data.seasonal.length > 0;
  const planned = data.events.filter((e) => e.planned && e.recurring_id);
  const series = [
    { label: "Bisher", color: "var(--series-1)", points: history },
    { label: "Forecast", color: "var(--series-1)", points: future, dashed: true },
    ...(changed && base && base.points.length === data.points.length ? [{ label: "Ohne Annahmen", color: "var(--muted-series)", points: base.points.map((p) => ({ date: p.date, value: p.balance_cents })) }] : []),
  ];
  const remove = async (event) => {
    if (!(await confirmAction({ title: "Geplante Zahlung löschen?", text: `„${event.name}“ am ${dateDe(event.date)} wird aus dem Forecast entfernt.`, confirm: "Löschen" }))) return;
    await api(`/recurring/${event.recurring_id}`, { method: "DELETE" }).then(reload, (e) => toast(e.message, { kind: "error" }));
  };

  return html`<${PageHead} title="Forecast" text="Wie sich das verfügbare Geld entwickelt, wenn es so weitergeht wie bisher.">
      <button class="primary" onClick=${() => setPlanning({})}><${Icon} name="plus" />Zahlung einplanen</button><//>
    <div class="filters">
      <${Segmented} label="Zeitraum" value=${months} onChange=${(m) => set({ months: m })} options=${[[3, "3 Monate"], [6, "6 Monate"], [12, "12 Monate"], [24, "24 Monate"]]} />
      <${AccountFilter} value=${accounts} onChange=${(v) => set({ accounts: v })} />
      ${!accounts && html`<span class="muted">Einbezogen: ${count(data.accounts.length, "verfügbares Konto", "verfügbare Konten")}</span>`}
    </div>
    ${below ? html`<${Notice} kind="warning">Voraussichtlich ab dem <strong>${dateDe(below.date)}</strong> liegt der Kontostand unter ${eur0(limit)}. Tiefster Stand: ${eur0(data.lowest.balance_cents)} am ${dateDe(data.lowest.date)}.<//>`
      : atRisk && html`<${Notice}>Bei ungünstigem Verlauf könnte der Kontostand ab dem ${dateDe(atRisk.date)} unter ${eur0(limit)} fallen.<//>`}
    <div class=${`stats ${loading ? "busy" : ""}`}>
      <${Stat} label="Heute verfügbar" value=${eur0(data.start_balance_cents)} />
      <${Stat} label=${`Am ${dateDe(data.points[data.points.length - 1].date)}`} value=${eur0(data.end_balance_cents)}
        hint=${changed && base ? `${signed(data.end_balance_cents - base.end_balance_cents, eur0)} durch deine Annahmen` : `${signed(data.end_balance_cents - data.start_balance_cents, eur0)} gegenüber heute`} />
      <${Stat} label="Tiefster Stand" value=${eur0(data.lowest.balance_cents)} hint=${data.lowest.date === today() ? "heute" : `am ${dateDe(data.lowest.date)}`} />
      <${Stat} label="Durchschnitt pro Monat" value=${signed(average, eur0)} hint="volle Monate, nach Sparen" />
    </div>
    <${ChartCard} title="Verfügbares Geld" loading=${loading} subtitle="Die helle Fläche enthält den Verlauf in etwa 8 von 10 Fällen."
        legend=${[{ label: "Bisher", color: "var(--series-1)", shape: "line" }, { label: "Forecast", color: "var(--series-1)", shape: "dashed" }, ...(series[2] ? [{ label: "Ohne Annahmen", color: "var(--muted-series)", shape: "line" }] : []), { label: "Bandbreite", color: "var(--series-1)", shape: "band" }]}
        table=${{ head: ["Datum", "Erwartet", "Ungünstig", "Günstig"], rows: data.points.filter((p, i, all) => i === 0 || all[i + 1]?.date.slice(0, 7) !== p.date.slice(0, 7)).map((p) => [dateDe(p.date), eur0(p.balance_cents), eur0(p.low_cents), eur0(p.high_cents)]) }}>
      <${LineChart} dates=${dates} series=${series} height=${330} label="Verlauf des verfügbaren Geldes" bandLabel="Bandbreite" fromZero=${data.lowest.low_cents < 100000}
        band=${data.points.map((p) => ({ date: p.date, low: p.low_cents, high: p.high_cents }))} marker=${{ date: today(), label: "Heute" }}
        reference=${limit > 0 ? { value: limit, label: "Warnschwelle" } : null}
        note=${(d) => eventsOn.has(d) && eventsOn.get(d).slice(0, 4).map((e) => html`<div key=${e.name}>${e.name} ${signed(e.amount_cents, eur0)}</div>`)} />
    <//>
    <section class="card"><header class="card-head"><div><h2>Was wäre, wenn …</h2><p>Annahmen durchspielen. Sie werden nicht gespeichert.</p></div></header>
      <div class="scenario">
        <${Field} label=${`Variable Ausgaben: ${variable > 0 ? "+" : ""}${String(variable).replace("-", "\u2212")} %`} hint=${`${eur0(data.baseline.scenario_expense_cents)} statt ${eur0(data.baseline.expense_cents)} im Monat`}>
          <input type="range" min="-50" max="50" step="5" value=${variable} onInput=${(e) => setVariable(Number(e.target.value))} /><//>
        <${Field} label="Zusätzlich pro Monat" hint="Einnahme positiv, Ausgabe mit Minus"><${MoneyInput} value=${extra} onChange=${setExtra} /><//>
        <button style="margin-top:22px" disabled=${!variable && !extra} onClick=${() => { setVariable(0); setExtra(null); }}>Zurücksetzen</button>
      </div></section>
    <div class="grid">
      <section class="card span-12" aria-busy=${loading}><header class="card-head"><h2>Monat für Monat</h2></header>
        <div class="table-scroll"><table><thead><tr><th>Monat</th><th class="num">Regelmäßig ein</th><th class="num">Regelmäßig aus</th><th class="num">Variabel</th>${seasonal && html`<th class="num">Saisonal</th>`}<th class="num">Geplant</th><th class="num">Sparen</th><th class="num">Saldo</th><th class="num">Monatsende</th></tr></thead>
          <tbody>${data.months.map((m) => html`<tr key=${m.month}><td>${monthLong(m.month)}${m.partial && html`<span class="hint">ab morgen</span>`}</td>
            ${[m.income_cents, m.fixed_cents, m.variable_cents, ...(seasonal ? [m.seasonal_cents] : []), m.planned_cents, m.saving_cents].map((v, i) => html`<td class=${`num ${v ? "" : "muted"}`} key=${i}>${v ? eur0(v) : "–"}</td>`)}
            <td class=${`num ${m.net_cents > 0 ? "positive" : ""}`}>${signed(m.net_cents, eur0)}</td><td class="num"><strong>${eur0(m.end_balance_cents)}</strong></td></tr>`)}</tbody></table></div></section>
      <section class="card span-6"><header class="card-head"><div><h2>Geplante Zahlungen</h2><p>Einmaliges wie Urlaub, Reparatur oder Bonus.</p></div></header>
          ${planned.length ? html`<ul class="simple-list">${planned.map((e) => html`<li key=${e.recurring_id}><time>${dateDe(e.date)}</time><span class="grow">${e.name}</span><span class="num">${signed(e.amount_cents)}</span>
            <button class="quiet icon-only" aria-label=${`${e.name} löschen`} onClick=${() => remove(e)}><${Icon} name="close" /></button></li>`)}</ul>` : html`<p class="empty">Noch nichts eingeplant.</p>`}</section>
      <${Basis} base=${data.baseline} events=${data.events} />
      <${Seasonal} onChanged=${reload} />
    </div>
    ${planning && html`<${ContractForm} once onClose=${() => setPlanning(null)} onSaved=${reload} />`}`;
}

function Basis({ base, events }) {
  const shown = base.categories.slice(0, 6);
  const others = base.expense_cents - shown.reduce((sum, c) => sum + c.typical_cents, 0);
  const next = events.filter((e) => e.date <= addDays(today(), 31));
  return html`<section class="card span-6 stack" style="gap:12px"><h2>So kommt der Forecast zustande</h2>
    <p class="muted">Verträge, Gehalt und geplante Zahlungen stehen an ihrem erwarteten Termin (${count(next.length, "Buchung", "Buchungen")} in den nächsten 31 Tagen). Alles andere fließt als typischer Monat ein, gleichmäßig verteilt.</p>
    ${base.months.length ? html`<p class="muted">Grundlage sind ${count(base.months.length, "voller Monat", "volle Monate")} ohne Ausreißer nach oben und unten.</p>
      <ul class="simple-list">${shown.map((c) => html`<li key=${c.category_id}><span class="grow">${c.name}</span><span class="num">${eur0(c.typical_cents)}</span></li>`)}
        ${others < 0 && html`<li><span class="grow">Übrige Kategorien</span><span class="num">${eur0(others)}</span></li>`}
        ${base.income_cents > 0 && html`<li><span class="grow">Unregelmäßige Einnahmen</span><span class="num positive">${signed(base.income_cents, eur0)}</span></li>`}
        <li><strong class="grow">Variable Ausgaben im Monat</strong><strong class="num">${eur0(base.expense_cents)}</strong></li></ul>`
    : html`<${Notice}>Es fehlt noch ein voller Monat an Umsätzen. Bis dahin zählen nur feste Termine.<//>`}</section>`;
}
