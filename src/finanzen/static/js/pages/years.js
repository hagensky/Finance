import { ChartCard, ColumnChart, EXPENSE, INCOME } from "../charts.js";
import { AccountFilter, Notice, Segmented, Spinner, Stat } from "../components.js";
import { dateDe, eur, eur0, euros, go, html, monthEnd, monthName, monthShort, percent, query, replaceRoute, signed, useApi, useState } from "../util.js";

const PREVIOUS = "var(--muted-series)";
const firstOf = (month) => `${month}-01`;

export function YearComparison({ params }) {
  const accounts = params.accounts || "";
  const set = (changes) => replaceRoute("auswertung", { ansicht: "jahre", jahr: params.jahr, accounts, ...changes });
  const { data, error, loading } = useApi(`/reports/years${query({ year: params.jahr, accounts })}`);
  if (error) return html`<${Notice} kind="error">${error}<//>`;
  if (!data) return html`<${Spinner} />`;
  return html`<div class="filters">
      <select aria-label="Jahr" value=${data.year} onChange=${(e) => set({ jahr: e.target.value })}>${data.years.map((y) => html`<option key=${y} value=${y}>${y} gegen ${y - 1}</option>`)}</select>
      <${AccountFilter} value=${accounts} onChange=${(v) => set({ accounts: v })} />
      <span class="muted">${dateDe(data.from)} bis ${dateDe(data.to)}, verglichen mit ${dateDe(data.previous_from)} bis ${dateDe(data.previous_to)}</span></div>
    ${data.previous_since && html`<${Notice}>${data.previous_since > data.previous_to ? `Für ${data.year - 1} gibt es noch keine Umsätze. Der Vergleich wird aussagekräftig, sobald du sie einliest.`
      : `Die Umsätze beginnen erst am ${dateDe(data.previous_since)}. ${data.year - 1} ist deshalb unvollständig.`}<//>`}
    <${Comparison} data=${data} loading=${loading} accounts=${accounts} />`;
}

function Comparison({ data, loading, accounts }) {
  const [kind, setKind] = useState("expense");
  const [open, setOpen] = useState(new Set());
  const { year, totals, previous_totals: before } = data;
  if (!data.expense.length && !data.income.length) return html`<section class="card"><p class="empty">Keine Umsätze in diesen beiden Jahren.</p></section>`;

  const range = (current) => (current ? { from: data.from, to: data.to } : { from: data.previous_from, to: data.previous_to });
  const show = (current, of, item, group) => go("umsaetze", {
    period: "custom", ...range(current), accounts, category: item ? item.category_id ?? "none" : "", kind: item?.category_id == null ? of : "",
    direct: group && group.category_id === item.category_id ? 1 : "",
  });
  const showMonth = (month) => {
    const end = monthEnd(firstOf(month));
    go("umsaetze", { period: "custom", from: firstOf(month), to: end > data.to ? data.to : end, accounts, kind });
  };
  // Veränderung gegenüber dem Vorjahr, in Worten statt nur über die Farbe.
  const delta = (key, better) => before[key] && { positive: totals[key] > before[key], text: `${signed(totals[key] - before[key], eur0)} (${totals[key] > before[key] ? "+" : ""}${percent((totals[key] - before[key]) / Math.abs(before[key]))})`, better };
  const values = (months) => months.map((m) => m[`${kind}_cents`]);
  const months = data.months.map((m) => m.month);
  const [now, then] = [values(data.months), values(data.previous_months)];
  const big = new Set(data.changes.map((c) => `${c.kind}${c.category_id}`));
  const toggle = (key) => setOpen((s) => { const next = new Set(s); if (!next.delete(key)) next.add(key); return next; });
  const amount = (value, onClick) => html`<td class="num">${value ? html`<button class="link" style="color:inherit" onClick=${onClick}>${euros(value)}</button>` : html`<span class="muted">–</span>`}</td>`;
  const line = (of, item, group) => {
    const key = `${of}${item.category_id}`;
    const difference = item.current_cents - item.previous_cents;
    const marked = big.has(key) && (group || !item.children?.length);
    return html`<tr key=${`${group ? "c" : "g"}${key}`}><td class=${group ? "child" : ""}><span class="name-cell">${!group && (item.children.length
        ? html`<button class="expander" aria-expanded=${open.has(key)} aria-label=${`${item.name} aufklappen`} onClick=${() => toggle(key)}><span class="chevron"></span></button>` : html`<span class="expander"></span>`)}${item.name}</span></td>
      ${amount(item.current_cents, () => show(true, of, item, group))}${amount(item.previous_cents, () => show(false, of, item, group))}
      <td class="num">${marked ? html`<strong>${signed(difference, euros)}</strong>` : signed(difference, euros)}</td>
      <td class="num muted">${item.previous_cents > 0 ? `${difference > 0 ? "+" : ""}${percent(difference / item.previous_cents)}` : item.current_cents ? "neu" : "–"}</td></tr>`;
  };
  const section = (of, title, key) => data[of].length > 0 && [
    html`<tr class="section" key=${`s${of}`}><td colspan="5">${title}</td></tr>`,
    ...data[of].flatMap((g) => [line(of, g), ...(open.has(`${of}${g.category_id}`) ? g.children.map((c) => line(of, c, g)) : [])]),
    html`<tr class="total" key=${`t${of}`}><td><span style="padding-left:24px">Summe ${title}</span></td>${amount(totals[key], () => show(true, of))}${amount(before[key], () => show(false, of))}
      <td class="num">${signed(totals[key] - before[key], euros)}</td><td class="num">${before[key] > 0 ? `${totals[key] > before[key] ? "+" : ""}${percent((totals[key] - before[key]) / before[key])}` : "–"}</td></tr>`,
  ];
  const wording = (c) => (c.kind === "income" ? (c.difference_cents > 0 ? "mehr eingenommen" : "weniger eingenommen") : (c.difference_cents > 0 ? "mehr ausgegeben" : "weniger ausgegeben"));
  return html`<div class=${`stats ${loading ? "busy" : ""}`}>
      <${Stat} label="Einnahmen" value=${eur0(totals.income_cents)} delta=${delta("income_cents")} hint=${`${year - 1}: ${eur0(before.income_cents)}`} />
      <${Stat} label="Ausgaben" value=${eur0(totals.expense_cents)} better="down" delta=${delta("expense_cents")} hint=${`${year - 1}: ${eur0(before.expense_cents)}`} />
      <${Stat} label=${totals.net_cents < 0 ? "Fehlbetrag" : "Überschuss"} term="ueberschuss" value=${eur0(totals.net_cents)} hint=${`${year - 1}: ${eur0(before.net_cents)}`}
        delta=${{ positive: totals.net_cents > before.net_cents, text: signed(totals.net_cents - before.net_cents, eur0) }} />
      <${Stat} label="Sparquote" term="sparquote" value=${totals.savings_rate == null ? "–" : percent(totals.savings_rate)} hint=${before.savings_rate == null ? "Anteil der Einnahmen, der übrig bleibt" : `${year - 1}: ${percent(before.savings_rate)}`} />
    </div>
    <div class="grid">
      <${ChartCard} class="span-8" title=${`${kind === "income" ? "Einnahmen" : "Ausgaben"} je Monat`} loading=${loading}
          subtitle=${data.partial && `Der ${monthName(data.to)} zählt in beiden Jahren nur bis zum ${Number(data.to.slice(8))}.`}
          actions=${html`<${Segmented} label="Art" value=${kind} onChange=${setKind} options=${[["expense", "Ausgaben"], ["income", "Einnahmen"]]} />`}
          legend=${[{ label: year - 1, color: PREVIOUS }, { label: year, color: kind === "income" ? INCOME : EXPENSE }]}
          table=${{ head: ["Monat", String(year), String(year - 1), "Unterschied"], rows: months.map((m, i) => [monthName(firstOf(m)), eur(now[i]), eur(then[i]), signed(now[i] - then[i])]) }}>
        <${ColumnChart} months=${months} height=${260} label=${`${kind === "income" ? "Einnahmen" : "Ausgaben"} ${year} und ${year - 1}`} onSelect=${showMonth}
          tick=${(m) => monthShort(firstOf(m))} heading=${(m) => monthName(firstOf(m))}
          series=${[{ label: year - 1, color: PREVIOUS, values: then }, { label: year, color: kind === "income" ? INCOME : EXPENSE, values: now }]}
          extraRows=${(i) => [{ label: "Unterschied", value: signed(now[i] - then[i], eur0) }]} />
      <//>
      <section class="card span-4" aria-busy=${loading}><header class="card-head"><h2>Größte Veränderungen</h2></header>
        ${data.changes.length ? html`<ul class="simple-list">${data.changes.map((c) => html`<li key=${`${c.kind}${c.category_id}`}><span class="grow">${c.name}<span class="hint">${wording(c)}</span></span><span class="num">${signed(c.difference_cents, eur0)}</span></li>`)}</ul>`
          : html`<p class="empty">Keine Unterschiede.</p>`}</section>
      <section class="card span-12" aria-busy=${loading}><header class="card-head"><div><h2>Alle Kategorien</h2><p>Beträge in Euro. Die größten Veränderungen sind fett.</p></div></header>
        <div class="table-scroll"><table class="matrix plain-hover"><thead><tr><th>Kategorie</th><th class="num">${year}</th><th class="num">${year - 1}</th><th class="num">Unterschied</th><th class="num">in Prozent</th></tr></thead>
          <tbody>${section("income", "Einnahmen", "income_cents")}${section("expense", "Ausgaben", "expense_cents")}
            <tr class="total"><td><span style="padding-left:24px">Überschuss</span></td><td class="num">${signed(totals.net_cents, euros)}</td><td class="num">${signed(before.net_cents, euros)}</td><td class="num">${signed(totals.net_cents - before.net_cents, euros)}</td><td></td></tr></tbody></table></div></section>
    </div>`;
}
