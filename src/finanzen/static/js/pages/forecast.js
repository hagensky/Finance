import { api } from "../api.js";
import { ChartCard, LineChart } from "../charts.js";
import { AccountFilter, Field, Icon, MoneyInput, Notice, PageHead, Segmented, Spinner, Stat, confirmAction, toast, useStore } from "../components.js";
import { addDays, count, dateDe, eur0, html, link, monthEnd, monthLong, monthStart, percent, query, replaceRoute, signed, today, useApi, useDebounced, useState } from "../util.js";
import { ContractForm } from "./contracts.js";
import { Seasonal } from "./seasonal.js";

const HISTORY_MONTHS = 3;
const VIEWS = [["", "Alltagskonten"], ["total", "Gesamtvermögen"]];
const RARE = ["quarterly", "halfyearly", "yearly", "once"];
const total = (months, key) => months.reduce((sum, m) => sum + m[key], 0);

export function Forecast({ params }) {
  const months = Number(params.months || 6);
  const view = params.view === "total" ? "total" : "";
  const accounts = view ? "" : params.accounts || "";
  const { accounts: allAccounts } = useStore();
  const [variable, setVariable] = useState(0);
  const [growth, setGrowth] = useState(0);
  const [extra, setExtra] = useState(Number.parseInt(params.extra, 10) || null); // etwa vom Sparpotenzial aus
  const [planning, setPlanning] = useState(null);
  const scenario = useDebounced(`${variable}|${extra ?? 0}|${Math.round(growth * 10)}`, 200).split("|");
  const set = (changes) => replaceRoute("forecast", { months, accounts, view, ...changes });
  const filter = { months, accounts, wealth: view ? "true" : "" };
  const { data, error, loading, reload } = useApi(`/forecast${query({ ...filter, variable: scenario[0], extra: scenario[1], growth: scenario[2] })}`);
  const hasDepot = data?.depot_cents != null;
  const changed = scenario.some((v, i) => Number(v) !== 0 && (i < 2 || hasDepot));
  const { data: base } = useApi(changed ? `/forecast${query(filter)}` : null);
  const start = monthStart(today(), -HISTORY_MONTHS);
  const { data: past } = useApi(data?.accounts.length ? `/reports/balance${query({ from: start, to: today(), accounts: data.accounts.join(",") })}` : null);
  const { data: settings } = useApi("/settings");
  if (error && !data) return html`<${Notice} kind="error">${error}<//>`;
  if (!data) return html`<${Spinner} />`;
  const viewSwitch = html`<${Segmented} label="Ansicht" value=${view} onChange=${(v) => set({ view: v, accounts: "" })} options=${VIEWS} />`;
  if (!data.points.length) return html`<${PageHead} title="Forecast" /><div class="filters">${viewSwitch}</div><section class="card"><p class="empty">Hier fehlt noch ein Konto. Unter <a href=${link("konten")}>Konten</a> legst du fest, welche deine Alltagskonten sind und welche zum Vermögen zählen.</p></section>`;

  const limit = settings?.low_balance_cents ?? 0;
  const history = (past?.points || []).map((p) => ({ date: p.date, value: p.balance_cents }));
  const future = data.points.map((p) => ({ date: p.date, value: p.balance_cents }));
  const dates = [...history.filter((p) => p.date < future[0].date), ...future].map((p) => p.date);
  const { wealth } = data;
  const end = data.points[data.points.length - 1].date;
  const below = !wealth && data.points.find((p) => p.balance_cents < limit);
  const atRisk = !wealth && !below && data.points.find((p) => p.low_cents < limit);
  const net = data.months.filter((m) => !m.partial);
  // Verglichen wird Monatsende mit Monatsende. Heute steht das Gehalt vielleicht noch aus, dann sähe jeder Verlauf nach oben aus.
  const running = data.months.find((m) => m.partial);
  const from = running ? { label: `Ende ${monthLong(running.month)}`, cents: running.end_balance_cents } : { label: "heute", cents: data.start_balance_cents };
  const change = data.end_balance_cents - from.cents;
  const average = net.length ? net.reduce((s, m) => s + m.net_cents, 0) / net.length : 0;
  const eventsOn = new Map();
  data.events.filter((e) => !wealth || e.kind !== "transfer").forEach((e) => eventsOn.set(e.date, [...(eventsOn.get(e.date) || []), e]));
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

  const named = (inside) => allAccounts.filter((a) => !a.archived && data.accounts.includes(a.id) === inside).map((a) => a.name).join(", ");
  const columns = [["Regelmäßig ein", "income_cents"], ["Regelmäßig aus", "fixed_cents"], ["Variabel", "variable_cents"], ...(seasonal ? [["Saisonal", "seasonal_cents"]] : []),
    ["Geplant", "planned_cents"], ...(wealth ? [["Tilgung", "principal_cents"], ...(total(data.months, "growth_cents") ? [["Kursgewinne", "growth_cents"]] : [])] : [["Sparen", "saving_cents"]])];

  return html`<${PageHead} title="Forecast" text=${wealth ? "Wie sich dein ganzes Vermögen entwickelt, wenn es so weitergeht wie bisher." : "Wie sich das Geld für den Alltag entwickelt, wenn es so weitergeht wie bisher."}>
      <button class="primary" onClick=${() => setPlanning({})}><${Icon} name="plus" />Zahlung einplanen</button><//>
    <div class="filters">
      ${viewSwitch}
      <${Segmented} label="Zeitraum" value=${months} onChange=${(m) => set({ months: m })} options=${[[3, "3 Monate"], [6, "6 Monate"], [12, "12 Monate"], [24, "24 Monate"]]} />
      ${!view && html`<${AccountFilter} value=${accounts} onChange=${(v) => set({ accounts: v })} />`}
    </div>
    ${!accounts && html`<p class="muted"><strong>Zählt:</strong> ${named(true)}. ${named(false) && html`<strong>Zählt nicht:</strong> ${named(false)}. `}<a href=${link("konten")}>Ändern</a></p>`}
    ${below ? html`<${Notice} kind="warning">Voraussichtlich ab dem <strong>${dateDe(below.date)}</strong> liegt der Kontostand unter ${eur0(limit)}. Tiefster Stand: ${eur0(data.lowest.balance_cents)} am ${dateDe(data.lowest.date)}.<//>`
      : atRisk && html`<${Notice}>Bei ungünstigem Verlauf könnte der Kontostand ab dem ${dateDe(atRisk.date)} unter ${eur0(limit)} fallen.<//>`}
    <div class=${`stats ${loading ? "busy" : ""}`}>
      <${Stat} label=${wealth ? "Vermögen heute" : accounts ? "Heute auf den gewählten Konten" : "Heute auf den Alltagskonten"} term=${wealth || accounts ? null : "alltagskonten"} value=${eur0(data.start_balance_cents)} hint=${running && `${from.label} voraussichtlich ${eur0(from.cents)}`} />
      <${Stat} label=${`Am ${dateDe(end)}`} value=${eur0(data.end_balance_cents)}
        hint=${changed && base ? `${signed(data.end_balance_cents - base.end_balance_cents, eur0)} durch deine Annahmen` : `${signed(change, eur0)} gegenüber ${from.label}`} />
      <${Stat} label="Tiefster Stand" value=${eur0(data.lowest.balance_cents)} hint=${data.lowest.date === today() ? "heute" : `am ${dateDe(data.lowest.date)}`} />
      <${Stat} label="Durchschnitt pro Monat" value=${signed(average, eur0)} hint=${wealth ? "volle Monate" : "volle Monate, nach Sparen"} />
    </div>
    <p class="lead" role="status">${story(data, net, change, `${running ? `Von ${from.label} bis` : "Bis"} Ende ${monthLong(end)}`, Boolean(accounts))}</p>
    <${ChartCard} title=${wealth ? "Gesamtvermögen" : accounts ? "Geld auf den gewählten Konten" : "Geld auf deinen Alltagskonten"} term="bandbreite" loading=${loading}
        subtitle=${`Die helle Fläche enthält den Verlauf in etwa 8 von 10 Fällen.${wealth && hasDepot ? " Schwankende Kurse sind darin nicht berücksichtigt." : ""}`}
        legend=${[{ label: "Bisher", color: "var(--series-1)", shape: "line" }, { label: "Forecast", color: "var(--series-1)", shape: "dashed" }, ...(series[2] ? [{ label: "Ohne Annahmen", color: "var(--muted-series)", shape: "line" }] : []), { label: "Bandbreite", color: "var(--series-1)", shape: "band" }]}
        table=${{ head: ["Datum", "Erwartet", "Ungünstig", "Günstig"], rows: data.points.filter((p, i, all) => i === 0 || all[i + 1]?.date.slice(0, 7) !== p.date.slice(0, 7)).map((p) => [dateDe(p.date), eur0(p.balance_cents), eur0(p.low_cents), eur0(p.high_cents)]) }}>
      <${LineChart} dates=${dates} series=${series} height=${330} label=${wealth ? "Verlauf des Gesamtvermögens" : "Verlauf des Geldes auf den Konten"} bandLabel="Bandbreite" fromZero=${data.lowest.low_cents < 100000}
        band=${data.points.map((p) => ({ date: p.date, low: p.low_cents, high: p.high_cents }))} marker=${{ date: today(), label: "Heute" }}
        reference=${limit > 0 && !wealth ? { value: limit, label: "Warnschwelle" } : null}
        note=${(d) => eventsOn.has(d) && eventsOn.get(d).slice(0, 4).map((e) => html`<div key=${e.name}>${e.name} ${signed(e.amount_cents, eur0)}</div>`)} />
    <//>
    <div class="grid"><${Calculation} full=${net} wealth=${wealth} change=${change} /><${Comparison} data=${data} full=${net} /></div>
    <section class="card" data-tour="was-waere-wenn"><header class="card-head"><div><h2>Was wäre, wenn …</h2><p>Annahmen durchspielen. Sie werden nicht gespeichert.</p></div></header>
      <div class="scenario">
        <${Field} label=${`Variable Ausgaben: ${variable > 0 ? "+" : ""}${String(variable).replace("-", "\u2212")} %`} hint=${`${eur0(data.baseline.scenario_expense_cents)} statt ${eur0(data.baseline.expense_cents)} im Monat`}>
          <input type="range" min="-50" max="50" step="5" value=${variable} onInput=${(e) => setVariable(Number(e.target.value))} /><//>
        <${GrowthField} value=${growth} onChange=${setGrowth} depot=${data.depot_cents} gain=${total(net, "growth_cents")} end=${end} onShowTotal=${allAccounts.some((a) => a.type === "depot" && a.include_in_total && !a.archived) && (() => set({ view: "total", accounts: "" }))} />
        <${Field} label="Zusätzlich pro Monat" hint="Einnahme positiv, Ausgabe mit Minus"><${MoneyInput} value=${extra} onChange=${setExtra} /><//>
        <button style="margin-top:22px" disabled=${!variable && !extra && !growth} onClick=${() => { setVariable(0); setExtra(null); setGrowth(0); }}>Zurücksetzen</button>
      </div></section>
    <div class="grid">
      <section class="card span-12" aria-busy=${loading}><header class="card-head"><h2>Monat für Monat</h2></header>
        <div class="table-scroll"><table><thead><tr><th>Monat</th>${columns.map(([name]) => html`<th class="num" key=${name}>${name}</th>`)}<th class="num">Saldo</th><th class="num">Monatsende</th></tr></thead>
          <tbody>${data.months.map((m) => html`<tr key=${m.month}><td>${monthLong(m.month)}${m.partial && html`<span class="hint">ab morgen</span>`}</td>
            ${columns.map(([, key]) => m[key]).map((v, i) => html`<td class=${`num ${v ? "" : "muted"}`} key=${i}>${v ? eur0(v) : "–"}</td>`)}
            <td class=${`num ${m.net_cents > 0 ? "positive" : ""}`}>${signed(m.net_cents, eur0)}</td><td class="num"><strong>${eur0(m.end_balance_cents)}</strong></td></tr>`)}</tbody></table></div></section>
      <section class="card span-6"><header class="card-head"><div><h2>Geplante Zahlungen</h2><p>Einmaliges wie Urlaub, Reparatur oder Bonus.</p></div></header>
          ${planned.length ? html`<ul class="simple-list">${planned.map((e) => html`<li key=${e.recurring_id}><time>${dateDe(e.date)}</time><span class="grow">${e.name}</span><span class="num">${signed(e.amount_cents)}</span>
            <button class="quiet icon-only" aria-label=${`${e.name} löschen`} onClick=${() => remove(e)}><${Icon} name="close" /></button></li>`)}</ul>` : html`<p class="empty">${data.paid.length ? "Nichts mehr offen." : "Noch nichts eingeplant."}</p>`}
          ${data.paid.length > 0 && html`<p class="hint">Schon gebucht: ${data.paid.map((p, i) => html`<span key=${p.id}>${i ? ", " : ""}<a href=${link("umsaetze", { recurring_id: p.id, period: "all" })}>${p.name}</a> am ${dateDe(p.date)}</span>`)}</p>`}</section>
      <${Basis} base=${data.baseline} events=${data.events} />
      <${Seasonal} onChanged=${reload} />
    </div>
    ${planning && html`<${ContractForm} once onClose=${() => setPlanning(null)} onSaved=${reload} />`}`;
}

/** Der Verlauf in ein, zwei Sätzen. Vor allem: Weniger Geld auf den Alltagskonten heißt nicht, dass jemand ärmer wird. */
function story(data, full, change, period, chosen) {
  const surplus = total(full, "surplus_cents"), saving = total(full, "saving_cents"), growth = total(full, "growth_cents");
  const amount = (cents) => html`<strong>${eur0(Math.abs(cents))}</strong>`;
  const small = (cents) => Math.abs(cents) < 100;
  const what = data.wealth ? "dein Vermögen" : `das Geld auf ${chosen ? "den gewählten Konten" : "deinen Alltagskonten"}`;
  const first = small(change) ? html`${period} bleibt ${what} etwa gleich.` : html`${period} ${change < 0 ? "sinkt" : "steigt"} ${what} um ${amount(change)}.`;
  if (data.wealth) {
    return html`${first}${" "}${!small(growth) ? (growth > 0 ? html`Darin stecken ${amount(growth)} angenommene Kursgewinne.` : html`Angenommene Kursverluste von ${amount(growth)} sind schon abgezogen.`)
      : data.depot_cents != null ? "Gespartes zählt mit, Kursgewinne nicht." : "Gespartes zählt mit."}`;
  }
  if (small(saving)) return change <= -100 ? html`${first}${" "}Du gibst mehr aus, als du einnimmst.` : first;
  if (saving > 0) return html`${first}${" "}Dabei kommen ${amount(saving)} von anderen Konten dazu.`;
  if (change > -100) return html`${first}${" "}Zusätzlich legst du ${amount(saving)} zurück.`;
  return surplus >= 0
    ? html`${first}${" "}Das liegt am Sparen: Du legst ${amount(saving)} zurück, und die gehören dir weiterhin. Ohne das Sparen bliebe ein Überschuss von ${amount(surplus)}.`
    : html`${first}${" "}Davon legst du ${amount(saving)} zurück, und die gehören dir weiterhin. Nur ${amount(surplus)} gibst du mehr aus, als du einnimmst.`;
}

/** Von den Einnahmen bis zur Veränderung, über alle vollen Monate. */
function Calculation({ full, wealth, change }) {
  const sum = (...keys) => keys.reduce((all, key) => all + total(full, key), 0);
  const surplus = sum("surplus_cents");
  const line = ([name, value, strong]) => html`<li key=${name}>${strong ? html`<strong class="grow">${name}</strong><strong class="num">${signed(value, eur0)}</strong>` : html`<span class="grow">${name}</span><span class="num">${signed(value, eur0)}</span>`}</li>`;
  return html`<section class="card span-6"><header class="card-head"><div><h2>So kommt die Veränderung zustande</h2><p>${full.length > 1 ? `${monthLong(full[0].month)} bis ${monthLong(full[full.length - 1].month)}, ${full.length} volle Monate` : monthLong(full[0].month)}</p></div></header>
    <ul class="simple-list calculation">${[
      ["Regelmäßige Einnahmen", sum("income_cents")], ["Regelmäßige Ausgaben", sum("fixed_cents")], ["Variable Ausgaben", sum("variable_cents")],
      ["Saisonales und Einmaliges", sum("seasonal_cents", "planned_cents")],
    ].filter(([, value]) => Math.round(value / 100)).map(line)}
      ${line([surplus < 0 ? "Fehlbetrag" : "Überschuss", surplus, true])}
      ${(wealth ? [["Getilgte Schulden", sum("principal_cents")], ["Angenommene Kursgewinne", sum("growth_cents")]] : [["Sparen und Umbuchungen", sum("saving_cents")]])
        .filter(([, value]) => Math.round(value / 100)).map(line)}
      ${line([wealth ? "Veränderung des Vermögens" : "Veränderung auf den Konten", change, true])}</ul>
    ${!wealth && sum("saving_cents") <= -100 && html`<p class="hint">Gespartes ist keine Ausgabe. Es liegt danach auf einem anderen Konto und zählt weiter zu deinem Vermögen.</p>`}</section>`;
}

/** Warum der Forecast anders aussieht als die letzten Monate. */
function Comparison({ data, full }) {
  const { months } = data.baseline;
  const { data: past } = useApi(months.length ? `/reports/summary${query({ from: `${months[0]}-01`, to: monthEnd(`${months[months.length - 1]}-01`), accounts: data.accounts.join(",") })}` : null);
  const special = [
    ...data.events.filter((e) => RARE.includes(e.interval) && e.kind !== "transfer"),
    ...data.seasonal.map((s) => ({ ...s, date: s.date || `${s.month}-01`, name: s.amount_cents > 0 ? `${s.name} (zusätzlich)` : s.name })),
  ].filter((e) => full.length && e.date.slice(0, 7) >= full[0].month).sort((a, b) => Math.abs(b.amount_cents) - Math.abs(a.amount_cents));
  const shown = special.slice(0, 6).sort((a, b) => a.date.localeCompare(b.date));
  return html`<section class="card span-6 stack" style="gap:14px"><div><h2>Im Vergleich zu bisher</h2>
      ${past && full.length > 0 ? html`<ul class="simple-list"><li><span class="grow">Überschuss im Monat, letzte ${count(months.length, "voller Monat", "volle Monate")}</span><span class="num">${signed(past.totals.net_cents / months.length, eur0)}</span></li>
        <li><span class="grow">Überschuss im Monat im Forecast</span><span class="num">${signed(total(full, "surplus_cents") / full.length, eur0)}</span></li></ul>`
        : html`<p class="muted">Ein Vergleich ist möglich, sobald ein voller Monat an Umsätzen da ist.</p>`}</div>
    ${shown.length > 0 && html`<div><h3>Was nicht jeden Monat anfällt</h3>
      <ul class="simple-list">${shown.map((e, i) => html`<li key=${i}><time class="month">${monthLong(e.date)}</time><span class="grow">${e.name}</span><span class="num">${signed(e.amount_cents, eur0)}</span></li>`)}</ul>
      ${special.length > shown.length && html`<p class="hint">und ${count(special.length - shown.length, "kleinerer Posten", "kleinere Posten")}</p>`}</div>`}</section>`;
}

/** Angenommene Wertentwicklung. Sie wirkt nur, wenn ein Depot mitzählt. */
function GrowthField({ value, onChange, depot, gain, end, onShowTotal }) {
  const usable = depot != null;
  const hint = usable ? `Depot heute ${eur0(depot)}, bis ${dateDe(end)} ${Math.round(gain / 100) ? signed(gain, eur0) : "ohne Kursgewinne"}`
    : onShowTotal ? html`Dein Depot gehört nicht zu diesen Konten. <button type="button" class="link" onClick=${onShowTotal}>Gesamtvermögen zeigen</button>`
      : html`Dafür braucht es ein Depot unter <a href=${link("konten")}>Konten</a>.`;
  return html`<${Field} label=${`Wertentwicklung im Jahr: ${value > 0 ? "+" : ""}${percent(value / 100, 1)}`} hint=${hint}>
    <input type="range" min="-20" max="20" step="0.5" value=${value} disabled=${!usable} onInput=${(e) => onChange(Number(e.target.value))} /><//>`;
}

function Basis({ base, events }) {
  const shown = base.categories.slice(0, 6);
  const others = base.expense_cents - shown.reduce((sum, c) => sum + c.typical_cents, 0);
  const next = events.filter((e) => e.date <= addDays(today(), 31));
  return html`<section class="card span-6 stack" style="gap:12px"><h2>Grundlage: dein typischer Monat</h2>
    <p class="muted">Verträge, Gehalt und geplante Zahlungen stehen an ihrem erwarteten Termin (${count(next.length, "Buchung", "Buchungen")} in den nächsten 31 Tagen). Alles andere fließt als typischer Monat ein, gleichmäßig verteilt.</p>
    ${base.months.length ? html`<p class="muted">Grundlage sind ${count(base.months.length, "voller Monat", "volle Monate")} ohne Ausreißer nach oben und unten.</p>
      <ul class="simple-list">${shown.map((c) => html`<li key=${c.category_id}><span class="grow">${c.name}</span><span class="num">${eur0(c.typical_cents)}</span></li>`)}
        ${others < 0 && html`<li><span class="grow">Übrige Kategorien</span><span class="num">${eur0(others)}</span></li>`}
        ${base.income_cents > 0 && html`<li><span class="grow">Unregelmäßige Einnahmen</span><span class="num positive">${signed(base.income_cents, eur0)}</span></li>`}
        <li><strong class="grow">Variable Ausgaben im Monat</strong><strong class="num">${eur0(base.expense_cents)}</strong></li></ul>`
    : html`<${Notice}>Es fehlt noch ein voller Monat an Umsätzen. Bis dahin zählen nur feste Termine.<//>`}</section>`;
}
