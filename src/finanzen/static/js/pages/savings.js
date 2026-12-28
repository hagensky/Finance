// Sparpotenzial: was sich an den Ausgaben verändert hat, warum, und was sich dagegen tun lässt. Entscheiden muss der Benutzer.
import { api } from "../api.js";
import { BarList, ChartCard, ColumnChart, EXPENSE, INCOME, Waterfall } from "../charts.js";
import { Field, FormError, Icon, Modal, MoneyInput, Notice, PageHead, Segmented, Spinner, Term, toast } from "../components.js";
import {
  count, dateDe, decimal1, eur, eur0, go, html, link, monthEnd, monthLong, monthShort, percent, signed, sinceMonth, today, useApi, useEffect, useRef, useState, useSubmit,
} from "../util.js";

const SHOWN = 5;
const SHOWN_ROWS = 10;
const NEEDS = [["needed", "Nötig"], ["optional", "Verzichtbar"], ["open", "Offen"]];
const KINDS = { category: "Mehr als sonst", new: "Neu dazugekommen", contract: "Neuer Vertrag", price: "Teurer geworden", compare: "Vertrag prüfen", similar: "Ähnliche Abos", payee: "Kleine Beträge, große Summe" };
const cents = (value) => eur(Math.abs(value));
const deadline = (contract) => (contract.cancel_by && contract.cancel_by >= today() ? `Die Kündigungsfrist endet am ${dateDe(contract.cancel_by)}.` : "");
const listing = (names) => (names.length > 1 ? `${names.slice(0, -1).join(", ")} und ${names[names.length - 1]}` : names[0]);
const capital = (text) => text.charAt(0).toUpperCase() + text.slice(1);
/** Der Beginn eines Trends ist geschätzt, außer bei einem Empfänger, der neu ist oder wegfällt. */
const since = (t) => `seit ${t.kind === "new" || t.kind === "gone" ? "" : "etwa "}${sinceMonth(t.since)}`;

function trendText(t) {
  if (t.kind === "new") return `neu: ${t.payee || "ohne Empfänger"} ${since(t)}`;
  if (t.kind === "gone") return `${since(t)} nichts mehr an ${t.payee || "einen Empfänger"}`;
  if (t.kind === "often") return `${t.up ? "häufiger" : "seltener"} ${since(t)}`;
  return `${t.up ? "teurere" : "günstigere"} Einkäufe ${since(t)}`;
}

const HOW = {
  income: { new: "neu", ended: "fällt weg", up: "höher", down: "niedriger" },
  contracts: { new: "neu", ended: "beendet", up: "teurer", down: "günstiger" },
};
const partText = (kind, p) => `${p.name} ${p.since && p.how !== "ended" ? `seit ${sinceMonth(p.since)} ` : ""}${HOW[kind][p.how]}`;

/** Warum sich eine Zeile verändert hat, in einem Satzteil. */
function because(row, trendsKnown) {
  const r = row.reason;
  if (r.type === "trend") return r.against ? `übers Jahr ${r.up ? "weniger" : "mehr"}, zuletzt aber andersherum: ${trendText(r)}` : trendText(r);
  if (r.type === "single") return `${row.cents > 0 ? "davor " : ""}einmalig ${eur0(r.cents)}${r.payee ? ` an ${r.payee}` : ""} im ${monthLong(r.date)}`;
  if (r.type === "parts") return r.items.map((p) => partText(row.kind, p)).join(", ") || (row.kind === "income" ? "übliche Schwankung" : "nur andere Zahlungstermine");
  if (!trendsKnown) return "für Trends sind es noch zu wenige Monate";
  return r.more ? "kleinere Veränderungen und übliche Schwankungen" : "schwankt wie immer, kein Trend erkennbar";
}

const ROW_NAMES = { income: "Einnahmen", contracts: "Verträge", rest: "Alles Übrige" };
const rowKey = (r) => (r.kind === "category" ? `c${r.category_id ?? "none"}` : r.kind);

/** Was vor einem Jahr übrig blieb, was jetzt übrig bleibt, und alles dazwischen. Ein Klick auf eine Zeile zeigt die Einzelheiten. */
function BalanceCard({ data, active, onSelect, loading }) {
  const b = data.balance;
  const year = b.months === 12;
  const change = b.now_cents - b.before_cents;
  const before = year ? "vor einem Jahr" : `in den ${b.months} Monaten davor`;
  const left = b.now_cents < 0 ? `Dir fehlen ${eur0(-b.now_cents)} im Monat` : `Dir bleiben ${eur0(b.now_cents)} im Monat`;
  const title = Math.abs(change) < 1000 ? `${left}, etwa so viel wie ${before}` : `${left}, ${eur0(Math.abs(change))} ${change > 0 === b.now_cents >= 0 ? "mehr" : "weniger"} als ${before}`;
  const known = data.months_available >= data.trend_months;
  const rows = [{ key: "before", label: year ? "Übrig vor einem Jahr" : "Übrig davor", total: b.before_cents },
    ...b.rows.map((r) => ({ key: rowKey(r), label: ROW_NAMES[r.kind] || r.name, change: r.cents, note: because(r, known), muted: r.kind === "rest" })),
    { key: "now", label: "Übrig jetzt", total: b.now_cents }];
  return html`<${ChartCard} title=${title} term="ueberschuss" loading=${loading}
      subtitle=${`${monthLong(b.from)} bis ${monthLong(data.to)}, verglichen mit ${year ? "dem Jahr" : `den ${b.months} Monaten`} davor. Blau ist gut für dich, Orange kostet dich mehr. Ein Klick zeigt die Einzelheiten.${b.left_out.length ? ` Noch zu neu für den Vergleich: ${listing(b.left_out)}.` : ""}`}
      table=${{ head: ["Posten", "Im Monat", "Grund"], rows: rows.map((r) => [r.label, r.total != null ? eur0(r.total) : signed(r.change, eur0), r.note || ""]) }}>
    <${Waterfall} rows=${rows} active=${active} onSelect=${onSelect} /><//>`;
}

/** Waagerechter Balken von der Mitte aus: nach rechts mehr, nach links weniger. `good`: ob mehr hier gut ist. */
const Difference = ({ value, max, good }) => html`<span class="difference" aria-hidden="true"><i style=${`${value > 0 ? "left" : "right"}:50%;width:${(Math.abs(value) / max) * 48}%;background:${value > 0 === good ? INCOME : EXPENSE}`}></i></span>`;

function Causes({ items, good = false }) {
  const max = Math.max(1, ...items.map((i) => Math.abs(i.value)));
  return html`<ul class="causes">${items.map((i) => html`<li key=${i.key}><div>${i.href ? html`<a href=${i.href}><strong>${i.name}</strong></a>` : html`<strong>${i.name}</strong>`}<span class="hint">${i.note}</span></div>
    <${Difference} value=${i.value} max=${max} good=${good} /><span class="num">${Math.abs(i.value) < 50 ? "gleich" : `${eur0(Math.abs(i.value))} ${i.value > 0 ? "mehr" : "weniger"}`}</span></li>`)}</ul>`;
}

/** „3,4-mal statt 4,8-mal im Monat, je 14 € statt 12 €“ */
function payeeNote(p, d) {
  const now = p.now_count / d.now_months, before = p.before_count / d.before_months;
  const each = (spent, n) => spent / n;
  if (!p.before_count) return `neu, ${decimal1(now)}-mal im Monat für je ${eur0(each(p.now_spent_cents, p.now_count))}`;
  if (!p.now_count) return `vorher ${decimal1(before)}-mal im Monat für je ${eur0(each(p.before_spent_cents, p.before_count))}`;
  const price = [each(p.now_spent_cents, p.now_count), each(p.before_spent_cents, p.before_count)].map(eur0);
  const times = [now, before].map(decimal1);
  return `${times[0]}-mal${times[0] === times[1] ? "" : ` statt ${times[1]}-mal`} im Monat, je ${price[0]}${price[0] === price[1] ? "" : ` statt ${price[1]}`}`;
}

/** Einzelheiten zu einer Zeile aus dem Vergleich oder der Übersicht je Vierteljahr. */
function DetailCard({ data, selected, onSelect, onClose }) {
  const ref = useRef(null);
  useEffect(() => { ref.current?.scrollIntoView({ block: "nearest", behavior: "smooth" }); }, [selected]);
  const row = data.balance?.rows.find((r) => rowKey(r) === selected);
  const close = html`<button class="quiet icon-only" aria-label="Einzelheiten schließen" title="Schließen" onClick=${onClose}><${Icon} name="close" /></button>`;
  const category = selected.startsWith("c") && selected !== "contracts";
  if (!category) {
    const steady = row.kind === "rest";
    const items = row.parts.filter((p) => steady || p.now_cents !== p.before_cents).slice(0, 12).map((p) => ({
      key: p.recurring_id ?? p.category_id ?? p.name, name: p.name, value: p.now_cents - p.before_cents,
      href: p.recurring_id && link("vertraege", { id: p.recurring_id }),
      note: `${eur0(p.now_cents)} statt ${eur0(p.before_cents)}${HOW[row.kind]?.[p.how] ? `, ${HOW[row.kind][p.how]}${p.since && p.how !== "ended" ? ` seit ${sinceMonth(p.since)}` : ""}` : ""}`,
    }));
    return html`<section class="card detail" ref=${ref}><header class="card-head"><div><h2>${ROW_NAMES[row.kind]}: woraus sich der Unterschied zusammensetzt</h2>
        <p>Je Monat, ${steady ? "Kategorien ohne erkennbaren Trend, die größten Unterschiede zuerst." : "die größten Unterschiede zuerst."}</p></div>${close}</header>
      ${items.length ? html`<${Causes} items=${items} good=${row.kind === "income"} />` : html`<p class="empty">Hier hat sich nichts geändert.</p>`}</section>`;
  }
  const d = data.details[selected.slice(1)];
  const name = row?.name || data.quarters?.rows.find((r) => rowKey(r) === selected)?.name;
  const t = d.trend;
  const title = t ? `${name}: ${since(t)} ${eur0(d.now_cents)} statt ${eur0(d.before_cents)} im Monat`
    : d.start == null ? `${name}: ${eur0(d.now_cents)} im Monat` : `${name}: ${eur0(d.now_cents)} statt ${eur0(d.before_cents)} im Monat, kein Trend erkennbar`;
  const text = t ? (row ? "Oben zählt das ganze Jahr, deshalb ist der Unterschied dort meist kleiner." : "")
    : d.start == null ? "" : "Der Unterschied liegt im Bereich dessen, was bei dir von Monat zu Monat schwankt, oder stammt aus einzelnen Käufen.";
  const months = d.months;
  const color = (i) => (t && i >= d.start ? (t.up ? EXPENSE : INCOME) : "var(--baseline)");
  const items = d.payees.filter((p) => p.now_count || p.before_count).map((p) => ({ key: p.name, name: p.name, value: p.now_cents - p.before_cents, note: payeeNote(p, d) }));
  const open = (month) => go("umsaetze", { category: selected.slice(1), period: "custom", from: `${month}-01`, to: monthEnd(`${month}-01`) });
  return html`<section class="card detail" ref=${ref}><header class="card-head"><div><h2>${title}</h2>${text && html`<p>${text}</p>`}</div>${close}</header>
    <div class="two"><div><${ColumnChart} months=${months} height=${230} label=${`${name}: Ausgaben je Monat`} onSelect=${open}
        series=${[{ label: "Ausgaben", color, values: d.values }]} band=${d.band && { low: d.band[0], high: d.band[1] }} marker=${t && { index: d.start, label: since(t) }} />
      ${d.band && html`<p class="hint band-key"><i></i>Dein üblicher Bereich${t ? ` vor ${sinceMonth(t.since)}` : " in der Zeit davor"}: ${eur0(d.band[0])} bis ${eur0(d.band[1])}</p>`}</div>
    <div><h3>${t ? "Woran liegt es?" : "Wo ist es mehr, wo weniger?"}</h3><p class="hint">Je Monat, ohne Verträge</p>${items.length ? html`<${Causes} items=${items} />` : html`<p class="empty">Dafür sind es noch zu wenige Monate.</p>`}</div></div></section>`;
}

// --- Hebel und Hinweise -----------------------------------------------------------------------------

function reason(f) {
  if (f.kind === "new") return `${capital(since({ kind: "new", since: f.since }))} im Schnitt ${decimal1(f.count / f.months)}-mal im Monat für je ${eur0(f.average_cents)}. Vorher gab es das nicht.`;
  if (f.kind === "category") {
    const per = (side) => decimal1(side.count / side.months);
    const what = f.cause === "price" ? `kostet ein Einkauf ${eur0(f.now.average_cents)} statt ${eur0(f.before.average_cents)}`
      : f.cause === "often" ? `sind es ${per(f.now)} statt ${per(f.before)} Einkäufe im Monat` : "ist es deutlich mehr";
    return `${capital(since({ kind: f.cause, since: f.since }))} ${what}. ${eur0(f.limit_cents)} ist der halbe Weg zurück.`;
  }
  if (f.kind === "calm") return `Im Schnitt sind es ${eur0(f.yearly_cents / 12)}. In deinen sechs günstigeren Monaten waren es ${eur0(f.calm_cents)}, das hast du also schon geschafft.`;
  if (f.kind === "payee") return `Im Schnitt ${decimal1(f.count / f.months)}-mal im Monat für je ${eur(f.average_cents)}.`;
  if (f.kind === "contract") return `Neuer Vertrag seit ${sinceMonth(f.since)}, ${eur0(f.yearly_cents)} im Jahr. ${deadline(f.contracts[0])}`;
  if (f.kind === "price") return `Kostet seit ${dateDe(f.price_change.date)} ${cents(f.price_change.to_cents)} statt ${cents(f.price_change.from_cents)}, das sind ${eur0(f.price_change.extra_cents)} mehr im Jahr. ${deadline(f.contracts[0])}`;
  if (f.kind === "similar") {
    return [`${f.contracts.length === 2 ? "Zwei" : f.contracts.length} Verträge in „${f.name}“.`, ...f.contracts.filter((c) => c.price_change)
      .map((c) => `${c.name} kostet seit ${dateDe(c.price_change.date)} ${cents(c.price_change.to_cents)} statt ${cents(c.price_change.from_cents)}.`)].join(" ");
  }
  return `Kostet seit ${f.since_exact ? "" : "mindestens "}${monthLong(f.since)} gleich viel. Ein Vergleich mit anderen Anbietern könnte sich lohnen. ${deadline(f.contracts[0]) || (f.contracts[0].cancel_by ? "" : "Eine Kündigungsfrist ist nicht eingetragen.")}`;
}

function leverTitle(f) {
  if (f.kind === "contract") return `${f.name}: brauchst du das?`;
  if (f.kind === "price") return `${f.name}: nachverhandeln oder wechseln`;
  if (f.kind === "similar") return `${f.name}: reicht eins weniger?`;
  return f.times ? `${f.name}: höchstens ${f.times}-mal im Monat` : `${f.name}: höchstens ${eur0(f.limit_cents)} im Monat`;
}

/** Name eines Hinweises mit Weg zu den Umsätzen oder zum Vertrag. */
const Name = ({ finding: f, data }) => (f.contracts
  ? f.contracts.map((c, i) => html`${i > 0 && (i === f.contracts.length - 1 ? " und " : ", ")}<a key=${c.id} href=${link("vertraege", { id: c.id })}>${c.name}</a>`)
  : html`<a href=${link("umsaetze", { ...(f.payee_key ? { payee: f.payee_key } : { category: f.category_id }), period: "custom", from: f.from || data.from, to: data.to })}>${f.name}</a>`);

const Finding = ({ finding: f, data, children }) => html`<li class="finding"><div class="grow"><span class="finding-name"><${Name} finding=${f} data=${data} /></span><span class="badge">${KINDS[f.kind]}</span>
    <span class="hint">${reason(f)}</span></div>
  <span class="num finding-cost"><strong>${eur0(f.yearly_cents)}</strong><span class="hint">im Jahr</span></span>${children}</li>`;

/** Ein Vorschlag: was tun, was es bringt, warum. */
function Lever({ finding: f, goal, first, onPlan, onEdit, onHide }) {
  const label = f.kind === "contract" ? "Kündigung vormerken" : f.times ? `${f.times}-mal im Monat vormerken` : `${eur0(f.limit_cents)} vormerken`;
  const direct = f.limit_cents != null || f.kind === "contract";
  return html`<article class="card lever"><h3>${leverTitle(f)}</h3>
    <p class="lever-effect">${eur0(f.effect_cents)} <span>im Monat</span></p>
    ${goal && f.earlier_months > 0 && html`<p class="hint">${goal} ${count(f.earlier_months, "Monat", "Monate")} früher</p>`}
    <p>${reason(f)}</p>
    <div class="row">${direct ? html`<button class=${first ? "primary" : ""} onClick=${() => onPlan(f)}>${label}</button>${f.limit_cents != null && html`<button class="quiet" onClick=${() => onEdit(f)}>Anderer Betrag</button>`}`
      : html`<button class=${first ? "primary" : ""} onClick=${() => onEdit(f)}>Will ich ändern</button>`}<button class="quiet" onClick=${() => onHide(f)}>Passt so</button></div></article>`;
}

/** Die Vorschläge in Kurzform für die Übersicht. */
export function SavingsCard() {
  const { data } = useApi("/savings");
  if (!data?.ready || !data.levers.length) return null;
  const sum = data.levers.reduce((total, f) => total + f.effect_cents, 0);
  return html`<section class="card span-12"><header class="card-head"><div><h2>Sparpotenzial</h2><p>${data.levers.length > 1 ? `Zusammen brächten diese Vorschläge ${eur0(sum)} im Monat.` : "Ein Vorschlag aus deinen Ausgaben"}</p></div><a href=${link("sparpotenzial")}>Alles ansehen</a></header>
    <ul class="simple-list">${data.levers.map((f) => html`<li class="finding" key=${f.key}><div class="grow"><span class="finding-name">${leverTitle(f)}</span><span class="hint">${reason(f)}</span></div>
      <span class="num finding-cost"><strong>${eur0(f.effect_cents)}</strong><span class="hint">im Monat</span></span></li>`)}</ul></section>`;
}

// --- Dranbleiben ------------------------------------------------------------------------------------

const planTitle = (p) => (p.limit_cents == null ? `${p.name} kündigen` : p.limit_cents === 0 ? `${p.name}: nichts mehr ausgeben` : `${p.name}: höchstens ${eur0(p.limit_cents)} im Monat`);

const planBadge = (p) => (p.missing ? "Überholt" : !p.done ? "" : p.end_date ? "Läuft aus" : p.recurring_id ? "Erledigt" : "Eingehalten");

function planState(p) {
  const last = p.last_date ? ` Letzte Zahlung am ${dateDe(p.last_date)}.` : "";
  if (p.recurring_id) {
    if (p.missing) return "Den Vertrag hast du unter „Verträge“ gelöscht. Ob noch etwas abgebucht wird, lässt sich hier deshalb nicht mehr sagen.";
    if (p.ended) return `Der Vertrag läuft nicht mehr.${last}`;
    if (p.end_date) return `Läuft noch bis ${dateDe(p.end_date)}. Der Forecast rechnet schon damit.${last}`;
    const now = p.current_cents !== p.before_cents ? `, jetzt ${eur0(p.current_cents / 12)}` : "";
    if (p.limit_cents == null) return `Läuft noch.${last} ${deadline(p)} Erledigt, sobald nichts mehr abgebucht wird.`;
    return `Bisher ${eur0(p.before_cents / 12)} im Monat${now}. ${p.done ? "" : deadline(p)}`;
  }
  if (p.missing) return "Dazu gibt es keine Ausgaben mehr, etwa weil die Umsätze jetzt anders zugeordnet sind.";
  const shown = p.results.slice(-3);
  const results = shown.length ? ` ${shown.length === p.result_count ? "Seitdem" : "Zuletzt"} ${listing(shown.map((r) => `${eur0(r.cents)} im ${monthShort(`${r.month}-01`)}`))}. In ${p.kept_count} von ${count(p.result_count, "Monat", "Monaten")} geschafft.` : "";
  return `Vorher ${eur0(p.before_cents / 12)} im Monat.${results} Diesen Monat bis heute ${eur0(p.month_cents)}.${p.part_of ? ` Gehört zu „${p.part_of}“ und zählt deshalb nicht doppelt.` : ""}`;
}

/** Was es schon gebracht hat, sonst was es bringen würde. */
function PlanValue({ plan: p }) {
  if (p.missing) return null;
  if (!p.recurring_id && p.result_count) {
    const saved = p.total_saved_cents;
    return html`<span class=${`num ${saved > 0 ? "positive" : "muted"}`}><strong>${eur0(Math.abs(saved))}</strong> ${saved >= 0 ? "gespart" : "mehr als vorher"}</span>`;
  }
  return html`<span class=${`num ${p.done || p.part_of ? "muted" : "positive"}`}>${eur0((p.done ? p.saved_cents : p.effect_cents) / 12)} im Monat</span>`;
}

// --- Vierteljahre -----------------------------------------------------------------------------------

const LEVELS = [["less-2", "über 80 € weniger"], ["less-1", "30 bis 80 € weniger"], ["same", "unter 30 € Unterschied"], ["more-1", "30 bis 80 € mehr"], ["more-2", "über 80 € mehr"]];
const levelOf = (value) => (Math.abs(value) < 3000 ? "same" : `${value > 0 ? "more" : "less"}-${Math.abs(value) > 8000 ? 2 : 1}`);

function QuartersCard({ quarters, active, onSelect }) {
  const [all, setAll] = useState(false);
  const shown = all ? quarters.rows : quarters.rows.slice(0, SHOWN_ROWS);
  return html`<section class="card"><header class="card-head"><div><h2>Wo wird es mehr, wo weniger?</h2><p>Ausgaben im Monat gegenüber denselben drei Monaten im Vorjahr. Urlaub und Weihnachten stören den Vergleich so nicht.</p></div></header>
    <div class="table-scroll"><table class="quarters"><thead><tr><th></th>${quarters.periods.map(([from, to]) => html`<th key=${from} title=${`${monthLong(from)} bis ${monthLong(to)}`}>${monthShort(from)} – ${monthShort(to)}</th>`)}<th class="trend">Trend</th></tr></thead>
      <tbody>${shown.map((r) => html`<tr key=${rowKey(r)}><td>${r.kind === "category" ? html`<button class="link" aria-pressed=${active === rowKey(r)} onClick=${() => onSelect(rowKey(r))}>${r.name}</button>` : r.name}</td>
        ${r.values.map((v, i) => html`<td key=${i} class="cell"><span class=${levelOf(v)} title=${signed(v, eur0)}>${levelOf(v) === "same" ? html`<span aria-label="unter 30 Euro Unterschied">·</span>` : signed(v, eur0)}</span></td>`)}
        <td class="trend">${r.trend ? trendText(r.trend) : html`<span class="muted">${r.kind === "category" ? "keiner erkennbar" : ""}</span>`}</td></tr>`)}</tbody></table></div>
    <div class="legend levels">${LEVELS.map(([id, text]) => html`<span key=${id}><i class=${id}></i>${text}</span>`)}</div>
    ${quarters.rows.length > SHOWN_ROWS && html`<button class="quiet small" onClick=${() => setAll(!all)}>${all ? "Weniger zeigen" : `Alle ${quarters.rows.length} zeigen`}</button>`}</section>`;
}

export function Savings() {
  const { data, error, loading, reload } = useApi("/savings");
  const [all, setAll] = useState(false);
  const [dialog, setDialog] = useState(null);
  const [selected, setSelected] = useState(null);
  const [place, setPlace] = useState(null); // unter welcher Karte die Einzelheiten stehen
  if (error && !data) return html`<${Notice} kind="error">${error}<//>`;
  if (!data) return html`<${Spinner} />`;
  const { plans } = data;
  const act = (promise, text, action) => promise.then(() => { toast(text, { action }); return reload(); }, (e) => toast(e.message, { kind: "error" }));
  const hide = (f) => act(api("/savings/hide", { body: { key: f.key } }), "Ausgeblendet, bis sich daran etwas ändert.",
    { label: "Rückgängig", run: () => act(api("/savings/show", { body: { key: f.key } }), "Wieder da.") });
  const remove = (p) => act(api(`/savings/plans/${p.id}`, { method: "DELETE" }), "Nicht mehr vorgemerkt.");
  const plan = (f) => act(api("/savings/plans", { body: { ...targetOf(f, f.contracts?.[0]), limit_cents: f.limit_cents } }),
    f.kind === "contract" ? "Vorgemerkt. Kündigen musst du selbst beim Anbieter." : "Vorgemerkt. Unter „Dranbleiben“ siehst du jeden Monat, ob es klappt.");
  const select = (where) => (key) => { setPlace(where); setSelected(selected === key && place === where ? null : key); };
  const detail = (where) => selected && place === where && html`<${DetailCard} data=${data} selected=${selected} onClose=${() => setSelected(null)} />`;
  const head = html`<${PageHead} title="Sparpotenzial" text="Was sich bei deinen Ausgaben verändert, warum, und was du tun kannst." />`;
  const planned = html`<section class="card"><header class="card-head"><div><h2>Dranbleiben</h2><p>${plans.yearly_cents > 0 ? `Setzt du ${plans.open_count === 1 ? "das" : "alles"} um, bleiben dir ${eur0(plans.yearly_cents / 12)} mehr im Monat.` : "Was du ändern willst und was daraus wird."}</p></div>
      ${plans.yearly_cents > 0 && html`<a href=${link("forecast", { extra: Math.round(plans.yearly_cents / 12) })}>Wirkung im Forecast ansehen</a>`}</header>
    ${plans.items.length ? html`<ul class="simple-list">${plans.items.map((p) => html`<li class="finding" key=${p.id}><div class="grow"><span class="finding-name">${planTitle(p)}</span>${planBadge(p) && html`<span class="badge">${planBadge(p)}</span>`}<span class="hint">${planState(p)}</span></div>
        <${PlanValue} plan=${p} />
        <span class="row">${!p.missing && !(p.done && p.recurring_id) && html`<button class="quiet small" onClick=${() => setDialog(["plan", p])}>Ändern</button>`}<button class="quiet icon-only" title="Nicht mehr vormerken" aria-label=${`${p.name} nicht mehr vormerken`} onClick=${() => remove(p)}><${Icon} name="close" /></button></span></li>`)}</ul>`
      : html`<p class="empty">Noch nichts vorgemerkt. Was du oben vormerkst, kommt hierher.</p>`}</section>`;
  const dialogs = html`${dialog?.[0] === "needs" && html`<${NeedsForm} groups=${data.needs.categories} onClose=${() => setDialog(null)} onSaved=${reload} />`}
    ${dialog?.[0] === "plan" && html`<${PlanForm} plan=${dialog[1]} onClose=${() => setDialog(null)} onSaved=${reload} />`}
    ${dialog?.[0] === "finding" && html`<${PlanForm} finding=${dialog[1]} onClose=${() => setDialog(null)} onSaved=${reload} />`}`;
  if (!data.ready) {
    return html`${head}<section class="card"><p class="empty">Hier steht etwas, sobald ${data.min_months} volle Monate an Umsätzen da sind. Bisher ${data.months_available === 1 ? "ist es einer" : `sind es ${data.months_available}`}. Ältere Umsätze lassen sich über den <a href=${link("import")}>Datei-Import</a> ergänzen.</p></section>
      ${plans.items.length > 0 && planned}${dialogs}`;
  }
  const long = data.findings.length > SHOWN + 1;
  const shown = all || !long ? data.findings : data.findings.slice(0, SHOWN);
  const hidden = data.hidden_count > 0 && html`<button class="quiet small" onClick=${() => act(api("/savings/hidden", { method: "DELETE" }), "Alles wieder da.")}>${count(data.hidden_count, "ausgeblendeten Punkt", "ausgeblendete Punkte")} wieder zeigen</button>`;
  return html`${head}
    ${data.balance && html`<div data-tour="veraenderung"><${BalanceCard} data=${data} active=${place === "balance" ? selected : null} onSelect=${select("balance")} loading=${loading} /></div>`}
    ${detail("balance")}
    <div class="section-title" data-tour="hebel"><h2>Was kannst du tun?</h2>${!data.findings.length && hidden}</div>
    ${data.levers.length ? html`<div class="levers" aria-busy=${loading}>${data.levers.map((f, i) => html`<${Lever} key=${f.key} finding=${f} goal=${data.goal} first=${i === 0} onPlan=${plan} onEdit=${(item) => setDialog(["finding", item])} onHide=${hide} />`)}</div>`
      : html`<section class="card"><p class="empty">Gerade gibt es keinen Vorschlag, der sich lohnt.${data.months_available < data.trend_months ? ` Ob sich etwas dauerhaft ändert, lässt sich erst ab ${data.trend_months} vollen Monaten sagen, bisher sind es ${data.months_available}.` : ""}</p></section>`}
    ${planned}
    ${data.quarters && html`<${QuartersCard} quarters=${data.quarters} active=${place === "quarters" ? selected : null} onSelect=${select("quarters")} />`}
    ${detail("quarters")}
    <div class="grid">
      <${NeedsCard} data=${data} onEdit=${() => setDialog(["needs"])} />
      <${SpendingCard} data=${data} />
    </div>
    ${data.findings.length > 0 && html`<section class="card"><header class="card-head"><div><h2>Weitere Hinweise</h2><p>Hier weiß die Anwendung nicht, ob und wie viel sich sparen lässt. „Passt so“ blendet einen Punkt aus, bis sich daran etwas ändert.</p></div>${hidden}</header>
      <ul class="simple-list">${shown.map((f) => html`<${Finding} key=${f.key} finding=${f} data=${data}><span class="row finding-actions"><button class="small" onClick=${() => setDialog(["finding", f])}>Will ich ändern</button><button class="quiet small" onClick=${() => hide(f)}>Passt so</button></span><//>`)}</ul>
      ${long && html`<button class="quiet small" style="margin-top:8px" onClick=${() => setAll(!all)}>${all ? "Weniger zeigen" : `Alle ${data.findings.length} zeigen`}</button>`}</section>`}
    ${dialogs}`;
}

/** Wohin wie viel Geld fließt, mit Unterkategorien. */
function SpendingCard({ data }) {
  const line = (c) => ({ key: c.category_id, label: c.name, value: c.amount_cents });
  const items = data.needs.categories.map((g) => ({ ...line(g), children: g.lines.length > 1 ? g.lines.map(line) : [] }));
  const open = (item) => go("umsaetze", { category: item.key, period: "custom", from: data.from, to: data.to });
  return html`<${ChartCard} class="span-6" title="Wohin fließt das Geld?" subtitle=${`${eur0(data.expense_cents)} Ausgaben von ${monthLong(data.from)} bis ${monthLong(data.to)}, mit Verträgen`}
      table=${{ head: ["Kategorie", "Betrag", "Im Monat"], rows: data.needs.categories.map((g) => [g.name, eur0(g.amount_cents), eur0(g.amount_cents / data.months)]) }}>
    <${BarList} items=${items} color=${EXPENSE} total=${data.expense_cents} onSelect=${open} limit=${8} /><//>`;
}

const targetOf = (f, contract) => (contract ? { recurring_id: contract.id } : f.payee_key ? { payee_key: f.payee_key } : { category_id: f.category_id });

const NEED_HINTS = { needed: "Nötig", optional: "Verzichtbar", open: "Noch offen" };

function NeedsCard({ data, onEdit }) {
  const parts = NEEDS.map(([id]) => ({ id, ...data.needs[id] }));
  const total = parts.reduce((sum, p) => sum + Math.max(0, p.amount_cents), 0);
  const items = (part) => {
    const positive = part.items.filter((i) => i.amount_cents > 0);
    const rest = positive.slice(4).reduce((sum, i) => sum + i.amount_cents, 0);
    return [...positive.slice(0, 4).map((i) => `${i.name} ${eur0(i.amount_cents)}`), ...(rest ? [`Übriges ${eur0(rest)}`] : [])].join(", ") || "Nichts";
  };
  return html`<section class="card span-6"><header class="card-head"><div><h2>Nötig oder verzichtbar?<${Term} id="verzichtbar" /></h2><p>Du legst je Kategorie fest, was wozu zählt.</p></div><button class="small" onClick=${onEdit}>Festlegen</button></header>
    ${total > 0 && html`<div class="need-bar" aria-hidden="true">${parts.filter((p) => p.amount_cents > 0).map((p) => html`<span key=${p.id} class=${p.id} style=${`flex-grow:${p.amount_cents}${p.id === "optional" ? `;background:${EXPENSE}` : ""}`}></span>`)}</div>`}
    <ul class="simple-list need-list">${parts.map((p) => html`<li key=${p.id}><i class=${p.id} style=${p.id === "optional" ? `background:${EXPENSE}` : ""}></i><span class="grow">${NEED_HINTS[p.id]}<span class="hint">${items(p)}</span></span><span class="num">${eur0(p.amount_cents)}${total > 0 && html`<span class="hint">${percent(Math.max(0, p.amount_cents) / total)}</span>`}</span></li>`)}</ul>
    ${data.uncategorized_count > 0 && html`<p class="hint">${count(data.uncategorized_count, "Umsatz hat", "Umsätze haben")} noch keine Kategorie und können deshalb nicht auffallen. <a href=${link("umsaetze", { category: "none", period: "custom", from: data.from, to: data.to })}>Zuordnen</a></p>`}</section>`;
}

/** Je Kategorie festlegen, was nötig ist. Aufgeführt sind die Kategorien, für die es Ausgaben gab. */
function NeedsForm({ groups, onClose, onSaved }) {
  const [needs, setNeeds] = useState(() => Object.fromEntries(groups.flatMap((g) => g.lines.map((l) => [l.category_id, l.need]))));
  // Gespeichert wird nur, was geändert wurde: `groups` gilt für die Hauptkategorie und alles darunter, `needs` für einzelne.
  const [changed, setChanged] = useState({ groups: {}, needs: {} });
  const { busy, error, submit } = useSubmit(async () => {
    await api("/savings/needs", { method: "PUT", body: changed });
    await onSaved();
    onClose();
  });
  const choose = (lines, need, main) => {
    const values = Object.fromEntries(lines.map((l) => [l.category_id, need]));
    setNeeds((old) => ({ ...old, ...values }));
    setChanged((old) => (main ? { groups: { ...old.groups, [main]: need }, needs: Object.fromEntries(Object.entries(old.needs).filter(([id]) => !(id in values))) }
      : { ...old, needs: { ...old.needs, ...values } }));
  };
  const line = (name, cost, lines, main, child) => html`<tr key=${`${child ? "c" : "g"}${lines[0].category_id}`}><td style=${child ? "padding-left:30px" : "font-weight:600"}>${name}</td><td class="num">${eur0(cost)}</td>
    <td class="actions-cell"><${Segmented} label=${name} value=${lines.every((l) => needs[l.category_id] === needs[lines[0].category_id]) ? needs[lines[0].category_id] : null} onChange=${(need) => choose(lines, need, main)} options=${NEEDS} /></td></tr>`;
  return html`<${Modal} wide title="Nötig oder verzichtbar?" onClose=${onClose} onSubmit=${submit} footer=${html`<button type="button" onClick=${onClose}>Abbrechen</button><button class="primary" disabled=${busy}>Speichern</button>`}>
    <p class="muted">Verzichtbar ist, worüber du frei entscheiden kannst. Ein Klick bei der Hauptkategorie gilt für alles darunter. Die Beträge sind die Ausgaben der letzten Monate.</p>
    <div class="table-scroll"><table><tbody>${groups.flatMap((g) => (g.lines.length === 1 ? [g.lines[0].category_id === g.category_id ? line(g.name, g.amount_cents, g.lines, g.category_id) : line(`${g.name}: ${g.lines[0].name}`, g.amount_cents, g.lines)]
      : [line(g.name, g.amount_cents, g.lines, g.category_id), ...g.lines.map((l) => line(l.name, l.amount_cents, [l], null, true))]))}</tbody></table></div>
    <${FormError} error=${error} /><//>`;
}

/** Zum Ändern vormerken: einen Vertrag kündigen oder einen Höchstbetrag im Monat festlegen. */
function PlanForm({ finding, plan, onClose, onSaved }) {
  const contracts = finding?.contracts || (plan?.recurring_id ? [{ id: plan.recurring_id, name: plan.name, yearly_cents: plan.current_cents, cancel_by: plan.cancel_by }] : []);
  const [id, setId] = useState(contracts[0]?.id);
  const [cancel, setCancel] = useState(plan ? plan.limit_cents == null : finding.kind === "similar");
  const [limit, setLimit] = useState(plan?.limit_cents ?? finding?.limit_cents ?? null);
  const contract = contracts.find((c) => c.id === id);
  const before = contract ? contract.yearly_cents : plan ? plan.current_cents : finding.yearly_cents;
  const name = contract ? contract.name : (plan || finding).name;
  const ends = Boolean(contract) && cancel;
  const effect = ends ? before : limit == null || limit < 0 ? null : before - 12 * limit;
  const { busy, error, submit } = useSubmit(async () => {
    if (!ends && (limit == null || limit < 0)) throw new Error("Bitte einen Betrag eingeben.");
    const limit_cents = ends ? null : limit;
    await (plan ? api(`/savings/plans/${plan.id}`, { method: "PATCH", body: { limit_cents } }) : api("/savings/plans", { body: { ...targetOf(finding, contract), limit_cents } }));
    await onSaved();
    onClose();
    toast(plan ? "Geändert." : "Vorgemerkt.");
  });
  return html`<${Modal} title=${contracts.length > 1 ? "Welches Abo willst du ändern?" : name} onClose=${onClose} onSubmit=${submit} footer=${html`<button type="button" onClick=${onClose}>Abbrechen</button><button class="primary" disabled=${busy}>${plan ? "Speichern" : "Vormerken"}</button>`}>
    ${contracts.length > 1 && html`<${Field} label="Vertrag"><select value=${id} onChange=${(e) => setId(Number(e.target.value))}>${contracts.map((c) => html`<option value=${c.id} key=${c.id}>${c.name}, ${eur0(c.yearly_cents)} im Jahr</option>`)}</select><//>`}
    ${contract && html`<div><${Segmented} label="Was willst du tun?" value=${cancel} onChange=${setCancel} options=${[[true, "Kündigen"], [false, "Weniger zahlen"]]} /></div>`}
    ${ends ? html`<p class="muted">Kündigen musst du selbst beim Anbieter. ${deadline(contract)} Die Seite erkennt, wenn nichts mehr abgebucht wird.</p>`
      : html`<${Field} label="Höchstens im Monat" hint=${`${plan ? "Zuletzt" : "Bisher"} ${contract ? "" : "im Schnitt "}${eur(before / 12)} im Monat, ${eur0(before)} im Jahr`}><${MoneyInput} autofocus key=${id} value=${limit} onChange=${setLimit} /><//>`}
    ${effect > 0 && html`<p>Das bringt <strong>${eur0(effect / 12)} im Monat</strong>, ${eur0(effect)} im Jahr.</p>`}
    <${FormError} error=${error} /><//>`;
}
