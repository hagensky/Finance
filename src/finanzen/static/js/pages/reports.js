import { ChartCard, ColumnChart, EXPENSE, INCOME } from "../charts.js";
import { AccountFilter, Notice, PageHead, PeriodFilter, Segmented, Spinner, resolvePeriod } from "../components.js";
import { TagReport } from "./tags.js";
import { TaxReport } from "./tax.js";
import { YearComparison } from "./years.js";
import { eur, eur0, euros, go, html, monthEnd, monthLong, monthTick, query, replaceRoute, signed, useApi, useState } from "../util.js";

const sum = (values) => values.reduce((a, b) => a + b, 0);

const VIEWS = {
  "": ["Monate", Months, "Alle Kategorien über die Monate. Eine Zeile anklicken zeigt ihren Verlauf, ein Betrag die Umsätze dahinter."],
  jahre: ["Jahresvergleich", YearComparison, "Ein Jahr gegen das Vorjahr. Ein Betrag zeigt die Umsätze dahinter."],
  schlagwoerter: ["Schlagwörter", TagReport, "Was ein Urlaub, ein Projekt oder ein Anlass gekostet hat, über alle Kategorien und Konten."],
  steuer: ["Steuer", TaxReport, "Umsätze mit Steuer-Merker, nach Art gesammelt für die Steuererklärung."],
};

export function Reports({ params }) {
  const view = VIEWS[params.ansicht] ? params.ansicht : "";
  const [, View, text] = VIEWS[view];
  const choose = (next) => replaceRoute("auswertung", { ansicht: next, accounts: params.accounts });
  return html`<${PageHead} title="Auswertung" text=${text} />
    <div class="filters"><${Segmented} label="Ansicht" value=${view} onChange=${choose} options=${Object.entries(VIEWS).map(([id, [name]]) => [id, name])} /></div>
    <${View} key=${view} params=${params} />`;
}

function Months({ params }) {
  const period = { period: params.period || "12m", from: params.from || "", to: params.to || "" };
  const accounts = params.accounts || "";
  const set = (changes) => replaceRoute("auswertung", { ...period, accounts, ...changes });
  const range = resolvePeriod(period);
  const { data, error, loading } = useApi(range && `/reports/matrix${query({ from: range[0], to: range[1], accounts })}`);
  return html`<div class="filters"><${PeriodFilter} value=${period} onChange=${set} /><${AccountFilter} value=${accounts} onChange=${(v) => set({ accounts: v })} /></div>
    ${error && html`<${Notice} kind="error">${error}<//>`}
    ${data ? html`<${Matrix} data=${data} loading=${loading} range=${range} accounts=${accounts} />` : !error && html`<${Spinner} />`}`;
}

function Matrix({ data, loading, range, accounts }) {
  const [open, setOpen] = useState(new Set());
  const [selected, setSelected] = useState("expense");
  const { months } = data;
  if (!data.income.length && !data.expense.length) return html`<section class="card"><p class="empty">Keine Umsätze in diesem Zeitraum.</p></section>`;
  const totals = Object.fromEntries(["income", "expense"].map((kind) => [kind, months.map((_, i) => sum(data[kind].map((g) => g.values[i])))]));
  const net = months.map((_, i) => totals.income[i] - totals.expense[i]);
  const find = () => {
    if (selected === "income" || selected === "expense") return { name: selected === "income" ? "Einnahmen gesamt" : "Ausgaben gesamt", values: totals[selected], kind: selected };
    for (const kind of ["income", "expense"]) for (const group of data[kind]) {
      if (`${kind}${group.category_id}` === selected) return { ...group, kind };
      const child = group.children.find((c) => `${kind}${c.category_id}` === selected);
      if (child) return { ...child, kind };
    }
    return { name: "Ausgaben gesamt", values: totals.expense, kind: "expense" };
  };
  const current = find();
  const showMonth = (kind, categoryId, month) => {
    const [from, to] = [`${month}-01`, monthEnd(`${month}-01`)];
    go("umsaetze", { period: "custom", from: from < range[0] ? range[0] : from, to: to > range[1] ? range[1] : to, accounts,
      category: categoryId === undefined ? "" : categoryId ?? "none", kind: categoryId == null ? kind : "" });
  };
  const toggle = (key) => setOpen((s) => { const next = new Set(s); if (!next.delete(key)) next.add(key); return next; });
  const line = (kind, item, child, children) => {
    const key = `${kind}${item.category_id}`;
    return html`<tr key=${`${child ? "c" : "g"}${key}`} class=${key === selected ? "selected" : ""}>
      <td class=${child ? "child" : ""}><span class="name-cell">${!child && (children?.length ? html`<button class="expander" aria-expanded=${open.has(key)} aria-label=${`${item.name} aufklappen`} onClick=${() => toggle(key)}><span class="chevron"></span></button>` : html`<span class="expander"></span>`)}
        <button class="link" style="color:inherit" onClick=${() => setSelected(key)}>${item.name}</button></span></td>
      ${item.values.map((v, i) => html`<td key=${months[i]} class=${`num ${v ? "link-cell" : "muted"}`} onClick=${() => v && showMonth(kind, item.category_id, months[i])}>${v ? euros(v) : "–"}</td>`)}
      <td class="num">${euros(sum(item.values) / months.length)}</td><td class="num"><strong>${euros(sum(item.values))}</strong></td></tr>`;
  };
  const section = (kind, title) => [
    html`<tr class="section" key=${`s${kind}`}><td colspan=${months.length + 3}>${title}</td></tr>`,
    ...data[kind].flatMap((g) => [line(kind, g, false, g.children), ...(open.has(`${kind}${g.category_id}`) ? g.children.map((c) => line(kind, c, true)) : [])]),
    html`<tr class=${`total ${selected === kind ? "selected" : ""}`} key=${`t${kind}`}><td><button class="link" style="color:inherit;font-weight:600;padding-left:24px" onClick=${() => setSelected(kind)}>Summe ${title}</button></td>
      ${totals[kind].map((v, i) => html`<td class="num link-cell" key=${i} onClick=${() => showMonth(kind, undefined, months[i])}>${euros(v)}</td>`)}
      <td class="num">${euros(sum(totals[kind]) / months.length)}</td><td class="num">${euros(sum(totals[kind]))}</td></tr>`,
  ];
  const average = sum(current.values) / months.length;
  return html`<${ChartCard} title=${current.name} loading=${loading} subtitle=${`Durchschnittlich ${eur0(average)} im Monat, zusammen ${eur0(sum(current.values))}`}
      table=${{ head: ["Monat", current.name], rows: months.map((m, i) => [monthLong(m), eur(current.values[i])]) }}>
      <${ColumnChart} months=${months} height=${220} label=${`${current.name} je Monat`} onSelect=${(m) => showMonth(current.kind, current.category_id, m)}
        series=${[{ label: current.name, color: current.kind === "income" ? INCOME : EXPENSE, values: current.values }]} /><//>
    <section class="card" data-tour="auswertung" aria-busy=${loading}><header class="card-head"><div><h2>Alle Kategorien</h2><p>Beträge in Euro</p></div></header><div class="table-scroll"><table class="matrix plain-hover">
      <thead><tr><th>Kategorie</th>${months.map((m) => html`<th class="num" key=${m}>${monthTick(m)}</th>`)}<th class="num">Ø Monat</th><th class="num">Summe</th></tr></thead>
      <tbody>${section("income", "Einnahmen")}${section("expense", "Ausgaben")}
        <tr class="total"><td><span style="padding-left:24px">Überschuss</span></td>${net.map((v, i) => html`<td class=${`num ${v > 0 ? "positive" : ""}`} key=${i}>${signed(v, euros)}</td>`)}
          <td class="num">${signed(sum(net) / months.length, euros)}</td><td class="num">${signed(sum(net), euros)}</td></tr></tbody>
    </table></div></section>`;
}
