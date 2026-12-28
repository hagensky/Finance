import { BarList, ChartCard, ColumnChart, EXPENSE, INCOME, LineChart, Meter } from "../charts.js";
import { api } from "../api.js";
import { AccountFilter, DemoButton, Icon, Notice, PageHead, PeriodFilter, Spinner, Stat, Term, resolvePeriod, toast, useStore } from "../components.js";
import {
  accountLink, count, dateDe, dateShort, eur, eur0, go, html, link, monthEnd, monthLong, monthName, percent, query, replaceRoute, signed,
  today, useApi, weekday,
} from "../util.js";

import { contractName } from "./contracts.js";
import { GoalLine } from "./goals.js";
import { PlanCard } from "./plan.js";
import { NewCategoryNotice } from "./review.js";
import { SavingsCard } from "./savings.js";
import { FirstSteps } from "./steps.js";

export function Dashboard({ params }) {
  const { data: board, error, reload } = useApi("/dashboard");
  const { session } = useStore();
  if (error) return html`<${Notice} kind="error">${error}<//>`;
  if (!board) return html`<${Spinner} />`;
  if (!board.accounts.length) return html`<${Welcome} session=${session} steps=${board.first_steps} reload=${reload} />`;
  return html`<${PageHead} title="Übersicht"><a class="button" href=${link("bank")}><${Icon} name="bank" />Umsätze abrufen</a><//>
    ${board.first_steps && html`<${FirstSteps} steps=${board.first_steps} reload=${reload} />`}
    <${Notices} board=${board} reload=${reload} />
    <div class="grid">
      <${PlanCard} />
      <${NetWorthCard} board=${board} />
      <${PaceCard} />
      <${UpcomingCard} items=${board.upcoming} />
      ${board.budgets.length > 0 && html`<${BudgetCard} budgets=${board.budgets} />`}
      <${GoalsCard} />
      <${SavingsCard} />
    </div>
    <${PeriodSection} params=${params} />`;
}

const Welcome = ({ session, steps, reload }) => html`<${PageHead} title="Willkommen" topic="erste-schritte" text="Noch sind keine Konten angelegt. Es gibt drei Wege, die sich beliebig kombinieren lassen." />
  <div class="grid">
    ${[
      ["bank", "bank", "DKB verbinden", "Konten und Umsätze per FinTS direkt abrufen. Dafür ist einmalig eine kostenlose Registrierungsnummer nötig."],
      ["import", "upload", "Datei importieren", "Umsatzliste der DKB als CSV hochladen, oder Dateien anderer Banken. Der schnellste Einstieg."],
      ["konten", "wallet", "Konto von Hand anlegen", "Für Bargeld, Depots, Kredite oder Konten ohne Schnittstelle."],
    ].map(([page, icon, title, text]) => html`<section class="card span-4 stack" key=${page}><h2 class="row"><${Icon} name=${icon} />${title}</h2>
      <p class="muted">${text}</p><div><a class="button primary" href=${link(page)}>${title}</a></div></section>`)}
  </div>
  ${session.demo_offered && html`<section class="card demo-offer"><div><h2>Erst einmal nur umsehen?</h2><p class="muted">In der Demo sind Konten, Umsätze und eine simulierte Bank schon eingerichtet. Deine eigenen Daten bleiben davon getrennt.</p></div><div class="row"><${DemoButton} session=${session} /><${DemoButton} session=${session} tour>Rundgang starten<//></div></section>`}
  ${steps && html`<${FirstSteps} steps=${steps} reload=${reload} />`}`;

function Notices({ board, reload }) {
  const contract = (id) => [link("vertraege", { id }), "Zum Vertrag"];
  const hide = (id, hint, date) => () => api(`/recurring/${id}/seen`, { body: { hint, date } }).then(reload, (e) => toast(e.message, { kind: "error" }));
  const items = [
    ...board.gaps.map((g) => ["warning", html`<strong>${g.account}:</strong> Zwischen ${dateDe(g.from)} und ${dateDe(g.to)} fehlen Umsätze über ${eur(g.difference_cents)}.`, link("konten"), "Konto ansehen"]),
    ...board.price_changes.map((p) => ["info", html`<strong>${p.name}</strong> ${p.to_cents > 0 ? "bringt" : "kostet"} seit ${dateDe(p.date)} ${eur(Math.abs(p.to_cents))} statt ${eur(Math.abs(p.from_cents))}.`, ...contract(p.recurring_id), hide(p.recurring_id, "price_change", p.date)]),
    ...board.cancel_reminders.map((c) => ["warning", html`<strong>${c.name}:</strong> Kündigungsfrist endet am ${dateDe(c.cancel_by)}.`, ...contract(c.recurring_id), hide(c.recurring_id, "cancel_by", c.cancel_by)]),
    ...(board.review.questions ? [["info", `${count(board.review.transactions, "neuer Umsatz lässt", "neue Umsätze lassen")} sich nicht sicher zuordnen. ${count(board.review.questions, "Frage klärt", "Fragen klären")} das.`, link("pruefen"), "Zuordnung prüfen"]] : []),
    ...(board.uncategorized_count ? [["info", `${count(board.uncategorized_count, "Umsatz hat", "Umsätze haben")} noch keine Kategorie.`, link("umsaetze", { category: "none", period: "all" }), "Zuordnen"]] : []),
    ...(board.suggested_count ? [["info", `${count(board.suggested_count, "regelmäßige Zahlung", "regelmäßige Zahlungen")} neu erkannt.`, link("vertraege"), "Prüfen"]] : []),
  ];
  return (items.length > 0 || board.new_categories.length > 0) && html`<div class="stack" style="gap:8px">${board.new_categories.map((c) => html`<${NewCategoryNotice} key=${`neu${c.id}`} entry=${c} onDone=${reload} />`)}${items.map(([kind, text, href, action, onHide], i) => html`
    <${Notice} key=${i} kind=${kind} action=${html`<a href=${href}>${action}</a>${onHide && html`<button class="quiet icon-only small" aria-label="Hinweis ausblenden" title="Ausblenden" onClick=${onHide}><${Icon} name="close" /></button>`}`}>${text}<//>`)}</div>`;
}

/** Kurzübersicht der Sparziele, nur wenn es welche gibt. */
function GoalsCard() {
  const { data } = useApi("/goals");
  if (!data?.goals.length) return null;
  return html`<section class="card span-12"><header class="card-head"><h2>Sparziele</h2><a href=${link("sparziele")}>Alle Sparziele</a></header>
    <div class="budget-grid">${data.goals.slice(0, 6).map((g) => html`<${GoalLine} key=${g.id} goal=${g} />`)}</div></section>`;
}

function NetWorthCard({ board }) {
  const change = board.total_cents - board.total_month_ago_cents;
  return html`<section class="card span-4" data-tour="vermoegen">
    <header class="card-head"><h2>Gesamtvermögen</h2><a href=${link("konten")}>Konten</a></header>
    <div class="hero">${eur0(board.total_cents)}</div>
    <p class=${`stat-delta ${change > 0 ? "good" : ""}`}>${signed(change, eur0)} in 30 Tagen</p>
    <ul class="simple-list" style="margin-top:12px">${board.accounts.map((a) => html`<li key=${a.id}>
      <a class="grow" href=${accountLink(a)}>${a.name}</a>
      <span class="num">${eur(a.balance_cents)}</span></li>`)}</ul>
  </section>`;
}

function PaceCard() {
  const { data } = useApi("/reports/pace");
  if (!data) return html`<section class="card span-4"><${Spinner} /></section>`;
  const dates = Array.from({ length: data.days }, (_, i) => `${data.month}-${String(i + 1).padStart(2, "0")}`);
  const spent = data.current[data.current.length - 1] || 0;
  const usual = data.average[data.current.length - 1];
  const series = [
    { label: "Dieser Monat", color: EXPENSE, points: data.current.map((value, i) => ({ date: dates[i], value })) },
    ...(data.average.length ? [{ label: "Schnitt der letzten 3 Monate", color: "var(--muted-series)", points: data.average.map((value, i) => ({ date: dates[i], value })) }] : []),
  ];
  const difference = usual == null ? null : spent - usual;
  return html`<${ChartCard} class="span-4" title=${`Ausgaben im ${monthName(`${data.month}-01`)}`}
      subtitle=${difference == null ? `${eur0(spent)} bis heute`
        : `${eur0(spent)} bis heute, ${eur0(Math.abs(difference))} ${difference > 0 ? "mehr" : "weniger"} als üblich`}
      legend=${series.map((s) => ({ label: s.label, color: s.color, shape: "line" }))}
      table=${{ head: ["Tag", "Dieser Monat", "Schnitt"], rows: dates.map((d, i) => [dateShort(d), data.current[i] == null ? "–" : eur0(data.current[i]), data.average[i] == null ? "–" : eur0(data.average[i])]) }}>
    <${LineChart} dates=${dates} series=${series} height=${218} axis="days" fromZero formatX=${dateShort} label="Aufgelaufene Ausgaben im Monat" />
  <//>`;
}

function UpcomingCard({ items }) {
  const total = items.filter((i) => !i.transfer).reduce((sum, i) => sum + i.amount_cents, 0);
  return html`<section class="card span-4">
    <header class="card-head"><div><h2>Nächste 14 Tage</h2>${items.length > 0 && html`<p>${signed(total, eur0)} ohne Umbuchungen<${Term} id="umbuchung" /></p>`}</div><a href=${link("forecast")}>Forecast</a></header>
    ${items.length ? html`<ul class="simple-list">${items.slice(0, 9).map((i, n) => html`<li key=${n}><time>${weekday(i.date)}</time>
      <span class="grow" title=${i.name}>${contractName(i)}</span><span class=${`num ${i.amount_cents > 0 ? "positive" : ""}`}>${signed(i.amount_cents)}</span></li>`)}</ul>
      ${items.length > 9 && html`<p class="hint">und ${items.length - 9} weitere</p>`}`
    : html`<p class="empty">Keine erwarteten Buchungen. Sobald Verträge erkannt oder angelegt sind, erscheinen sie hier.</p>`}
  </section>`;
}

export const BudgetLine = ({ budget: b }) => html`<div class="budget">
  <div class="budget-line"><a href=${link("umsaetze", { category: b.category_id, period: "month" })}>${b.name}</a><span class="num">${eur0(b.spent_cents)} <span class="muted">von ${eur0(b.amount_cents)}</span></span></div>
  <${Meter} spent=${b.spent_cents} limit=${b.amount_cents} progress=${b.month_progress} />
  <span class="hint">${b.spent_cents > b.amount_cents ? html`<span class="row" style="gap:5px;color:var(--critical-text)"><${Icon} name="warning" />${eur0(b.spent_cents - b.amount_cents)} über dem Budget</span>`
    : `${eur0(b.amount_cents - b.spent_cents)} übrig`}</span>
</div>`;

const BudgetCard = ({ budgets }) => html`<section class="card span-12">
  <header class="card-head"><div><h2>Budgets im ${monthName(today())}</h2><p>Der Strich zeigt, wie weit der Monat ist.</p></div><a href=${link("budgets")}>Bearbeiten</a></header>
  <div class="budget-grid">${budgets.map((b) => html`<${BudgetLine} key=${b.category_id} budget=${b} />`)}</div>
</section>`;

/** Vergleich mit dem Vorzeitraum als Text. */
function deltaOf(now, before, label) {
  if (!before) return null;
  const change = (now - before) / Math.abs(before);
  return { positive: change > 0, text: `${change > 0 ? "+" : ""}${percent(change)} gegenüber ${label}` };
}

function PeriodSection({ params }) {
  const { accounts: allAccounts } = useStore();
  const period = { period: params.period || "6m", from: params.from || "", to: params.to || "" };
  const accounts = params.accounts || "";
  const set = (changes) => replaceRoute("", { ...period, accounts, ...changes });
  const range = resolvePeriod(period);
  const filter = range && { from: range[0], to: range[1], accounts };
  const { data, error, loading } = useApi(range && `/reports/summary${query(filter)}`);
  const { data: worth } = useApi(range && `/reports/balance${query(filter)}`);
  const toList = (extra) => go("umsaetze", { period: "custom", ...filter, ...extra });
  return html`<div class="section-title"><h2>Einnahmen und Ausgaben</h2></div>
    <div class="filters"><${PeriodFilter} value=${period} onChange=${set} /><${AccountFilter} value=${accounts} onChange=${(v) => set({ accounts: v })} /></div>
    ${error && html`<${Notice} kind="error">${error}<//>`}
    ${data && html`<${PeriodCharts} data=${data} worth=${worth} loading=${loading} toList=${toList}
        accountName=${accounts && accounts.split(",").length === 1 ? allAccounts.find((a) => String(a.id) === accounts)?.name : null} />`}`;
}

/** Wo der Überschuss geblieben ist. Ohne diesen Satz passt er scheinbar nicht zum Forecast, der nur die Alltagskonten zeigt. */
function Whereabouts({ net, kept, pending }) {
  const saved = kept == null ? 0 : net - kept;
  const open = pending > 0 && html`Für ${monthName(today())} werden noch <strong>${eur0(pending)}</strong> Einnahmen erwartet, sie fehlen hier. `;
  if (Math.abs(saved) < 100) return open && html`<p class="lead">${open}</p>`;
  const amount = (cents) => html`<strong>${eur0(Math.abs(cents))}</strong>`;
  const change = html`${amount(kept)} ${kept < 0 ? "weniger" : "mehr"}`;
  const text = saved < 0 ? html`${amount(saved)} kamen von Spar- und anderen Konten dazu. Auf deinen Alltagskonten wurden es dadurch ${change}.`
    : net >= saved ? html`Vom Überschuss gingen ${amount(saved)} auf Spar- und andere Konten, ${amount(kept)} blieben auf deinen Alltagskonten.`
      : html`${amount(saved)} gingen auf Spar- und andere Konten${net > 0 ? ", mehr als der Überschuss" : ""}. Auf deinen Alltagskonten wurden es deshalb ${change}.`;
  return html`<p class="lead">${text} ${open}<a href=${link("forecast")}>Wie es dort weitergeht</a></p>`;
}

function PeriodCharts({ data, worth, loading, toList, accountName }) {
  const { totals, previous, months } = data;
  const compare = `${dateDe(data.previous_from)} – ${dateDe(data.previous_to)}`;
  const delta = (key) => previous && deltaOf(totals[key], previous[key], "Vorzeitraum");
  const monthly = months.length > 1;
  const average = (key) => monthly && `Ø ${eur0(totals[key] / months.length)} je Monat`;
  const dates = worth?.points.map((p) => p.date) || [];
  const selectMonth = (month) => {
    const from = `${month}-01`, to = monthEnd(from);
    toList({ from: from < data.from ? data.from : from, to: to > data.to ? data.to : to });
  };
  const categoryItems = (groups) => groups.map((g) => ({
    key: g.category_id, label: g.name, value: g.amount_cents, detail: count(g.count, "Umsatz", "Umsätze"),
    children: g.children.map((c) => ({ direct: c.category_id === g.category_id ? 1 : "", key: c.category_id, label: c.name, value: c.amount_cents, detail: count(c.count, "Umsatz", "Umsätze") })),
  }));
  const openCategory = (kind) => (item) => toList({ category: item.key ?? "none", direct: item.direct, kind: item.key == null ? kind : "" });
  return html`
    <div class=${`stats ${loading ? "busy" : ""}`} title=${previous ? `Vorzeitraum: ${compare}` : null}>
      <${Stat} label="Einnahmen" value=${eur0(totals.income_cents)} delta=${delta("income_cents")} hint=${average("income_cents")} />
      <${Stat} label="Ausgaben" value=${eur0(totals.expense_cents)} better="down" delta=${delta("expense_cents")} hint=${average("expense_cents")} />
      <${Stat} label=${totals.net_cents < 0 ? "Fehlbetrag" : "Überschuss"} term="ueberschuss" value=${eur0(totals.net_cents)} hint=${average("net_cents")}
        delta=${previous && { positive: totals.net_cents > previous.net_cents, text: `Vorzeitraum ${eur0(previous.net_cents)}` }} />
      <${Stat} label="Sparquote" term="sparquote" value=${totals.savings_rate == null ? "–" : percent(totals.savings_rate)} hint="Anteil der Einnahmen, der übrig bleibt"
        delta=${previous?.savings_rate != null && totals.savings_rate != null && { positive: totals.savings_rate > previous.savings_rate, text: `Vorzeitraum ${percent(previous.savings_rate)}` }} />
    </div>
    <${Whereabouts} net=${totals.net_cents} kept=${data.kept_cents} pending=${data.pending_income_cents} />
    <div class="grid">
      <${ChartCard} class="span-7" title="Verlauf nach Monaten" loading=${loading}
          legend=${[{ label: "Einnahmen", color: INCOME }, { label: "Ausgaben", color: EXPENSE }]}
          table=${{ head: ["Monat", "Einnahmen", "Ausgaben", "Saldo"], rows: months.map((m) => [monthLong(m.month), eur0(m.income_cents), eur0(m.expense_cents), signed(m.income_cents - m.expense_cents, eur0)]) }}>
        <${ColumnChart} months=${months.map((m) => m.month)} height=${270} onSelect=${selectMonth} label="Einnahmen und Ausgaben je Monat"
          series=${[{ label: "Einnahmen", color: INCOME, values: months.map((m) => m.income_cents) }, { label: "Ausgaben", color: EXPENSE, values: months.map((m) => m.expense_cents) }]}
          extraRows=${(i) => [{ label: "Saldo", value: signed(months[i].income_cents - months[i].expense_cents, eur0) }]} />
      <//>
      <${ChartCard} class="span-5" title=${accountName ? `Kontostand ${accountName}` : "Vermögensverlauf"} loading=${loading || !worth}
          table=${worth && { head: ["Datum", "Stand"], rows: worth.points.filter((p, i, all) => all[i + 1]?.date.slice(0, 7) !== p.date.slice(0, 7)).map((p) => [dateDe(p.date), eur(p.balance_cents)]) }}>
        ${worth && dates.length > 0 ? html`<${LineChart} dates=${dates} height=${270} axis=${dates.length > 62 ? "months" : "days"} label="Verlauf des Vermögens" endLabels
          series=${[{ label: "Stand", color: "var(--series-1)", points: worth.points.map((p) => ({ date: p.date, value: p.balance_cents })), area: true }]} />`
          : html`<p class="empty">Keine Kontostände in diesem Zeitraum.</p>`}
      <//>
      <${ChartCard} class="span-7" title="Ausgaben nach Kategorie" subtitle="Aufklappen zeigt Unterkategorien, ein Klick die Umsätze." loading=${loading}
          table=${{ head: ["Kategorie", "Betrag", "Anteil", "Umsätze"], rows: data.expense_categories.map((c) => [c.name, eur(c.amount_cents), totals.expense_cents > 0 ? percent(c.amount_cents / totals.expense_cents) : "–", c.count]) }}>
        <${BarList} items=${categoryItems(data.expense_categories)} color=${EXPENSE} total=${totals.expense_cents} onSelect=${openCategory("expense")} limit=${12} />
      <//>
      <div class="span-5 stack">
        <${ChartCard} title="Einnahmen nach Kategorie" loading=${loading}
            table=${{ head: ["Kategorie", "Betrag", "Umsätze"], rows: data.income_categories.map((c) => [c.name, eur(c.amount_cents), c.count]) }}>
          <${BarList} items=${categoryItems(data.income_categories)} color=${INCOME} total=${totals.income_cents} onSelect=${openCategory("income")} limit=${6} />
        <//>
        <section class="card" aria-busy=${loading}><header class="card-head"><h2>Größte Empfänger</h2></header>
          ${data.top_payees.length ? html`<ul class="simple-list">${data.top_payees.slice(0, 8).map((p) => html`<li key=${p.name}>
            <button class="link grow" onClick=${() => toList({ q: p.name })}>${p.name}</button><span class="muted">${p.count}×</span><span class="num">${eur0(p.amount_cents)}</span></li>`)}</ul>`
          : html`<p class="empty">Keine Ausgaben in diesem Zeitraum.</p>`}</section>
      </div>
    </div>`;
}
