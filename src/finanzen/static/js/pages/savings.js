// Sparpotenzial: Was an den Ausgaben auffällt, aufs Jahr gerechnet. Ob es sich lohnt, entscheidet der Benutzer.
import { api } from "../api.js";
import { EXPENSE } from "../charts.js";
import { Field, FormError, Icon, Modal, MoneyInput, Notice, PageHead, Segmented, Spinner, Stat, toast } from "../components.js";
import { count, dateDe, eur, eur0, html, link, monthLong, percent, today, useApi, useState, useSubmit } from "../util.js";

const SHOWN = 8;
const NEEDS = [["needed", "Nötig"], ["optional", "Verzichtbar"], ["open", "Offen"]];
const KINDS = { category: "Mehr als sonst", price: "Teurer geworden", compare: "Vertrag prüfen", similar: "Ähnliche Abos" };
const cents = (value) => eur(Math.abs(value));
const deadline = (contract) => (contract.cancel_by && contract.cancel_by >= today() ? `Die Kündigungsfrist endet am ${dateDe(contract.cancel_by)}.` : "");

function reason(f, compared) {
  if (f.kind === "category") {
    const rise = compared === 12 ? `${eur0(f.extra_cents)} mehr als im Jahr davor.` : `${eur0(f.extra_cents / 12)} im Monat mehr als in den ${compared} Monaten davor.`;
    const who = !f.payee || f.payee_count < 2 || f.payee_count * 2 < f.count ? "" : f.payee_count === f.count ? `, alle an ${f.payee}` : `, davon ${f.payee_count} an ${f.payee}`;
    return `${rise} ${count(f.count, "Zahlung", "Zahlungen")}${who}.${f.without_contracts ? " Verträge sind nicht mitgerechnet." : ""}`;
  }
  if (f.kind === "price") return `Kostet seit ${dateDe(f.price_change.date)} ${cents(f.price_change.to_cents)} statt ${cents(f.price_change.from_cents)}, das sind ${eur0(f.price_change.extra_cents)} mehr im Jahr. ${deadline(f.contracts[0])}`;
  if (f.kind === "similar") {
    return [`${f.contracts.length === 2 ? "Zwei" : f.contracts.length} Verträge in „${f.name}“.`, ...f.contracts.filter((c) => c.price_change)
      .map((c) => `${c.name} kostet seit ${dateDe(c.price_change.date)} ${cents(c.price_change.to_cents)} statt ${cents(c.price_change.from_cents)}.`)].join(" ");
  }
  return `Kostet seit ${f.since_exact ? "" : "mindestens "}${monthLong(f.since)} gleich viel. Ein Vergleich mit anderen Anbietern könnte sich lohnen. ${deadline(f.contracts[0]) || (f.contracts[0].cancel_by ? "" : "Eine Kündigungsfrist ist nicht eingetragen.")}`;
}

/** Name eines Hinweises mit Weg zu den Umsätzen oder zum Vertrag. */
const Name = ({ finding: f, data }) => (f.contracts
  ? f.contracts.map((c, i) => html`${i > 0 && (i === f.contracts.length - 1 ? " und " : ", ")}<a key=${c.id} href=${link("vertraege", { id: c.id })}>${c.name}</a>`)
  : html`<a href=${link("umsaetze", { [f.kind === "payee" ? "q" : "category"]: f.kind === "payee" ? f.name : f.category_id, period: "custom", from: data.from, to: data.to })}>${f.name}</a>`);

const Finding = ({ finding: f, data, children }) => html`<li class="finding"><div class="grow"><span class="finding-name"><${Name} finding=${f} data=${data} /></span><span class="badge">${KINDS[f.kind]}</span>
    <span class="hint">${reason(f, data.compared_months)}</span></div>
  <span class="num finding-cost"><strong>${eur0(f.yearly_cents)}</strong><span class="hint">im Jahr</span></span>${children}</li>`;

/** Die wichtigsten Punkte für die Übersicht. */
export function SavingsCard() {
  const { data } = useApi("/savings");
  if (!data?.ready || !data.findings.length) return null;
  return html`<section class="card span-12"><header class="card-head"><div><h2>Sparpotenzial</h2><p>Was bei deinen Ausgaben am meisten auffällt</p></div><a href=${link("sparpotenzial")}>Alles ansehen</a></header>
    <ul class="simple-list">${data.findings.slice(0, 3).map((f) => html`<${Finding} key=${f.key} finding=${f} data=${data} />`)}</ul></section>`;
}

const planTitle = (p) => (p.limit_cents == null ? `${p.name} kündigen` : p.limit_cents === 0 ? `${p.name}: nichts mehr ausgeben` : `${p.name}: höchstens ${eur0(p.limit_cents)} im Monat`);

function planState(p) {
  const last = p.last_date ? ` Letzte Zahlung am ${dateDe(p.last_date)}.` : "";
  if (p.ended) return `Erledigt, der Vertrag läuft nicht mehr.${last}`;
  if (p.done) return "Erledigt, der Vertrag kostet jetzt weniger.";
  if (p.limit_cents == null) return `Läuft noch.${last} ${deadline(p)} Erledigt, sobald nichts mehr abgebucht wird.`;
  const before = `Bisher ${p.recurring_id ? "" : "im Schnitt "}${eur0(p.before_cents / 12)} im Monat`;
  if (p.recurring_id) return `${before}. ${deadline(p)}`;
  return `${before}, diesen Monat bis heute ${eur0(p.month_cents)}.${p.part_of ? ` Gehört zu „${p.part_of}“ und zählt deshalb nicht doppelt.` : ""}`;
}

export function Savings() {
  const { data, error, loading, reload } = useApi("/savings");
  const [all, setAll] = useState(false);
  const [dialog, setDialog] = useState(null);
  if (error && !data) return html`<${Notice} kind="error">${error}<//>`;
  if (!data) return html`<${Spinner} />`;
  const { plans } = data;
  const act = (promise, text, action) => promise.then(() => { toast(text, { action }); return reload(); }, (e) => toast(e.message, { kind: "error" }));
  const hide = (f) => act(api("/savings/hide", { body: { key: f.key } }), "Ausgeblendet, bis sich daran etwas ändert.",
    { label: "Rückgängig", run: () => act(api("/savings/show", { body: { key: f.key } }), "Wieder da.") });
  const remove = (p) => act(api(`/savings/plans/${p.id}`, { method: "DELETE" }), "Nicht mehr vorgemerkt.");
  const head = html`<${PageHead} title="Sparpotenzial" text="Was dir auffallen könnte, aufs Jahr gerechnet. Ob es sich lohnt, entscheidest du." />`;
  const planned = html`<section class="card span-12"><header class="card-head"><div><h2>Vorgemerkt</h2><p>${plans.yearly_cents > 0 ? `Setzt du ${plans.open_count === 1 ? "das" : "alles"} um, bleiben dir ${eur0(plans.yearly_cents / 12)} mehr im Monat.` : "Was du ändern willst und was es bringt."}</p></div>
      ${plans.yearly_cents > 0 && html`<a href=${link("forecast", { extra: Math.round(plans.yearly_cents / 12) })}>Wirkung im Forecast ansehen</a>`}</header>
    ${plans.items.length ? html`<ul class="simple-list">${plans.items.map((p) => html`<li class="finding" key=${p.id}><div class="grow"><span class="finding-name">${planTitle(p)}</span>${p.done && html`<span class="badge">Erledigt</span>`}<span class="hint">${planState(p)}</span></div>
        <span class=${`num ${p.done || p.part_of ? "muted" : "positive"}`}>${eur0(p.effect_cents)} im Jahr</span>
        <span class="row">${!p.done && html`<button class="quiet small" onClick=${() => setDialog(["plan", p])}>Ändern</button>`}<button class="quiet icon-only" title="Nicht mehr vormerken" aria-label=${`${p.name} nicht mehr vormerken`} onClick=${() => remove(p)}><${Icon} name="close" /></button></span></li>`)}</ul>`
      : html`<p class="empty">Noch nichts vorgemerkt. Mit „Will ich ändern“ kommt ein Punkt hierher.</p>`}</section>`;
  const dialogs = html`${dialog?.[0] === "needs" && html`<${NeedsForm} groups=${data.needs.categories} onClose=${() => setDialog(null)} onSaved=${reload} />`}
    ${dialog?.[0] === "plan" && html`<${PlanForm} plan=${dialog[1]} onClose=${() => setDialog(null)} onSaved=${reload} />`}
    ${dialog?.[0] === "finding" && html`<${PlanForm} finding=${dialog[1]} onClose=${() => setDialog(null)} onSaved=${reload} />`}`;
  if (!data.ready) {
    return html`${head}<section class="card"><p class="empty">Hier steht etwas, sobald ${data.min_months} volle Monate an Umsätzen da sind. Bisher ${data.months_available === 1 ? "ist es einer" : `sind es ${data.months_available}`}. Ältere Umsätze lassen sich über den <a href=${link("import")}>Datei-Import</a> ergänzen.</p></section>
      ${plans.items.length > 0 && planned}${dialogs}`;
  }
  const actions = (f, small) => html`<span class="row finding-actions"><button class=${`small ${small ? "quiet" : ""}`} onClick=${() => setDialog(["finding", f])}>${small ? "Ändern" : "Will ich ändern"}</button><button class="quiet small" onClick=${() => hide(f)}>Passt so</button></span>`;
  const share = data.expense_cents > 0 ? Math.max(0, data.needs.optional.amount_cents) / data.expense_cents : 0;
  const long = data.findings.length > SHOWN + 2;
  const shown = all || !long ? data.findings : data.findings.slice(0, SHOWN);
  return html`${head}
    <div class="stats three">
      <${Stat} label=${`Ausgaben in ${data.months} Monaten`} value=${eur0(data.expense_cents)} hint=${`${monthLong(data.from)} bis ${monthLong(data.to)}`} />
      <${Stat} label="Davon verzichtbar" value=${eur0(data.needs.optional.amount_cents)} hint=${`${percent(share)} deiner Ausgaben`} />
      <${Stat} label="Vorgemerkt" value=${`${eur0(plans.yearly_cents)} im Jahr`} hint=${plans.open_count ? `${eur0(plans.yearly_cents / 12)} im Monat, ${count(plans.open_count, "Punkt", "Punkte")}` : "Noch nichts vorgemerkt"} />
    </div>
    <section class="card" aria-busy=${loading}><header class="card-head"><div><h2>Das fällt auf</h2><p>Die größten Mehrkosten zuerst. „Passt so“ blendet einen Punkt aus, bis sich daran etwas ändert.${data.compared_months < 12 ? ` Für den Vergleich mit dem Vorjahr reichen die Umsätze noch nicht, deshalb zählen die letzten ${data.compared_months} Monate gegen die ${data.compared_months} davor.` : ""}${data.months < 12 ? " Beträge im Jahr sind hochgerechnet." : ""}</p></div>
        ${data.hidden_count > 0 && html`<button class="quiet small" onClick=${() => act(api("/savings/hidden", { method: "DELETE" }), "Alles wieder da.")}>${count(data.hidden_count, "ausgeblendeten Punkt", "ausgeblendete Punkte")} wieder zeigen</button>`}</header>
      ${shown.length ? html`<ul class="simple-list">${shown.map((f) => html`<${Finding} key=${f.key} finding=${f} data=${data}>${actions(f)}<//>`)}</ul>
        ${long && html`<button class="quiet small" style="margin-top:8px" onClick=${() => setAll(!all)}>${all ? "Weniger zeigen" : `Alle ${data.findings.length} zeigen`}</button>`}`
        : html`<p class="empty">Gerade fällt nichts auf.</p>`}</section>
    <div class="grid">
      <${NeedsCard} data=${data} onEdit=${() => setDialog(["needs"])} />
      <section class="card span-6"><header class="card-head"><div><h2>Kleine Beträge, große Summe</h2><p>Mindestens einmal im Monat bezahlt, einzeln kaum zu merken.</p></div></header>
        ${data.frequent.length ? html`<div class="table-scroll"><table><thead><tr><th>Wo</th><th class="num">Im Jahr</th><th></th></tr></thead>
          <tbody>${data.frequent.map((f) => html`<tr key=${f.key}><td><${Name} finding=${f} data=${data} /><span class="hint">${f.count}-mal, im Schnitt ${eur(f.average_cents)}</span></td><td class="num"><strong>${eur0(f.yearly_cents)}</strong></td><td class="actions-cell">${actions(f, true)}</td></tr>`)}</tbody></table></div>`
          : html`<p class="empty">Gerade gibt es hier nichts.</p>`}</section>
      ${planned}
    </div>${dialogs}`;
}

const NEED_HINTS = { needed: "Nötig", optional: "Verzichtbar", open: "Noch offen" };

function NeedsCard({ data, onEdit }) {
  const parts = NEEDS.map(([id]) => ({ id, ...data.needs[id] }));
  const total = parts.reduce((sum, p) => sum + Math.max(0, p.amount_cents), 0);
  const items = (part) => {
    const positive = part.items.filter((i) => i.amount_cents > 0);
    const rest = positive.slice(4).reduce((sum, i) => sum + i.amount_cents, 0);
    return [...positive.slice(0, 4).map((i) => `${i.name} ${eur0(i.amount_cents)}`), ...(rest ? [`Übriges ${eur0(rest)}`] : [])].join(", ") || "Nichts";
  };
  return html`<section class="card span-6"><header class="card-head"><div><h2>Nötig oder verzichtbar?</h2><p>Du legst je Kategorie fest, was wozu zählt.</p></div><button class="small" onClick=${onEdit}>Festlegen</button></header>
    ${total > 0 && html`<div class="need-bar" aria-hidden="true">${parts.filter((p) => p.amount_cents > 0).map((p) => html`<span key=${p.id} class=${p.id} style=${`flex-grow:${p.amount_cents}${p.id === "optional" ? `;background:${EXPENSE}` : ""}`}></span>`)}</div>`}
    <ul class="simple-list need-list">${parts.map((p) => html`<li key=${p.id}><i class=${p.id} style=${p.id === "optional" ? `background:${EXPENSE}` : ""}></i><span class="grow">${NEED_HINTS[p.id]}<span class="hint">${items(p)}</span></span><span class="num">${eur0(p.amount_cents)}${total > 0 && html`<span class="hint">${percent(Math.max(0, p.amount_cents) / total)}</span>`}</span></li>`)}</ul>
    ${data.uncategorized_count > 0 && html`<p class="hint">${count(data.uncategorized_count, "Umsatz hat", "Umsätze haben")} noch keine Kategorie und können deshalb nicht auffallen. <a href=${link("umsaetze", { category: "none", period: "custom", from: data.from, to: data.to })}>Zuordnen</a></p>`}</section>`;
}

/** Je Kategorie festlegen, was nötig ist. Aufgeführt sind die Kategorien, für die es Ausgaben gab. */
function NeedsForm({ groups, onClose, onSaved }) {
  const [needs, setNeeds] = useState(() => Object.fromEntries(groups.flatMap((g) => g.lines.map((l) => [l.category_id, l.need]))));
  const { busy, error, submit } = useSubmit(async () => {
    await api("/savings/needs", { method: "PUT", body: { needs } });
    await onSaved();
    onClose();
  });
  const choose = (lines, need) => setNeeds((old) => ({ ...old, ...Object.fromEntries(lines.map((l) => [l.category_id, need])) }));
  const line = (name, cost, lines, child) => html`<tr key=${`${child ? "c" : "g"}${lines[0].category_id}`}><td style=${child ? "padding-left:30px" : "font-weight:600"}>${name}</td><td class="num">${eur0(cost)}</td>
    <td class="actions-cell"><${Segmented} label=${name} value=${lines.every((l) => needs[l.category_id] === needs[lines[0].category_id]) ? needs[lines[0].category_id] : null} onChange=${(need) => choose(lines, need)} options=${NEEDS} /></td></tr>`;
  return html`<${Modal} wide title="Nötig oder verzichtbar?" onClose=${onClose} onSubmit=${submit} footer=${html`<button type="button" onClick=${onClose}>Abbrechen</button><button class="primary" disabled=${busy}>Speichern</button>`}>
    <p class="muted">Verzichtbar ist, worüber du frei entscheiden kannst. Ein Klick bei der Hauptkategorie gilt für alles darunter. Die Beträge sind die Ausgaben der letzten Monate.</p>
    <div class="table-scroll"><table><tbody>${groups.flatMap((g) => (g.lines.length === 1 ? [line(g.lines[0].category_id === g.category_id ? g.name : `${g.name}: ${g.lines[0].name}`, g.amount_cents, g.lines)]
      : [line(g.name, g.amount_cents, g.lines), ...g.lines.map((l) => line(l.name, l.amount_cents, [l], true))]))}</tbody></table></div>
    <${FormError} error=${error} /><//>`;
}

/** Zum Ändern vormerken: einen Vertrag kündigen oder einen Höchstbetrag im Monat festlegen. */
function PlanForm({ finding, plan, onClose, onSaved }) {
  const contracts = finding?.contracts || (plan?.recurring_id ? [{ id: plan.recurring_id, name: plan.name, yearly_cents: plan.before_cents, cancel_by: plan.cancel_by }] : []);
  const [id, setId] = useState(contracts[0]?.id);
  const [cancel, setCancel] = useState(plan ? plan.limit_cents == null : finding.kind === "similar");
  const [limit, setLimit] = useState(plan?.limit_cents ?? null);
  const contract = contracts.find((c) => c.id === id);
  const before = contract ? contract.yearly_cents : plan ? plan.before_cents : finding.yearly_cents;
  const name = contract ? contract.name : (plan || finding).name;
  const ends = Boolean(contract) && cancel;
  const effect = ends ? before : limit == null || limit < 0 ? null : before - 12 * limit;
  const { busy, error, submit } = useSubmit(async () => {
    if (!ends && (limit == null || limit < 0)) throw new Error("Bitte einen Betrag eingeben.");
    const limit_cents = ends ? null : limit;
    const target = contract ? { recurring_id: id } : finding?.kind === "payee" ? { payee_key: finding.payee_key } : { category_id: finding?.category_id };
    await (plan ? api(`/savings/plans/${plan.id}`, { method: "PATCH", body: { limit_cents } }) : api("/savings/plans", { body: { ...target, limit_cents } }));
    await onSaved();
    onClose();
    toast(plan ? "Geändert." : "Vorgemerkt.");
  });
  return html`<${Modal} title=${contracts.length > 1 ? "Welches Abo willst du ändern?" : name} onClose=${onClose} onSubmit=${submit} footer=${html`<button type="button" onClick=${onClose}>Abbrechen</button><button class="primary" disabled=${busy}>${plan ? "Speichern" : "Vormerken"}</button>`}>
    ${contracts.length > 1 && html`<${Field} label="Vertrag"><select value=${id} onChange=${(e) => setId(Number(e.target.value))}>${contracts.map((c) => html`<option value=${c.id} key=${c.id}>${c.name}, ${eur0(c.yearly_cents)} im Jahr</option>`)}</select><//>`}
    ${contract && html`<div><${Segmented} label="Was willst du tun?" value=${cancel} onChange=${setCancel} options=${[[true, "Kündigen"], [false, "Weniger zahlen"]]} /></div>`}
    ${ends ? html`<p class="muted">Kündigen musst du selbst beim Anbieter. ${deadline(contract)} Die Seite erkennt, wenn nichts mehr abgebucht wird.</p>`
      : html`<${Field} label="Höchstens im Monat" hint=${`Bisher ${contract ? "" : "im Schnitt "}${eur(before / 12)} im Monat, ${eur0(before)} im Jahr`}><${MoneyInput} autofocus key=${id} value=${limit} onChange=${setLimit} /><//>`}
    ${effect > 0 && html`<p>Das bringt <strong>${eur0(effect)} im Jahr</strong>.</p>`}
    <${FormError} error=${error} /><//>`;
}
