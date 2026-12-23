import { Icon, Notice, Spinner } from "../components.js";
import { receiptUrl } from "../receipts.js";
import { count, dateDe, eur, html, link, replaceRoute, signed, txName, useApi } from "../util.js";

export function TaxReport({ params }) {
  const { data, error, loading } = useApi(`/tax/report${params.jahr ? `?year=${params.jahr}` : ""}`);
  if (error) return html`<${Notice} kind="error">${error}<//>`;
  if (!data) return html`<${Spinner} />`;
  const { year, groups } = data;
  return html`<div class="filters spread"><select aria-label="Jahr" value=${year} onChange=${(e) => replaceRoute("auswertung", { ansicht: "steuer", jahr: e.target.value })}>
        ${data.years.map((y) => html`<option key=${y} value=${y}>${y}</option>`)}</select>
      ${groups.length > 0 && html`<span class="row"><a class="button" href=${`api/tax/report.csv?year=${year}`} download><${Icon} name="download" />Als CSV speichern</a>
        <button onClick=${() => print()}><${Icon} name="print" />Drucken</button></span>`}</div>
    ${!groups.length ? html`<section class="card"><p class="empty">${data.years.length > 1 || params.jahr ? `Für ${year} ist noch nichts markiert.` : "Noch nichts markiert."} Öffne unter <a href=${link("umsaetze")}>Umsätze</a> eine Rechnung oder Spende und wähle bei „Steuer“ die Art.
        Wiederkehrendes markiert eine <a href=${link("kategorien")}>Regel</a> von selbst.</p></section>`
    : html`<section class="card" aria-busy=${loading}><header class="card-head"><div><h2>Steuerlich relevante Umsätze ${year}</h2><p>Ausgaben mit Minus, Erstattungen mit Plus</p></div></header>
        <div class="table-scroll"><table><thead><tr><th>Art</th><th class="num">Umsätze</th><th class="num">Ohne Beleg</th><th class="num">Summe</th></tr></thead>
          <tbody>${groups.map((g) => html`<tr key=${g.type}><td>${g.label}</td><td class="num">${g.items.length}</td><td class="num">${missing(g) ? html`<a href=${link("umsaetze", { tax: g.type, receipt: "no", period: "custom", from: `${year}-01-01`, to: `${year}-12-31` })}>${missing(g)}</a>` : "–"}</td><td class="num"><strong>${signed(g.total_cents)}</strong></td></tr>`)}</tbody></table></div></section>
      ${groups.map((g) => html`<${Group} key=${g.type} group=${g} />`)}`}
    <${Notice}>Diese Liste hilft beim Sammeln. Ob und wie viel davon absetzbar ist, entscheidet sie nicht. Rechnungen und Nachweise hängst du direkt am Umsatz an, bewahre die Originale trotzdem auf.<//>`;
}

const missing = (group) => group.items.filter((t) => !t.receipts.length).length;

function Group({ group }) {
  const partly = group.items.some((t) => t.tax_amount_cents !== t.amount_cents);
  return html`<section class="card"><header class="card-head"><div><h2>${group.label}</h2><p>${count(group.items.length, "Umsatz", "Umsätze")}</p></div></header>
    <div class="table-scroll"><table class="tax-table"><thead><tr><th>Datum</th><th>Empfänger oder Auftraggeber</th><th>Konto</th>${partly && html`<th class="num">Betrag</th>`}<th class="num">${partly ? "Davon relevant" : "Betrag"}</th></tr></thead>
      <tbody>${group.items.map((t) => html`<tr key=${t.id}><td class="col-date">${dateDe(t.booking_date)}</td>
          <td><span class="tx-name">${txName(t) || "Ohne Namen"}</span>${t.receipts.map((r, i) => html` <a key=${r.id} class="tag" href=${receiptUrl(r)} target="_blank" rel="noopener" title=${r.name}>Beleg${t.receipts.length > 1 ? ` ${i + 1}` : ""}</a>`)}<div class="tx-purpose">${[t.merchant_items || t.purpose, t.note && `Notiz: ${t.note}`].filter(Boolean).join(" · ")}</div></td>
          <td class="muted">${t.account_name}</td>${partly && html`<td class="num muted">${eur(t.amount_cents)}</td>`}<td class="num">${signed(t.tax_amount_cents)}</td></tr>`)}
        <tr class="total"><td colspan=${partly ? 4 : 3}>Summe</td><td class="num">${signed(group.total_cents)}</td></tr></tbody></table></div></section>`;
}
