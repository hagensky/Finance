// Mein Plan: wo der Haushalt steht, was als Nächstes zu entscheiden ist und was daraus wird.
import { api } from "../api.js";
import { ChartCard, ColumnChart, EXPENSE, INCOME, LineChart, Meter, Shares } from "../charts.js";
import { AccountSelect, Check, Field, FormError, Icon, Modal, MoneyInput, Notice, PageHead, Segmented, Spinner, Term, toast, useStore } from "../components.js";
import {
  count, dateDe, dateShort, decimal1, eur, eur0, html, link, monthLong, monthName, rateDe, signed, today, useApi, useDebounced, useEffect, useState, useSubmit,
} from "../util.js";

const names = (list) => (list.length > 1 ? `${list.slice(0, -1).join(", ")} und ${list[list.length - 1]}` : list[0]);
const months = (from, to) => (Number(to.slice(0, 4)) - Number(from.slice(0, 4))) * 12 + Number(to.slice(5, 7)) - Number(from.slice(5, 7));
const thousand = (cents) => eur0(Math.round(cents / 100000) * 100000);
const send = (path, method, body) => api(`/plan${path}`, { method, body });

// --- Wo stehe ich? ----------------------------------------------------------------------------------

const LEVELS = { good: "Gut", tight: "Knapp", watch: "Beachten", open: "Offen", none: "Noch keine" };
const BAD = { reserve: "Zu klein", fixed: "Sehr viel", month: "Geht nicht auf", debts: "Dringend", goals: "Geht nicht auf" };
const TITLES = { reserve: "Rücklage", fixed: "Fest gebunden", month: "Laufender Monat", debts: "Schulden", goals: "Ziele" };

/** Das Wichtigste in einem Satz. */
function verdict(c) {
  const level = (id) => c[id].level;
  if (level("month") === "bad") return "Jeden Monat geht mehr raus, als reinkommt. Das kommt zuerst.";
  if (c.debts.overdrawn.length) return "Dein Konto ist im Minus. Das auszugleichen bringt am meisten.";
  if (level("reserve") === "bad") return "Dir fehlt noch ein Polster für Notfälle.";
  if (level("fixed") === "bad") return "Ein großer Teil deines Geldes ist schon fest verplant.";
  if (level("debts") === "bad") return "Ein Kredit wird so nicht kleiner. Das kommt zuerst.";
  if (level("goals") === "bad") return "Du stehst solide da. Nur deine Pläne kosten mehr, als du zurücklegst.";
  if (level("month") === "watch") return "Du stehst solide da, legst aber mehr zurück, als übrig bleibt.";
  return Object.values(c).some((x) => x.level === "tight" || x.level === "watch") ? "Du stehst solide da, mit wenigen Baustellen." : "Du stehst gut da.";
}

const specialName = (s) => `${s.bonus ? "Sonderzahlung" : s.name}${s.months.length ? ` im ${names(s.months.map((m) => monthName(`${m}-01`)))}` : ""}`;

const TEXTS = {
  reserve: (c) => (c.level === "open" ? "Wie viel Geld nur für Notfälle liegen bleiben soll, hast du noch nicht festgelegt."
    : `${c.name}: ${eur0(c.saved_cents)} ${c.tenths == null ? "liegen bereit." : `decken ${decimal1(c.tenths / 10)} Monate nötiger Ausgaben. Für dich sind ${c.advised_months} sinnvoll.`}`),
  fixed: (c) => (c.percent == null ? "Dafür fehlen Einnahmen." : `Verträge und Kreditraten brauchen ${eur0(c.fixed_cents)} im Monat, ${c.percent} % deiner Einnahmen.${c.level === "good" ? "" : " Bis etwa die Hälfte bleibt genug Spielraum."}`),
  month: (c) => {
    if (c.level === "open") return "Dafür fehlen Einnahmen.";
    if (c.level === "bad") return `Im Schnitt fehlen ${eur0(-c.free_cents)} im Monat.`;
    if (c.level === "watch") return `Im Schnitt bleiben ${eur0(c.free_cents)} übrig, ${eur0(c.put_away_cents)} legst du zurück. Der Unterschied kommt aus deinem Guthaben${c.empty_on ? `, das so bis ${monthLong(c.empty_on)} reicht` : ""}.`;
    if (c.level === "tight") return `Von den regelmäßigen Einnahmen ${c.left_cents < 0 ? "bleibt nichts" : `bleiben ${eur0(c.left_cents)}`}, ${eur0(c.put_away_cents)} legst du zurück. Die Lücke füllen Sonderzahlungen.`;
    return `Im Schnitt bleiben ${eur0(c.free_cents)} übrig, ${c.put_away_cents ? `${eur0(c.put_away_cents)} davon legst du fest zurück.` : "ein fester Betrag zum Zurücklegen ist nicht eingerichtet."}`;
  },
  debts: (c) => [
    ...c.overdrawn.map((o) => `${o.name} ist mit ${eur0(o.cents)} im Minus. Dispozinsen gehören zu den teuersten.`),
    ...c.loans.map((l) => (l.stuck ? `${l.name}: Die Rate deckt nicht einmal die Zinsen.`
      : `Noch ${eur0(l.debt_cents)} ${l.name} zu ${rateDe(l.rate_millis)}${l.paid_off_on ? `, bis ${monthLong(l.paid_off_on)}` : ""}. Das kostet weitere ${eur0(l.interest_cents)} Zinsen.`)),
    ...c.unknown.map((u) => `Für „${u.name}“ fehlen Zinssatz und Rate, deshalb lässt sich damit nicht rechnen.`),
    ...c.unlinked.map((u) => `An „${u.name}“ zahlst du ${eur0(u.cents)} Rate im Monat, den Kredit dazu kennt Finanzen noch nicht.`)].join(" ") || "Keine Schulden.",
  goals: (c) => {
    if (c.level === "none") return "Worauf sparst du? Ohne Ziel lässt sich nicht sagen, ob das Zurückgelegte reicht.";
    const beside = c.beside_loan ? ` Du sparst außerdem schon dafür, während der Kredit „${c.beside_loan}“ noch läuft.` : "";
    if (!c.names.length) return "Alle Ziele sind erreicht.";
    if (c.planned) return `Nach deinem Plan ist das Geld rechtzeitig da${c.planned.running ? "" : ", sobald jeden Monat der vorgesehene Betrag weggeht"}: ${names(c.planned.goals.map((g) => `${g.name} im ${monthLong(g.reached)}`))}.`;
    if (c.needed_cents > c.monthly_cents) return `${names(c.names)} ${c.names.length > 1 ? "brauchen" : "braucht"} ${eur0(c.needed_cents)} im Monat, dafür zurückgelegt werden ${eur0(c.monthly_cents)}.${beside}`;
    return `${c.level === "good" ? "Das Geld ist rechtzeitig da" : c.level === "bad" ? "Nicht alles ist rechtzeitig zu schaffen" : "Für ein Ziel wird zurzeit nichts zurückgelegt"}: ${names(c.names)}.${beside}`;
  },
};

const Lines = ({ items }) => html`<table class="calc"><tbody>${items.map(([name, cents, strong], i) => html`<tr key=${i} class=${strong ? "sum" : ""}><td>${name}</td><td class="num">${typeof cents === "number" ? eur0(cents) : cents}</td></tr>`)}</tbody></table>`;
const contract = (l) => (l.recurring_id ? html`<a href=${link("vertraege", { id: l.recurring_id })}>${l.name}</a>` : l.account_id ? html`<a href=${link("kredit", { id: l.account_id })}>${l.name}</a>` : l.name);

/** Die Rechnung hinter einem Punkt. */
const CALC = {
  reserve: (c) => html`<${Lines} items=${[...c.lines.map((l) => [l.name, l.cents]), ["Das brauchst du im Monat mindestens", c.needed_cents, true], ["Liegt bereit", c.saved_cents]]} />
    <p class="hint">${c.tenths == null ? "" : `${eur0(c.saved_cents)} ÷ ${eur0(c.needed_cents)} = ${decimal1(c.tenths / 10)} Monate. `}Üblich sind drei bis sechs Monate: mehr, wenn dein Einkommen ausfallen kann oder andere davon leben. Was nötig ist, legst du unter <a href=${link("sparpotenzial")}>Sparpotenzial</a> fest.</p>`,
  fixed: (c) => html`<${Lines} items=${[...c.lines.map((l) => [contract(l), l.cents]), ["Zusammen im Monat", c.fixed_cents, true]]} /><p class="hint">Verträge mit anderem Abstand sind auf den Monat umgerechnet, mit dem heutigen Preis.</p>`,
  month: (c) => html`<${Lines} items=${[...c.lines.map((l) => [l.name, l.cents]), ["Bleibt von den regelmäßigen Einnahmen", c.left_cents, true], ...c.special.map((s) => [`${specialName(s)}, auf den Monat verteilt`, s.cents / 12]), ["Bleibt im Schnitt", c.free_cents, true], ...c.away.map((l) => [html`Zurückgelegt: ${contract(l)}`, -l.cents])]} />
    ${c.once.length > 0 && html`<p class="hint">Nicht eingerechnet, weil so etwas nur einmal vorkam: ${names(c.once.map((o) => `${o.name} (${eur0(o.cents)} im ${monthLong(`${o.month}-01`)})`))}.</p>`}
    <p class="hint">Verträge zählen mit ihrem heutigen Preis, alles andere mit dem Schnitt der letzten vollen Monate. <a href=${link("sparpotenzial")}>Sparpotenzial</a> zeigt dagegen, was im letzten Jahr tatsächlich übrig blieb.</p>`,
  debts: (c) => (c.unlinked.length && !c.loans.length ? html`<p class="hint">Lege unter <a href=${link("konten")}>Konten</a> ein Konto der Art „Kredit“ an und trage Restschuld, Zinssatz und Rate ein. Dann rechnet der Plan damit.</p>`
    : c.loans.length || c.unknown.length ? html`<${Lines} items=${[...c.loans.flatMap((l) => [[html`<a href=${link("kredit", { id: l.account_id })}>${l.name}</a>`, l.debt_cents], ["Rate im Monat", l.payment_cents], ["Zinsen bis zum Ende", l.interest_cents]]), ...c.unknown.map((l) => [contract(l), l.cents])]} />
    <p class="hint">Die Kreditseite zeigt jede einzelne Rate.</p>` : html`<p class="hint">Alle Konten sind im Plus, und es gibt keinen Kredit.</p>`),
  goals: (c) => (c.level === "none" ? html`<p class="hint">Lege unter <a href=${link("sparziele")}>Sparziele</a> an, worauf du sparst, wie viel es sein soll und bis wann.</p>` : html`<${Lines} items=${[...c.lines.map((l) => [`${l.name}${l.missing_cents ? `: es fehlen ${eur0(l.missing_cents)}${l.due ? ` bis ${monthLong(l.due)}` : ", ohne Termin"}` : ": erreicht"}`, l.missing_cents && l.cents ? l.cents : "–"]), ["Nötig im Monat", c.needed_cents, true], ["Die Sparkonten wachsen im Monat um", c.monthly_cents]]} /><p class="hint">Dieselben Zahlen wie unter <a href=${link("sparziele")}>Sparziele</a>.${c.planned ? " Das ist der Stand von heute. Nach deinem Plan bekommen die Ziele mehr, sobald sie an der Reihe sind." : ""}</p>`),
};

function StandCard({ data, onAsk }) {
  const [open, setOpen] = useState(null);
  const checks = Object.fromEntries(data.checks.map((c) => [c.id, c]));
  return html`<section class="card" data-tour="stand"><header class="card-head"><div><h2>${verdict(checks)}</h2><p>Vermögen ${eur0(data.wealth_cents)}${data.debt_cents ? " nach Abzug der Schulden" : ""}, ${eur0(data.month.income_cents)} Einnahmen und ${eur0(data.month.expense_cents)} Ausgaben in einem typischen Monat. Ein Klick zeigt die Rechnung.</p></div></header>
    <ul class="checks">${data.checks.map((c) => html`<li key=${c.id}><button aria-expanded=${open === c.id} onClick=${() => setOpen(open === c.id ? null : c.id)}><span><span class=${`pill ${c.level}`}>${c.level === "bad" ? BAD[c.id] : LEVELS[c.level]}</span></span><strong>${TITLES[c.id]}</strong><span>${TEXTS[c.id](c)}</span><${Icon} name=${open === c.id ? "up" : "down"} /></button>
      ${open === c.id && html`<div class="check-detail">${CALC[c.id](c)}${c.id === "reserve" && data.answers && html`<button class="small" onClick=${onAsk}>Antworten ändern</button>`}</div>`}</li>`)}</ul></section>`;
}

// --- Dein Monat -------------------------------------------------------------------------------------

function MonthCard({ data }) {
  const m = data.month, plan = data.plan;
  const row = (label, hint, rates, wishes, future) => ({ label, hint: future < 0 ? `Es fehlen ${eur0(-future)}.` : hint, parts: [
    ["Fest gebunden", m.contracts_cents, "fixed"], ["Kredit", rates, "rates"], ["Nötiger Alltag", m.everyday_cents, "fixed"],
    ["Freie Wünsche", wishes, "wishes"], ["Zukunft", Math.max(0, future), "future"]].map(([name, cents, color]) => ({ name, cents, color })) });
  const rows = [row("Heute", "", m.rates_cents, m.wishes_cents, m.free_cents)];
  if (plan) {
    const more = plan.future_cents - m.free_cents;
    if (more) rows.push(row("Mit Plan", "", m.rates_cents, m.wishes_cents - more, plan.future_cents));
    if (m.rates_cents && plan.paid_off) rows.push(row(`Nach ${monthLong(plan.paid_off)}`, data.loans.length > 1 ? "Kredite bezahlt" : "Kredit bezahlt", 0, m.wishes_cents - more, plan.future_cents + m.rates_cents));
  }
  const names_ = rows[0].parts.map((p) => p.name);
  return html`<${ChartCard} title="Dein Monat" subtitle=${`Wie sich ${eur0(m.income_cents)} verteilen${m.special_cents ? ", Sonderzahlungen eingerechnet" : ""}. Zukunft ist alles, was du sparst oder zusätzlich tilgst.`}
      table=${{ head: ["", ...names_], rows: rows.map((r) => [r.label, ...r.parts.map((p) => eur0(p.cents))]) }}><${Shares} rows=${rows} /><//>`;
}

// --- Fragen -----------------------------------------------------------------------------------------

function Questions({ data, onSaved, onClose }) {
  const { accounts } = useStore();
  const usable = (a) => !["credit_card", "loan", "depot"].includes(a.type) && !a.archived;
  const a = data.answers;
  const likely = data.goals.find((g) => g.id === a?.reserve_goal_id) || data.goals.find((g) => /notgroschen|notfall|rücklage|reserve|puffer/i.test(g.name));
  const [safe, setSafe] = useState(a ? Boolean(a.income_safe) : null);
  const [others, setOthers] = useState(a ? Boolean(a.dependants) : null);
  const [goal, setGoal] = useState(likely ? String(likely.id) : "");
  const [amount, setAmount] = useState(likely?.amount_cents ?? null);
  const [account, setAccount] = useState((accounts.find((x) => x.type === "savings" && usable(x)) || accounts.find(usable))?.id ?? "");
  const [first, setFirst] = useState(a?.first_goal_id ? String(a.first_goal_id) : "");
  const advised = safe == null || others == null ? null : data.advice.months[`${Number(safe)}${Number(others)}`];
  const suggestion = advised && Math.ceil((advised * data.advice.needed_cents) / 10000) * 10000;
  const { busy, error, submit } = useSubmit(async () => {
    if (safe == null || others == null) throw new Error("Bitte beantworte die ersten beiden Fragen.");
    if (!amount || amount < 0) throw new Error("Bitte einen Betrag über null eingeben.");
    await send("", "PUT", { income_safe: safe, dependants: others, reserve_goal_id: goal ? Number(goal) : null, reserve_cents: amount, account_id: goal ? null : Number(account) || null, first_goal_id: first && first !== goal ? Number(first) : null });
    await onSaved();
    onClose?.();
  });
  const yesNo = [["yes", "Ja"], ["no", "Nein"]];
  const pick = (value) => { setGoal(value); setAmount(data.goals.find((g) => String(g.id) === value)?.amount_cents ?? null); };
  const others_ = data.goals.filter((g) => String(g.id) !== goal);
  const form = html`<div class="stack questions">
    <div class="field"><span class="field-label">Kannst du fest mit deinem Einkommen rechnen?</span><${Segmented} label="Sicheres Einkommen" options=${yesNo} value=${safe == null ? null : safe ? "yes" : "no"} onChange=${(v) => setSafe(v === "yes")} />
      <span class="hint">Ja: unbefristet angestellt, verbeamtet, Rente. Nein: selbständig, befristet, Probezeit.</span></div>
    <div class="field"><span class="field-label">Lebt noch jemand von deinem Einkommen?</span><${Segmented} label="Andere leben davon" options=${yesNo} value=${others == null ? null : others ? "yes" : "no"} onChange=${(v) => setOthers(v === "yes")} />
      <span class="hint">Zum Beispiel Kinder.</span></div>
    <div class="form-grid">
      <${Field} label="Welches Geld ist nur für Notfälle?" hint="Es zählt danach zu keinem anderen Ziel."><select value=${goal} onChange=${(e) => pick(e.target.value)}>${data.goals.map((g) => html`<option key=${g.id} value=${String(g.id)}>Sparziel „${g.name}“</option>`)}<option value="">Neu festlegen</option></select><//>
      <${Field} label="Wie viel soll es sein?" hint="Üblich sind drei bis sechs Monate nötiger Ausgaben."><${MoneyInput} value=${amount} onChange=${setAmount} /><//>
      ${suggestion && amount !== suggestion && html`<div class="full row suggestion"><span>Für dich sinnvoll sind ${advised} Monate zu je ${eur0(data.advice.needed_cents)}, also etwa <strong>${eur0(suggestion)}</strong>.</span><button type="button" class="small" onClick=${() => setAmount(suggestion)}>Übernehmen</button></div>`}
      ${!goal && html`<${Field} label="Auf welchem Konto liegt es?" hint="Am besten auf einem Tagesgeldkonto, an das du jederzeit herankommst."><${AccountSelect} filter=${usable} value=${account} onChange=${setAccount} /><//>`}
      ${others_.length > 0 && html`<${Field} label="Welches Ziel ist dir am wichtigsten?" hint="Bekommt nach der Rücklage zuerst Geld."><select value=${first === goal ? "" : first} onChange=${(e) => setFirst(e.target.value)}><option value="">Das mit dem frühesten Termin</option>${others_.map((g) => html`<option key=${g.id} value=${String(g.id)}>${g.name}</option>`)}</select><//>`}
    </div>
    <${FormError} error=${error} /></div>`;
  if (onClose) return html`<${Modal} title="Fragen zu deinem Plan" onClose=${onClose} onSubmit=${submit} footer=${html`<button type="button" onClick=${onClose}>Abbrechen</button><button class="primary" disabled=${busy}>Speichern</button>`}>${form}<//>`;
  return html`<form class="card" onSubmit=${submit}><header class="card-head"><div><h2>Ein paar kurze Fragen, dann steht dein Plan</h2><p>Das kann Finanzen nicht aus deinen Umsätzen ablesen. Alles lässt sich später ändern.</p></div></header>${form}
    <div class="row" style="margin-top:14px"><button class="primary" disabled=${busy}>Plan erstellen</button></div></form>`;
}

// --- Entscheidungen ---------------------------------------------------------------------------------

/** Überschrift, Begründung, Wirkung und Knöpfe je Vorschlag. */
function describe(s, data) {
  const name = (list) => names(list.map((x) => `„${x}“`));
  switch (s.kind.split(":")[0]) {
    case "balance": return {
      title: "Zuerst muss der Monat aufgehen",
      text: `In einem typischen Monat fehlen ${eur0(s.missing_cents)}.${s.after_cents < s.missing_cents ? ` Auch mit dem Topf für freie Wünsche sind es noch ${eur0(s.after_cents)}.` : ""} Solange das so ist, hilft kein anderer Schritt.`,
      note: "Das meiste holst du bei dem heraus, was jeden Monat fest abgeht: Verträge, Wohnen, Auto. Stimmt eine Zahl nicht, sieh oben bei „Laufender Monat“ in die Rechnung.",
      effect: [eur0(s.missing_cents), "fehlen im Monat"], links: [["vertraege", "Verträge durchgehen"], ["sparpotenzial", "Sparpotenzial ansehen"]] };
    case "reserve": return {
      title: `Die Rücklage auf ${eur0(Math.ceil(s.advised_cents / 10000) * 10000)} erhöhen`,
      text: `${s.advised_months} Monate nötiger Ausgaben zu je ${eur0(s.needed_cents)}. Vorgesehen sind bisher ${eur0(s.target_cents)}.`,
      note: "Bis das Geld beisammen ist, geht es allem anderen vor. Geht danach etwas kaputt, brauchst du keinen teuren Kredit.",
      effect: [eur0(s.advised_cents - s.target_cents), "mehr Polster"], no: "Reicht mir so" };
    case "loan": {
      const loans = names(s.loans.map((l) => l.name));
      const sooner = s.before && s.after ? months(s.after, s.before) : 0;
      const otherwise = s.late && data.drift.goals[s.late.id]; // null: so weiter wie bisher nie
      return {
        title: s.goal ? `Erst ${s.loans.length > 1 ? "die Kredite" : `den Kredit „${loans}“`} bezahlen, dann auf „${s.goal.name}“ sparen` : `${loans} schneller abbezahlen`,
        text: `Was sonst zurückgelegt würde, tilgt ${s.loans.length > 1 ? "die Kredite" : "den Kredit"}${s.near.length ? `, sobald das Geld für ${name(s.near)} beisammen ist` : ""}. Danach ist auch die Rate frei${s.goal ? ` und fließt in „${s.goal.name}“` : ""}. Gespartes bringt weniger Zinsen, als ${s.loans.length > 1 ? "die Kredite kosten" : "der Kredit kostet"}.`,
        note: `${s.late ? `Der Termin ${monthLong(s.late.due)} für „${s.late.name}“ ist ${!otherwise || otherwise > s.late.due ? "auch ohne diesen Schritt nicht zu halten. Bis dahin liegen dann" : "damit nicht zu halten. Bis dahin liegen"} etwa ${eur0(Math.round(s.late.at_due_cents / 10000) * 10000)} bereit. ` : ""}Frag vorher deine Bank: Für vorzeitiges Zurückzahlen eines Ratenkredits darf sie bis zu 1 % verlangen.`,
        effect: [eur0(s.saved_cents), `weniger Zinsen${sooner > 0 ? `, schuldenfrei ${count(sooner, "Monat", "Monate")} früher` : ""}`],
        smaller: s.late, no: s.goal ? `„${s.goal.name}“ ist mir wichtiger` : "Nicht für mich" };
    }
    case "pot": return {
      title: `Ein Topf für alles, was Spaß macht: ${eur0(s.limit_cents)} im Monat`,
      text: `${names(s.names)} ${s.names.length > 1 ? "und Ähnliches kosten" : "kostet"} im Schnitt ${eur0(s.average_cents)}. In deinen ${s.calm_months === 6 ? "sechs" : s.calm_months} ruhigeren Monaten waren es ${eur0(s.calm_cents)}${s.suggested_cents < s.calm_cents ? ". Damit der Monat aufgeht, muss es noch weniger sein" : ", das hast du also schon geschafft"}.`,
      note: `Statt vieler Budgets siehst du nur noch eine Zahl: etwa ${eur0(s.week_cents)} in der Woche. Wofür, ist egal.`,
      effect: [eur0(s.effect_cents), "mehr Zukunft im Monat"], amount: true, no: "Nicht für mich" };
    case "spare": return {
      title: `${eur0(s.amount_cents)} liegen ohne Aufgabe herum`,
      text: `Auf deinen Konten ist mehr, als du für einen Monat (${eur0(s.buffer_cents)}), für Notfälle und für das schon Gesparte brauchst.`,
      note: s.targets.length ? `Nach deiner Reihenfolge: ${names(s.targets.slice(0, 3).map((t) => `${eur0(t.cents)} ${targetText(t)}`))}.` : "",
      effect: [eur0(s.amount_cents), "einmalig"], no: "Soll liegen bleiben" };
    case "payday": return {
      title: "Am Tag nach dem Gehalt geht alles von selbst weg",
      text: "Zukunft zuerst: ein Dauerauftrag direkt nach dem Gehalt statt „was am Monatsende übrig ist“. Sonderzahlungen bekommen vorher eine Aufgabe.",
      note: "Eingerichtet wird das bei deiner Bank. Finanzen nennt dir Betrag, Konto und Tag und prüft, ob es läuft.",
      effect: ["1-mal", "einrichten, danach läuft es"], payday: true, no: "Nicht für mich" };
    default: return {
      title: s.expected ? `„${s.name}“ auf ${monthLong(s.expected)} verschieben` : `„${s.name}“ kleiner planen`,
      text: `Bis ${monthLong(s.due)} liegen etwa ${eur0(s.at_due_cents)} von ${eur0(s.amount_cents)} bereit. ${s.expected ? `Mit allen Schritten ist das Geld im ${monthLong(s.expected)} beisammen${s.drift && s.drift > s.expected ? `, ohne sie erst im ${monthLong(s.drift)}` : ""}.` : `Auch in zehn Jahren kommt so nicht genug zusammen.`}`,
      note: "Ein ehrlicher Termin ist besser als einer, der jeden Monat Druck macht.",
      effect: s.expected ? [count(months(s.due, s.expected), "Monat", "Monate"), "später als gewünscht"] : ["–", ""], move: Boolean(s.expected), smaller: { id: s.goal_id, name: s.name }, no: "Termin behalten" };
  }
}

function targetText(t) {
  if (t.target === "loan") return `als Sondertilgung für „${t.name}“`;
  if (t.target === "depot") return "ins Depot, falls du es lange nicht brauchst";
  if (t.target === "cash") return "zum Ausgleichen des Kontos";
  return t.name ? `für „${t.name}“ (${t.account})` : "auf ein Sparkonto";
}

function Decisions({ data, act, setDialog }) {
  const { open, decided } = data;
  const words = ["Nichts zu entscheiden", open[0]?.kind === "balance" ? "Eins nach dem anderen" : "Eine Entscheidung", "Zwei Entscheidungen, in dieser Reihenfolge", "Drei Entscheidungen, in dieser Reihenfolge"];
  const decide = (s, accepted, amount) => act(send(`/decisions/${s.kind}`, "PUT", { accepted, amount_cents: amount ?? null }), accepted ? "Beschlossen." : "Gut, dann bleibt es dabei.");
  const yes = (s, d) => {
    if (d.payday) return setDialog(["payday", s]);
    if (s.kind === "reserve") return setDialog(["questions"]);
    if (d.move) return moveGoal(s, data, act);
    return decide(s, true, s.kind === "pot" ? s.limit_cents : null);
  };
  return html`<section class="card" data-tour="entscheidungen"><header class="card-head"><div><h2>${words[open.length]}</h2><p>${open.length ? `Mehr braucht es nicht. Alles andere darf so bleiben.${data.more ? ` ${count(data.more, "weiterer Punkt folgt", "weitere Punkte folgen")}, wenn das entschieden ist.` : ""}` : "Alles ist entschieden. Jetzt heißt es dranbleiben."}</p></div></header>
    ${open.length > 0 && html`<ol class="decisions">${open.map((s, i) => { const d = describe(s, data); return html`<li key=${s.kind}><span class="step" aria-hidden="true">${i + 1}</span>
      <div><h3>${d.title}</h3><p>${d.text}</p>${d.note && html`<p class="hint">${d.note}</p>`}
        <div class="row">${d.links?.map(([page, label]) => html`<a class="button" key=${page} href=${link(page)}>${label}</a>`)}${!d.links && (d.move || d.effect[0] !== "–") && html`<button class="primary" onClick=${() => yes(s, d)}>${d.payday ? "Beträge anzeigen" : d.move ? "Termin übernehmen" : "So machen"}</button>`}
          ${d.amount && html`<button onClick=${() => setDialog(["pot", s])}>Anderer Betrag</button>`}
          ${d.smaller && html`<button onClick=${() => setDialog(["smaller", d.smaller.id])}>„${d.smaller.name}“ kleiner planen</button>`}
          ${d.no && html`<button class="quiet" onClick=${() => decide(s, false)}>${d.no}</button>`}</div></div>
      <div class="decision-effect"><strong>${d.effect[0]}</strong><span>${d.effect[1]}</span></div></li>`; })}</ol>`}
    ${decided.length > 0 && html`<h3 class="decided-title">Entschieden</h3><ul class="simple-list">${decided.map((s) => html`<${Decided} key=${s.kind} s=${s} data=${data} act=${act} setDialog=${setDialog} />`)}</ul>`}</section>`;
}

function Decided({ s, data, act, setDialog }) {
  const kind = s.kind.split(":")[0];
  const no = s.state === "declined";
  const goal = kind === "date" && data.goals.find((g) => String(g.id) === s.kind.split(":")[1]);
  const title = { reserve: "Größere Rücklage", loan: "Kredite vor den Zielen bezahlen", pot: no ? "Ein Topf für freie Wünsche" : `Topf für freie Wünsche: ${eur0(s.limit_cents ?? s.chosen_cents)} im Monat`,
    spare: "Geld ohne Aufgabe einsetzen", payday: "Dauerauftrag am Tag nach dem Gehalt", date: `Termin für „${goal?.name || "ein gelöschtes Ziel"}“ ändern` }[kind];
  const state = no ? "Nicht übernommen, zählt unten nicht mit." : kind === "loan" ? loanState(s, data)
    : kind === "pot" ? `${s.effect_cents ? `Bringt ${eur0(s.effect_cents)} im Monat gegenüber dem bisherigen Schnitt.` : "Du liegst im Schnitt schon darunter."}`
    : kind === "payday" ? paydayState(s)
    : kind === "spare" ? (s.amount_cents ? `Noch nicht eingesetzt. Vorgesehen sind ${names(s.targets.slice(0, 3).map((t) => `${eur0(t.cents)} ${targetText(t)}`))}.` : "Erledigt.") : "";
  return html`<li class="finding"><div class="grow"><span class="finding-name">${title}</span>${state && html`<span class="hint">${state}</span>`}</div>
    <span class="row">${kind === "pot" && !no && html`<button class="quiet small" onClick=${() => setDialog(["pot", s])}>Ändern</button>`}${kind === "payday" && !no && s.amounts && html`<button class="quiet small" onClick=${() => setDialog(["payday", s])}>Beträge</button>`}
      <button class="quiet small" onClick=${() => act(send(`/decisions/${s.kind}`, "DELETE"), "Wieder offen.")}>Zurücknehmen</button></span></li>`;
}

function loanState(s, data) {
  const saved = s.saved_cents > 0 && eur0(s.saved_cents);
  if (s.after) return `Schuldenfrei im ${monthLong(s.after)}${saved ? `, ${saved} weniger Zinsen` : ""}.`;
  if (s.loans) return `Auch in zehn Jahren ist noch nicht alles abbezahlt.${saved ? ` Bis dahin sparst du ${saved} Zinsen.` : ""}`;
  return data.loans.length ? "Zurzeit gibt es keinen Kredit, bei dem sich schnelleres Abbezahlen lohnt." : "Alles bezahlt.";
}

function paydayState(s) {
  const now = `Zurzeit gehen fest ${eur0(s.current_cents ?? 0)} im Monat weg, vorgesehen sind ${eur0(s.wanted_cents ?? 0)}.`;
  switch (s.status) {
    case "running": return "Läuft: Jeden Monat geht der vorgesehene Betrag weg.";
    case "more": return `Läuft, aber mit mehr, als deine regelmäßigen Einnahmen hergeben. ${now}`;
    case "elsewhere": return `Noch geht das Geld woanders hin. Vorgesehen sind ${eur0(s.amounts[0].standing_cents)} ${targetText(s.amounts[0])}.`;
    case "less": return `Noch nicht zu sehen. ${now}`;
    default: return "Zurzeit gibt es nichts einzurichten.";
  }
}

const goalBody = (goal, changes) => ({ name: goal.name, amount_cents: goal.amount_cents, target_date: goal.target_date || null, account_id: goal.account_id, ...changes });
const moveGoal = (s, data, act) => act(api(`/goals/${s.goal_id}`, { method: "PUT", body: goalBody(data.goals.find((g) => g.id === s.goal_id), { target_date: s.expected }) }), `„${s.name}“ ist jetzt für ${monthLong(s.expected)} geplant.`);

// --- Dialoge ----------------------------------------------------------------------------------------

function PotForm({ s, average, onClose, onSaved }) {
  const [limit, setLimit] = useState(s.limit_cents ?? s.chosen_cents);
  const { busy, error, submit } = useSubmit(async () => {
    if (limit == null || limit < 0) throw new Error("Bitte einen Betrag eingeben.");
    await send("/decisions/pot", "PUT", { accepted: true, amount_cents: limit });
    await onSaved();
    onClose();
  });
  return html`<${Modal} title="Topf für freie Wünsche" onClose=${onClose} onSubmit=${submit} footer=${html`<button type="button" onClick=${onClose}>Abbrechen</button><button class="primary" disabled=${busy}>Beschließen</button>`}>
    <div class="stack"><${Field} label="Höchstens im Monat" hint=${`Bisher sind es im Schnitt ${eur0(average)}.${s.calm_cents ? ` In deinen ruhigeren Monaten waren es ${eur0(s.calm_cents)}.` : ""}`}><${MoneyInput} autofocus value=${limit} onChange=${setLimit} /><//>
    ${limit > 0 && html`<p>Das sind etwa <strong>${eur0((limit * 12) / 52)} in der Woche</strong>${average > limit ? html` und <strong>${eur0(average - limit)}</strong> mehr für die Zukunft im Monat` : ""}.</p>`}<${FormError} error=${error} /></div><//>`;
}

/** Zeigt beim Eingeben, wann ein Ziel mit einem kleineren Betrag erreicht wäre. */
function SmallerGoal({ goal, onClose, onSaved }) {
  const [amount, setAmount] = useState(goal.amount_cents);
  const settled = useDebounced(amount);
  const { data } = useApi(settled > 0 ? `/plan/preview?goal_id=${goal.id}&amount_cents=${settled}` : null);
  const [full, setFull] = useState(null);
  useEffect(() => { api("/goals").then((g) => setFull(g.goals.find((x) => x.id === goal.id)), () => {}); }, []);
  const { busy, error, submit } = useSubmit(async () => {
    if (!amount || amount < 0) throw new Error("Bitte einen Betrag über null eingeben.");
    await api(`/goals/${goal.id}`, { method: "PUT", body: goalBody(full, { amount_cents: amount }) });
    await onSaved();
    onClose();
  });
  return html`<${Modal} title=${`„${goal.name}“ kleiner planen`} onClose=${onClose} onSubmit=${submit} footer=${html`<button type="button" onClick=${onClose}>Abbrechen</button><button class="primary" disabled=${busy || !full}>Betrag übernehmen</button>`}>
    <div class="stack"><${Field} label="Betrag" hint=${`Bisher geplant: ${eur0(goal.amount_cents)}${full?.target_date ? `, gewünscht bis ${monthLong(full.target_date)}` : ""}`}><${MoneyInput} autofocus value=${amount} onChange=${setAmount} /><//>
    <p aria-live="polite">${!(settled > 0) || !data ? "" : data.expected ? html`Das Geld wäre im <strong>${monthLong(data.expected)}</strong> beisammen.` : "So ist es in dreißig Jahren nicht zu erreichen."}</p><${FormError} error=${error} /></div><//>`;
}

function PaydayDialog({ s, onClose, act }) {
  const day = s.day && Number(s.day.slice(8));
  const first = s.amounts[0];
  return html`<${Modal} title="Am Tag nach dem Gehalt" wide onClose=${onClose} footer=${html`<button type="button" onClick=${onClose}>Schließen</button>${s.state === "open" && html`<button class="primary" onClick=${() => act(send("/decisions/payday", "PUT", { accepted: true }), "Finanzen prüft ab jetzt, ob es läuft.").then(onClose)}>Mache ich so</button>`}`}>
    <div class="stack"><p>${day ? html`Richte bei deiner Bank Daueraufträge für den <strong>${day}. jedes Monats</strong> ein.` : "Richte bei deiner Bank Daueraufträge für den Tag nach dem Gehalt ein."} Zurzeit legst du fest ${eur0(s.current_cents)} im Monat zurück.</p>
      <div class="table-scroll"><table><thead><tr><th>Ab</th><th class="num">Im Monat</th><th>Wohin</th></tr></thead><tbody>
        ${s.deposit_cents > 0 && html`<tr><td>wie bisher</td><td class="num">${eur0(s.deposit_cents)}</td><td>ins Depot</td></tr>`}
        ${s.amounts.map((a, i) => html`<tr key=${i}><td>${i ? monthLong(a.from) : "sofort"}</td><td class="num"><strong>${eur0(a.standing_cents)}</strong></td><td>${targetText(a)}</td></tr>`)}</tbody></table></div>
      ${first?.standing_cents === 0 && html`<p class="hint">Von den regelmäßigen Einnahmen bleibt nach Ausgaben und Depot nichts übrig. Zurücklegen lassen sich nur die Sonderzahlungen.</p>`}
      ${s.special.length > 0 && html`<div><h3>Sonderzahlungen</h3><p>Sie stecken nicht im Dauerauftrag, damit er auch ohne sie aufgeht. Überweise sie, sobald sie da sind, an dasselbe Ziel:</p><${Lines} items=${s.special.map((x) => [specialName(x), x.cents])} /></div>`}
      ${s.amounts.some((a) => a.target === "loan") && html`<p class="hint">Nach einer Sondertilgung trägst du beim Kreditkonto den neuen Stand ein, falls deine Bank ihn nicht selbst meldet.</p>`}</div><//>`;
}

function AssumptionsForm({ data, onClose, onSaved }) {
  const a = data.assumptions;
  const [growth, setGrowth] = useState(a.growth_permille / 10);
  const [rest, setRest] = useState(a.rest_to_depot);
  const [year, setYear] = useState(a.stop_year ?? "");
  const [pension, setPension] = useState(a.pension_cents || null);
  const { busy, error, submit } = useSubmit(async () => {
    await send("/assumptions", "PUT", { growth_permille: Math.round(Number(growth) * 10), rest_to_depot: rest, stop_year: year ? Number(year) : null, pension_cents: pension || 0 });
    await onSaved();
    onClose();
  });
  return html`<${Modal} title="Annahmen ändern" onClose=${onClose} onSubmit=${submit} footer=${html`<button type="button" onClick=${onClose}>Abbrechen</button><button class="primary" disabled=${busy}>Speichern</button>`}>
    <div class="stack"><${Field} label=${`Wertzuwachs im Depot: ${decimal1(Number(growth))} % im Jahr`} hint="Über der Preissteigerung. Niemand kennt ihn, und es kann auch jahrelang bergab gehen. Mit 0 % rechnest du am vorsichtigsten."><input type="range" min="0" max="10" step="0.5" value=${growth} onInput=${(e) => setGrowth(e.target.value)} /><//>
      <${Check} label="Was nach den Zielen übrig bleibt, geht ins Depot" hint="Sonst bleibt es ohne Zinsen auf dem Konto." checked=${rest} onChange=${(e) => setRest(e.target.checked)} />
      <div class="form-grid"><${Field} label="Ab wann möchtest du nicht mehr arbeiten?" hint="Optional, zum Beispiel 2050"><input type="number" min=${Number(today().slice(0, 4)) + 1} max="2200" value=${year} onInput=${(e) => setYear(e.target.value)} /><//>
      <${Field} label="Rente im Monat ab dann" hint="Aus deiner Renteninformation, nach Abzügen"><${MoneyInput} value=${pension} onChange=${setPension} /><//></div><${FormError} error=${error} /></div><//>`;
}

// --- Was daraus wird --------------------------------------------------------------------------------

function OutlookCard({ data, onEdit }) {
  const { drift, plan, days, assumptions: a } = data;
  const last = days.length - 1;
  const goals = Object.entries(data.goal_names);
  // Vergleichen lässt sich nur, wenn in beiden Fällen dasselbe gekauft wird.
  const gain = goals.every(([id]) => Boolean(drift.goals[id]) === Boolean(plan.goals[id])) ? plan.wealth[last] - drift.wealth[last] : 0;
  const at = (iso) => (iso ? `${iso.slice(5, 7)}.${iso.slice(0, 4)}` : "nicht absehbar");
  const future = (x) => `${eur0(x.future_cents)}${x.future_percent > 0 ? ` (${x.future_percent} %)` : ""}`;
  const rows = [
    ...(data.loans.length ? [["Schuldenfrei", at(drift.paid_off), at(plan.paid_off)], ["Zinsen bis dahin", eur0(drift.interest_cents), eur0(plan.interest_cents)]] : []),
    ...goals.map(([id, name]) => [name, at(drift.goals[id]), at(plan.goals[id])]),
    ["Für die Zukunft im Monat", future(drift), future(plan)],
    [`Vermögen ${days[last].slice(0, 4)}`, thousand(drift.wealth[last]), thousand(plan.wealth[last])]];
  const series = [["Mit Plan", INCOME, plan], ["So weiter", "var(--muted-series)", drift]].map(([label, color, s]) => ({ label, color, points: days.map((date, i) => ({ date, value: s.wealth[i] })) }));
  const assume = `Angenommen: Einnahmen und Preise wie heute, ${a.growth_permille ? `${decimal1(a.growth_permille / 10)} % Wertzuwachs im Jahr im Depot` : "kein Wertzuwachs im Depot"}, Konten ohne Zinsen, jedes Ziel wird einmal gekauft, sobald das Geld da ist.`;
  const r = data.retirement;
  const later = (x) => {
    const there = x.wealth_cents + x.debt_cents, debts = x.debt_cents > 0;
    const owed = debts ? ` und noch ${thousand(x.debt_cents)} Schulden offen` : "";
    if (there <= 0) return `wäre dann nichts mehr da${owed}`;
    const long = x.years == null ? "länger als 60 Jahre" : x.years ? count(x.years, "Jahr", "Jahre") : "nicht einmal ein Jahr";
    return `wären dann ${thousand(there)} da${owed}. ${x.monthly_cents ? `Bei ${eur0(x.monthly_cents)} Entnahme im Monat${r.pension_cents ? " zusätzlich zur Rente" : ""} reicht das ${long}${debts ? ", die Kreditraten eingerechnet" : ""}`
      : debts ? `Die Rente deckt deine Ausgaben ohne die Kreditraten. Mit ihnen reicht das ${long}` : "Die Rente deckt deine Ausgaben schon allein"}`;
  };
  return html`<${ChartCard} class="outlook-card" title=${gain >= 100000 ? `In zehn Jahren rund ${thousand(gain)} mehr` : "Was in zehn Jahren daraus wird"} subtitle=${`${assume}${data.open.length + data.more ? " Noch offene Vorschläge sind eingerechnet." : ""}`}
      legend=${series} actions=${html`<button class="small" onClick=${onEdit}>Annahmen ändern</button>`}
      table=${{ head: ["Jahresende", "So weiter", "Mit Plan"], rows: days.map((d, i) => [d, i]).filter(([d]) => d.slice(5, 7) === "12").map(([d, i]) => [d.slice(0, 4), eur0(drift.wealth[i]), eur0(plan.wealth[i])]) }}>
    <div class="two outlook"><div class="table-scroll"><table><thead><tr><th></th><th class="num">So weiter</th><th class="num">Mit Plan</th></tr></thead><tbody>${rows.map(([name, before, after]) => html`<tr key=${name}><td>${name}</td><td class="num">${before}</td><td class="num"><strong>${after}</strong></td></tr>`)}</tbody></table></div>
      <${LineChart} dates=${days} series=${series} height=${290} axis="years" endLabels fromZero label="Vermögen in den nächsten zehn Jahren" formatX=${monthLong} /></div>
    ${r && html`<p class="outlook-later"><strong>Ab ${r.year} nicht mehr arbeiten:</strong> So weiter ${later(r.drift)}. Mit Plan ${later(r.plan)}. Steuern und Krankenkasse sind nicht berücksichtigt.</p>`}<//>`;
}

// --- Topf -------------------------------------------------------------------------------------------

const PURCHASES = 6;

function PotCard({ pot, act, onEdit }) {
  const [all, setAll] = useState(false);
  const left = pot.limit_cents - pot.spent_cents;
  const month = monthName(`${pot.month}-01`);
  const progress = Number(today().slice(8)) / Number(pot.month_end.slice(8));
  const shown = all ? pot.purchases : pot.purchases.slice(0, PURCHASES);
  const toggle = (p) => act(send(`/pot/${p.id}`, p.counts ? "PUT" : "DELETE"), p.counts ? "Zählt nicht mehr zu den freien Wünschen." : "Zählt wieder mit.");
  return html`<section class="card" data-tour="topf"><header class="card-head"><div><h2>${left >= 0 ? `Im ${month} sind noch ${eur0(left)} im Topf` : `Der Topf ist im ${month} um ${eur0(-left)} überzogen`}</h2>
      <p>${eur0(pot.spent_cents)} von ${eur0(pot.limit_cents)} für freie Wünsche ausgegeben.${pot.month_count ? ` Seit du ihn beschlossen hast, hat es in ${pot.kept_count} von ${count(pot.month_count, "vollem Monat", "vollen Monaten")} geklappt.` : ""}</p></div><button class="small" onClick=${onEdit}>Betrag ändern</button></header>
    <${Meter} spent=${pot.spent_cents} limit=${Math.max(1, pot.limit_cents)} progress=${progress} />
    <div class="two pot"><div><h3>Die letzten Monate</h3><${ColumnChart} months=${pot.history.map((h) => h.month)} height=${210} label="Freie Wünsche je Monat" band=${{ low: 0, high: pot.limit_cents }}
        series=${[{ label: "Freie Wünsche", color: (i) => (pot.history[i].cents > pot.limit_cents ? EXPENSE : INCOME), values: pot.history.map((h) => h.cents) }]} /><p class="hint band-key"><i></i>Topf von ${eur0(pot.limit_cents)}. Blau: hat gereicht, Orange: war mehr.</p></div>
      <div><h3>Was dazu zählt<${Term} id="topf" /></h3>${shown.length ? html`<ul class="simple-list">${shown.map((p) => html`<li key=${p.id} class=${p.counts ? "" : "skipped"}><time>${dateShort(p.date)}</time><span class="grow">${p.name || p.category}</span><span class="num">${eur(p.cents)}</span><button class="quiet small" onClick=${() => toggle(p)}>${p.counts ? "Zählt nicht" : "Zählt mit"}</button></li>`)}</ul>` : html`<p class="empty">In diesem und im letzten Monat nichts.</p>`}
        ${pot.purchases.length > PURCHASES && html`<button class="quiet small" onClick=${() => setAll(!all)}>${all ? "Weniger zeigen" : `Alle ${pot.purchases.length} zeigen`}</button>`}</div></div></section>`;
}

/** Für die Übersicht: eine einzige Zahl, bis wohin diese Woche gut ist. */
export function PlanCard() {
  const { data } = useApi("/plan/week");
  if (!data?.set_up) return null;
  const review = data.review_due && html`<p class="hint">Es ist Zeit für einen Blick auf deinen Plan.</p>`;
  if (!data.active) return data.review_due ? html`<section class="card span-12"><header class="card-head"><h2>Mein Plan</h2><a href=${link("plan")}>Zum Plan</a></header>${review}</section>` : null;
  const left = data.week_cents - data.week_spent_cents, rest = data.limit_cents - data.spent_cents;
  const month = monthName(`${data.month}-01`);
  return html`<section class="card span-12 week"><header class="card-head"><h2>Diese Woche frei</h2><a href=${link("plan")}>Zum Plan</a></header>
    <div class="week-line"><div class=${`hero ${left < 0 ? "negative" : ""}`}>${eur0(Math.max(0, left))}</div>
      <div><p>${left >= 0 ? `für alles, was Spaß macht, bis ${dateShort(data.week_to)}` : `Diese Woche waren es ${eur0(-left)} mehr als vorgesehen.`}</p>
        <p class="hint">${rest >= 0 ? `Im ${month} sind noch ${eur0(rest)} von ${eur0(data.limit_cents)} im Topf.` : `Der Topf im ${month} ist um ${eur0(-rest)} überzogen.`}${data.latest && data.latest < today() ? ` Umsätze bis ${dateDe(data.latest)}.` : ""}</p>${review}</div></div></section>`;
}

function ReviewCard({ review: r, onDone }) {
  const change = (before, now) => `${eur0(now)} (${signed(now - before, eur0)})`;
  return html`<section class="card review-card"><header class="card-head"><div><h2>Seit dem letzten Blick am ${dateDe(r.since)}</h2><p>Einmal im Vierteljahr reicht. Passt noch alles, bist du in zwei Minuten fertig.</p></div><button class="primary" onClick=${onDone}>Angesehen</button></header>
    <${Lines} items=${[["Vermögen", change(r.wealth_before_cents, r.wealth_cents)], ...(r.debt_before_cents ? [["Schulden", change(r.debt_before_cents, r.debt_cents)]] : []),
      ...(r.month_count ? [["Topf für freie Wünsche", `in ${r.kept_count} von ${count(r.month_count, "Monat", "Monaten")} gereicht`]] : [])]} />
    ${r.rising.length > 0 && html`<p class="hint">Gestiegen sind seitdem: ${names(r.rising)}. <a href=${link("sparpotenzial")}>Woran es liegt</a></p>`}</section>`;
}

export function Plan() {
  const { data, error, loading, reload } = useApi("/plan");
  const [dialog, setDialog] = useState(null);
  if (error && !data) return html`<${Notice} kind="error">${error}<//>`;
  if (!data) return html`<${Spinner} />`;
  const head = html`<${PageHead} title="Mein Plan" text="Wo du stehst, was du als Nächstes entscheiden kannst und was daraus wird." />`;
  if (!data.ready) {
    return html`${head}<section class="card"><p class="empty">Für einen Plan braucht es ${data.min_months} volle Monate mit Einnahmen und Ausgaben. Bisher ${data.months_available ? (data.months_available === 1 ? "ist es einer" : `sind es ${data.months_available}`) : "ist noch keiner vollständig"}. Ältere Umsätze lassen sich über den <a href=${link("import")}>Datei-Import</a> ergänzen.</p></section>`;
  }
  const act = (promise, text) => promise.then(() => { toast(text); return reload(); }, (e) => toast(e.message, { kind: "error" }));
  const ask = !data.answers || !data.answers.reserve_goal_id;
  const close = () => setDialog(null);
  const goal = dialog?.[0] === "smaller" && data.goals.find((g) => g.id === dialog[1]);
  return html`${head}<div class="stack-large" aria-busy=${loading}>
    ${data.review && !ask && html`<${ReviewCard} review=${data.review} onDone=${() => act(send("/checked", "POST"), "Bis in drei Monaten.")} />`}
    ${ask && html`<${Questions} data=${data} onSaved=${reload} />`}
    <${StandCard} data=${data} onAsk=${() => setDialog(["questions"])} />
    <${MonthCard} data=${data} />
    ${!ask && html`<${Decisions} data=${data} act=${act} setDialog=${setDialog} />
      <${OutlookCard} data=${data} onEdit=${() => setDialog(["assumptions"])} />
      ${data.pot?.active && html`<${PotCard} pot=${data.pot} act=${act} onEdit=${() => setDialog(["pot", { limit_cents: data.pot.limit_cents }])} />`}`}</div>
    ${dialog?.[0] === "questions" && html`<${Questions} data=${data} onSaved=${reload} onClose=${close} />`}
    ${dialog?.[0] === "pot" && html`<${PotForm} s=${dialog[1]} average=${data.month.wishes_cents} onSaved=${reload} onClose=${close} />`}
    ${dialog?.[0] === "payday" && html`<${PaydayDialog} s=${dialog[1]} act=${act} onClose=${close} />`}
    ${dialog?.[0] === "assumptions" && html`<${AssumptionsForm} data=${data} onSaved=${reload} onClose=${close} />`}
    ${goal && html`<${SmallerGoal} goal=${goal} onSaved=${reload} onClose=${close} />`}`;
}
