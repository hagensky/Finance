import { api } from "../api.js";
import { ChartCard, LineChart } from "../charts.js";
import { Field, FormError, Icon, Modal, MoneyInput, Notice, PageHead, Spinner, Stat, useStore } from "../components.js";
import { count, dateDe, decimalDe, eur, eur0, html, link, monthLong, parseDecimal, query, rateDe, signed, today, useApi, useDebounced, useForm, useState, useSubmit } from "../util.js";

const NOTHING = { once: null, once_date: "", yearly: null, follow_rate: "", follow_payment: null };
/** „3,45“ in tausendstel Prozent, null wenn leer oder ungültig. */
const parseRate = (text) => { const value = parseDecimal(String(text).replace("%", "")); return value == null ? null : Math.round(Number(value) * 1000); };
const duration = (months) => [Math.floor(months / 12) && count(Math.floor(months / 12), "Jahr", "Jahre"), months % 12 && count(months % 12, "Monat", "Monate")].filter(Boolean).join(" und ");

export function Loan({ params }) {
  const { accounts, reload: reloadStore } = useStore();
  const account = accounts.find((a) => String(a.id) === params.id && a.type === "loan");
  const [ideas, setIdeas] = useState(NOTHING);
  const [editing, setEditing] = useState(false);
  const asked = useDebounced(query({ once: ideas.once || "", once_date: ideas.once ? ideas.once_date : "", yearly: ideas.yearly || "", follow_rate: parseRate(ideas.follow_rate) ?? "", follow_payment: ideas.follow_payment || "" }), 300);
  const { data, error, loading, reload } = useApi(account && `/accounts/${account.id}/loan${asked}`);
  if (!account) return html`<${Notice} kind="error">Diesen Kredit gibt es nicht. <a href=${link("konten")}>Zu den Konten</a><//>`;
  if (!data) return error ? html`<${Notice} kind="error">${error}<//>` : html`<${Spinner} />`;
  const refresh = () => Promise.all([reload(), reloadStore()]);
  const { terms, plan, scenario } = data;
  return html`<${PageHead} title=${account.name} text=${[account.institution, "Kredit"].filter(Boolean).join(" · ")}>
      ${account.transaction_count > 0 && html`<a class="button" href=${link("umsaetze", { accounts: account.id, period: "all" })}>Umsätze</a>`}
      <button class=${terms ? "" : "primary"} onClick=${() => setEditing(true)}>${terms ? "Konditionen ändern" : "Konditionen eintragen"}</button><//>
    ${error && html`<${Notice} kind="error">${error}<//>`}
    ${!terms ? html`<div class="stats"><${Stat} label="Restschuld" value=${eur0(data.debt_cents)} /></div>
        <section class="card"><p class="empty">Mit Zinssatz und Rate zeigt Finanzen den Tilgungsplan, den Tag, an dem du fertig bist, und was eine Sondertilgung bringt.</p></section>`
    : html`<div class=${`stats ${loading ? "busy" : ""}`}>
        <${Stat} label="Restschuld heute" value=${eur0(data.debt_cents)} hint=${data.estimated && data.reported ? `nach Plan, bestätigt am ${dateDe(data.reported.date)}` : null} />
        <${Stat} label="Rate im Monat" value=${eur(terms.payment_cents)} hint=${`${rateDe(terms.rate_millis)} Sollzins`} />
        <${Stat} label="Abbezahlt" value=${plan.paid_off_on ? monthLong(plan.paid_off_on) : data.debt_cents ? "nicht absehbar" : "ja"} hint=${plan.rows.length > 0 && `noch ${count(plan.rows.length, "Rate", "Raten")}, ${eur0(plan.interest_cents)} Zinsen`} />
        ${terms.fixed_until ? html`<${Stat} label="Rest am Ende der Zinsbindung" term="zinsbindung" value=${eur0(plan.balance_at_fixed_end_cents)} hint=${`am ${dateDe(terms.fixed_until)}`} />` : html`<${Stat} label="Zinsbindung" term="zinsbindung" value="–" hint="nicht eingetragen" />`}
      </div>
      ${data.debt_cents > 0 && html`<${WhatIf} terms=${terms} plan=${plan} scenario=${scenario} ideas=${ideas} setIdeas=${setIdeas} />
        <${DebtChart} debt=${data.debt_cents} plan=${plan} scenario=${scenario} terms=${terms} loading=${loading} />
        <${Plan} plan=${scenario || plan} changed=${Boolean(scenario)} loading=${loading} />`}`}
    ${editing && html`<${TermsForm} account=${account} data=${data} onClose=${() => setEditing(false)} onSaved=${refresh} />`}`;
}

function WhatIf({ terms, plan, scenario, ideas, setIdeas }) {
  const patch = (changes) => setIdeas({ ...ideas, ...changes });
  const active = Object.values(ideas).some(Boolean);
  return html`<section class="card stack"><header class="card-head" style="margin:0"><div><h2>Was wäre, wenn …</h2><p>Annahmen durchspielen. Sie werden nicht gespeichert.</p></div>
      <button class="small" disabled=${!active} onClick=${() => setIdeas(NOTHING)}>Zurücksetzen</button></header>
    <div class="form-grid what-if">
      <${Field} label="Einmalige Sondertilgung"><${MoneyInput} value=${ideas.once} onChange=${(v) => patch({ once: v && Math.abs(v) })} /><//>
      <${Field} label="mit der ersten Rate ab" hint="Leer: mit der nächsten Rate"><input type="date" min=${today()} disabled=${!ideas.once} value=${ideas.once_date} onInput=${(e) => patch({ once_date: e.target.value })} /><//>
      <${Field} label="Sondertilgung jedes Jahr" hint="mit der Rate im Dezember"><${MoneyInput} value=${ideas.yearly} onChange=${(v) => patch({ yearly: v && Math.abs(v) })} /><//>
      ${terms.fixed_until && html`<${Field} label="Zinssatz nach der Zinsbindung" hint=${`statt ${rateDe(terms.rate_millis)}`}><span class="money"><input inputmode="decimal" autocomplete="off" value=${ideas.follow_rate} aria-invalid=${ideas.follow_rate !== "" && parseRate(ideas.follow_rate) == null} onInput=${(e) => patch({ follow_rate: e.target.value })} /><span>%</span></span><//>
        <${Field} label="Rate nach der Zinsbindung" hint=${`statt ${eur(terms.payment_cents)}`}><${MoneyInput} value=${ideas.follow_payment} onChange=${(v) => patch({ follow_payment: v && Math.abs(v) })} /><//>`}
    </div>
    ${scenario && html`<${Notice} kind=${scenario.stuck_since ? "warning" : "info"}>${verdict(plan, scenario)}<//>`}</section>`;
}

/** Ergebnis der Annahmen in Worten. */
function verdict(plan, scenario) {
  if (scenario.stuck_since) return `Ab dem ${dateDe(scenario.stuck_since)} deckt die Rate nicht einmal mehr die Zinsen. Sie müsste höher sein.`;
  if (!scenario.paid_off_on) return "So ist der Kredit auch in hundert Jahren nicht abbezahlt.";
  const interest = scenario.interest_cents - plan.interest_cents;
  const text = `Fertig im ${monthLong(scenario.paid_off_on)}`;
  if (!plan.paid_off_on) return `${text}. Ohne diese Annahmen wäre der Kredit nie abbezahlt.`;
  const months = plan.rows.length - scenario.rows.length;
  return html`${text}${months ? html`, <strong>${duration(Math.abs(months))} ${months > 0 ? "früher" : "später"}</strong>` : ", genauso schnell"}. Zinsen zusammen ${eur0(scenario.interest_cents)}${interest ? html`, das sind <strong>${eur0(Math.abs(interest))} ${interest < 0 ? "weniger" : "mehr"}</strong>` : ""}.`;
}

function DebtChart({ debt, plan, scenario, terms, loading }) {
  const start = { date: today(), value: debt };
  const points = (schedule) => [start, ...schedule.rows.map((r) => ({ date: r.date, value: r.balance_cents }))];
  const [base, other] = [points(plan), scenario && points(scenario)];
  const dates = [...new Set([...base, ...(other || [])].map((p) => p.date))].sort();
  const ends = terms.fixed_until && dates.find((d) => d >= terms.fixed_until);
  const series = [...(other ? [{ label: "Mit deinen Annahmen", color: "var(--series-1)", points: other }] : []), { label: "Nach Vertrag", color: other ? "var(--muted-series)" : "var(--series-1)", points: base }];
  /** Restschuld am Jahresende. Nach der letzten Rate ist sie nur dann null, wenn der Kredit wirklich abbezahlt ist. */
  const yearly = (schedule) => {
    const known = new Map(schedule.rows.map((r) => [r.date.slice(0, 4), r.balance_cents]));
    return (year) => (known.has(year) ? eur(known.get(year)) : schedule.paid_off_on ? eur(0) : "nicht absehbar");
  };
  const [contract, changed] = [yearly(plan), scenario && yearly(scenario)];
  const years = [...new Set(dates.slice(1).map((d) => d.slice(0, 4)))];
  return html`<${ChartCard} title="Restschuld" loading=${loading} legend=${other && series.map((s) => ({ label: s.label, color: s.color, shape: "line" }))}
      table=${{ head: ["Ende des Jahres", "Nach Vertrag", ...(changed ? ["Mit deinen Annahmen"] : [])], rows: years.map((y) => [y, contract(y), ...(changed ? [changed(y)] : [])]) }}>
    <${LineChart} dates=${dates} series=${series} height=${280} fromZero axis=${dates.length > 36 ? "years" : "months"} label="Verlauf der Restschuld" marker=${ends ? { date: ends, label: "Ende der Zinsbindung" } : null} /><//>`;
}

function Plan({ plan, changed, loading }) {
  const [open, setOpen] = useState(new Set());
  const toggle = (year) => setOpen((s) => { const next = new Set(s); if (!next.delete(year)) next.add(year); return next; });
  const years = new Map();
  for (const row of plan.rows) years.set(row.date.slice(0, 4), [...(years.get(row.date.slice(0, 4)) || []), row]);
  const extra = plan.rows.some((r) => r.extra_cents);
  const sum = (items, key) => items.reduce((total, r) => total + r[key], 0);
  const cells = (items) => html`<td class="num">${eur(sum(items, "interest_cents") + sum(items, "principal_cents"))}</td><td class="num">${eur(sum(items, "interest_cents"))}</td><td class="num">${eur(sum(items, "principal_cents"))}</td>
    ${extra && html`<td class="num">${sum(items, "extra_cents") ? eur(sum(items, "extra_cents")) : "–"}</td>`}<td class="num"><strong>${eur(items[items.length - 1].balance_cents)}</strong></td>`;
  return html`<section class="card" aria-busy=${loading}><header class="card-head"><div><h2>Tilgungsplan</h2><p>${changed ? "Mit deinen Annahmen. " : ""}Aufklappen zeigt die einzelnen Raten. Die Bank kann um wenige Cent anders runden.</p></div></header>
    <div class="table-scroll"><table class="matrix"><thead><tr><th>Jahr</th><th class="num">Gezahlt</th><th class="num">Zinsen</th><th class="num">Tilgung</th>${extra && html`<th class="num">davon Sondertilgung</th>`}<th class="num">Restschuld</th></tr></thead>
      <tbody>${[...years].flatMap(([year, items]) => [html`<tr key=${year}><td><span class="name-cell"><button class="expander" aria-expanded=${open.has(year)} aria-label=${`${year} aufklappen`} onClick=${() => toggle(year)}><span class="chevron"></span></button>${year}</span></td>${cells(items)}</tr>`,
        ...(open.has(year) ? items.map((r) => html`<tr key=${r.date} class="faded"><td class="child">${dateDe(r.date)}</td>${cells([r])}</tr>`) : [])])}
        ${plan.rows.length > 0 && html`<tr class="total"><td><span style="padding-left:24px">Zusammen</span></td>${cells(plan.rows)}</tr>`}</tbody></table></div></section>`;
}

function TermsForm({ account, data, onClose, onSaved }) {
  const { terms } = data;
  const { values, field, patch } = useForm({
    debt_cents: data.debt_cents, rate: terms ? decimalDe(String(terms.rate_millis / 1000)) : "", payment_cents: terms?.payment_cents ?? null,
    payment_day: terms?.payment_day ?? 1, fixed_until: terms?.fixed_until ?? "",
  });
  const { busy, error, submit } = useSubmit(async () => {
    const rate_millis = parseRate(values.rate);
    if (rate_millis == null) throw new Error("Bitte den Zinssatz eintragen, zum Beispiel 3,45.");
    if (!values.payment_cents || values.payment_cents < 0) throw new Error("Bitte die monatliche Rate eintragen.");
    if (values.debt_cents == null) throw new Error("Bitte die Restschuld eintragen.");
    const debt = Math.abs(values.debt_cents);
    await api(`/accounts/${account.id}/loan`, { method: "PUT", body: {
      rate_millis, payment_cents: values.payment_cents, payment_day: Number(values.payment_day) || 1, fixed_until: values.fixed_until || null,
      debt_cents: debt !== data.debt_cents ? debt : null,
    } });
    await onSaved();
    onClose();
  });
  return html`<${Modal} title=${`Konditionen: ${account.name}`} onClose=${onClose} onSubmit=${submit} footer=${html`
      <button type="button" onClick=${onClose}>Abbrechen</button><button class="primary" disabled=${busy}>Speichern</button>`}>
    <div class="form-grid">
      <${Field} label="Restschuld heute" hint="Steht im letzten Kontoauszug des Kredits." class="full"><${MoneyInput} autofocus value=${values.debt_cents} onChange=${(v) => patch({ debt_cents: v })} /><//>
      <${Field} label="Sollzins im Jahr" hint="Nicht der effektive Jahreszins"><span class="money"><input required inputmode="decimal" autocomplete="off" ...${field("rate")} /><span>%</span></span><//>
      <${Field} label="Rate im Monat" hint="Zinsen und Tilgung zusammen"><${MoneyInput} value=${values.payment_cents} onChange=${(v) => patch({ payment_cents: v })} /><//>
      <${Field} label="Abbuchung am" hint="Tag im Monat"><input type="number" min="1" max="31" required ...${field("payment_day")} /><//>
      <${Field} label="Zinsbindung bis" hint="Optional"><input type="date" ...${field("fixed_until")} /><//></div>
    <p class="hint">Für Kredite mit gleichbleibender Rate. Liefert die Bank zu diesem Konto keine Umsätze, sinkt die Restschuld von selbst nach diesem Plan. Eine Sondertilgung erfasst du als Umsatz auf dem Kreditkonto. Mit „Kontostand“ unter Konten bestätigst du den Stand ab und zu.</p>
    <${FormError} error=${error} /><//>`;
}
