import { api } from "../api.js";
import { AccountSelect, CategorySelect, Field, FormError, Icon, Modal, Notice, PageHead, SignedMoneyInput, Spinner, Stat, confirmAction, toast } from "../components.js";
import { INTERVALS, addDays, count, dateDe, eur, eur0, html, link, replaceRoute, signed, today, useApi, useForm, useState, useSubmit } from "../util.js";

export function Contracts({ params }) {
  const { data, error, loading, reload } = useApi("/recurring");
  const [chosen, setEditing] = useState(null);
  if (error) return html`<${Notice} kind="error">${error}<//>`;
  if (!data) return html`<${Spinner} />`;
  // Von der Übersicht aus öffnet sich gleich der gemeinte Vertrag.
  const editing = chosen || (params.id && data.find((c) => String(c.id) === params.id));
  const close = () => { setEditing(null); if (params.id) replaceRoute("vertraege", {}); };
  // Eine Umbuchung zwischen eigenen Konten erscheint nur einmal, auf der zahlenden Seite.
  const contracts = data.filter((c) => c.interval !== "once" && !c.mirror);
  const by = (status) => contracts.filter((c) => c.status === status);
  const running = [...by("active"), ...by("suggested")];
  const monthly = (test) => running.filter(test).reduce((sum, c) => sum + c.monthly_cents, 0);
  const fixed = monthly((c) => c.amount_cents < 0 && c.category_kind !== "transfer");
  const income = monthly((c) => c.amount_cents > 0 && c.category_kind !== "transfer");
  const saving = monthly((c) => c.category_kind === "transfer");
  const act = (promise, text) => promise.then(() => { toast(text); return reload(); }, (e) => toast(e.message, { kind: "error" }));
  const status = (c, value, text) => act(api(`/recurring/${c.id}`, { method: "PATCH", body: { status: value } }), text);
  const remove = async (c) => {
    if (await confirmAction({ title: "Vertrag löschen?", text: `„${c.name}“ zählt danach nicht mehr im Forecast. Die Umsätze bleiben erhalten.`, confirm: "Löschen" })) act(api(`/recurring/${c.id}`, { method: "DELETE" }), "Vertrag gelöscht.");
  };
  const refresh = () => act(api("/recurring/refresh", { method: "POST" }), "Umsätze neu geprüft.");

  const table = (items, actions) => html`<div class="table-scroll"><table><thead><tr><th>Name</th><th>Kategorie</th><th>Turnus</th><th>Nächste Zahlung</th><th class="num">Betrag</th><th class="num">Pro Monat</th><th></th></tr></thead>
    <tbody>${items.map((c) => html`<tr key=${c.id}>
      <td><button class="link tx-name" style="color:inherit" onClick=${() => setEditing(c)}>${contractName(c)}</button>
        <div class="tx-purpose">${c.payment_count ? html`<a href=${link("umsaetze", { recurring_id: c.id, period: "all" })}>${count(c.payment_count, "Zahlung", "Zahlungen")}</a>` : "Noch keine Zahlung"}${c.account_name ? ` · ${c.account_name}` : ""}${c.note ? ` · ${c.note}` : ""}</div>
        ${c.price_change && html`<div class="tx-purpose">${priceChange(c)}</div>`}
        ${c.cancel_by && html`<div class="tx-purpose">Kündbar bis ${dateDe(c.cancel_by)}</div>`}</td>
      <td class="muted">${c.category_name || "Ohne Kategorie"}</td><td>${INTERVALS[c.interval]}</td>
      <td>${c.next_date ? dateDe(c.next_date) : "–"}</td>
      <td class=${`num ${c.amount_cents > 0 ? "positive" : ""}`}>${c.variable_amount ? "etwa " : ""}${signed(c.amount_cents)}</td>
      <td class="num">${signed(c.monthly_cents)}</td><td class="actions-cell">${actions(c)}</td></tr>`)}</tbody></table></div>`;
  const edit = (c) => html`<button class="quiet small" onClick=${() => setEditing(c)}>Bearbeiten</button>`;

  return html`<${PageHead} title="Verträge" text="Regelmäßige Zahlungen werden aus den Umsätzen erkannt und bilden das Gerüst des Forecasts.">
      <button onClick=${refresh}>Umsätze neu prüfen</button><button class="primary" onClick=${() => setEditing({})}><${Icon} name="plus" />Vertrag anlegen</button><//>
    ${params.id && !editing && html`<${Notice} kind="warning">Diesen Vertrag gibt es nicht mehr.<//>`}
    <div class="stats">
      <${Stat} label="Regelmäßige Einnahmen" value=${eur0(income)} hint="pro Monat" />
      <${Stat} label="Feste Ausgaben" value=${eur0(-fixed)} hint=${`pro Monat, ${eur0(-fixed * 12)} im Jahr`} />
      <${Stat} label="Regelmäßiges Sparen" value=${eur0(-saving)} hint="pro Monat" />
      <${Stat} label="Frei verfügbar" term="frei" value=${eur0(income + fixed + saving)} hint="pro Monat, vor variablen Ausgaben" />
    </div>
    ${by("suggested").length > 0 && html`<section class="card"><header class="card-head"><div><h2>Neu erkannt</h2><p>Diese Zahlungen zählen schon im Forecast. Bestätige sie oder nimm sie heraus.</p></div>
        <button class="small" onClick=${() => act(Promise.all(by("suggested").map((c) => api(`/recurring/${c.id}`, { method: "PATCH", body: { status: "active" } }))), "Alle bestätigt.")}>Alle bestätigen</button></header>
      ${table(by("suggested"), (c) => html`<button class="small" onClick=${() => status(c, "active", `„${c.name}“ bestätigt.`)}><${Icon} name="check" />Bestätigen</button>${" "}<button class="quiet small" onClick=${() => status(c, "ignored", `„${c.name}“ zählt nicht als Vertrag.`)}>Kein Vertrag</button>`)}</section>`}
    <section class="card" data-tour="vertraege" aria-busy=${loading}><header class="card-head"><h2>Laufend</h2></header>
      ${by("active").length ? table(by("active"), edit) : html`<p class="empty">Noch keine bestätigten Verträge.</p>`}</section>
    ${by("ended").length > 0 && html`<section class="card"><header class="card-head"><div><h2>Beendet</h2><p>Von dir beendet, abgelaufen oder länger ohne Zahlung. Kommt wieder eine Zahlung, gilt der Vertrag als laufend.</p></div></header>${table(by("ended"), (c) => html`${c.ended_on && html`<button class="small" onClick=${() => status(c, "active", `„${c.name}“ läuft weiter.`)}>Läuft weiter</button>${" "}`}<button class="quiet small" onClick=${() => remove(c)}>Löschen</button>`)}</section>`}
    ${by("ignored").length > 0 && html`<details class="card"><summary>${count(by("ignored").length, "ausgeblendeter Vorschlag", "ausgeblendete Vorschläge")}</summary>${table(by("ignored"), (c) => html`<button class="small" onClick=${() => status(c, "active", `„${c.name}“ ist jetzt ein Vertrag.`)}>Doch ein Vertrag</button>`)}</details>`}
    ${editing && html`<${ContractForm} contract=${editing.id ? editing : null} others=${by("active")} onClose=${close} onSaved=${reload} onRemove=${remove} />`}`;
}

const priceChange = ({ price_change: p }) => `Seit ${dateDe(p.date)}: ${eur(Math.abs(p.to_cents))} statt ${eur(Math.abs(p.from_cents))}`;

export const contractName = (c) => (c.counter_account_name ? `Umbuchung auf ${c.counter_account_name}` : c.name);

/** Vertrag oder (once) einmalige geplante Zahlung anlegen und bearbeiten. */
export function ContractForm({ contract, once, others = [], onClose, onSaved, onRemove }) {
  const detected = contract?.source === "detected";
  const { values, field, patch } = useForm({
    name: "", account_id: "", category_id: "", amount_cents: null, interval: once ? "once" : "monthly", anchor_date: addDays(today(), 1), end_date: "", match_text: "", cancel_by: "", note: "", ...contract,
  });
  const { busy, error, submit } = useSubmit(async () => {
    if (!values.amount_cents) throw new Error("Bitte einen Betrag eingeben.");
    const number = (v) => (v ? Number(v) : null);
    const body = {
      name: values.name, account_id: number(values.account_id), category_id: number(values.category_id), amount_cents: values.amount_cents, interval: values.interval,
      end_date: values.end_date || null, cancel_by: values.cancel_by || null, note: values.note || "", match_text: values.match_text || "",
      ...(detected ? {} : { anchor_date: values.anchor_date }),
    };
    await api(contract ? `/recurring/${contract.id}` : "/recurring", { method: contract ? "PATCH" : "POST", body });
    await onSaved();
    onClose();
  });
  const near = (c) => c.amount_cents > 0 === values.amount_cents > 0 && Math.abs(c.amount_cents - values.amount_cents) <= Math.abs(values.amount_cents) * 0.05;
  const twin = !contract && !once && !values.match_text && values.amount_cents && others.find((c) => c.interval === values.interval && near(c) && (!values.account_id || !c.account_id || c.account_id === Number(values.account_id)));
  const title = once ? "Zahlung einplanen" : contract ? "Vertrag bearbeiten" : "Vertrag anlegen";
  return html`<${Modal} title=${title} onClose=${onClose} onSubmit=${submit} footer=${html`
      ${contract && html`<button type="button" class="quiet left" onClick=${() => { onClose(); onRemove(contract); }}>Löschen</button>`}
      ${contract?.status === "active" && html`<button type="button" class="quiet" onClick=${async () => { await api(`/recurring/${contract.id}`, { method: "PATCH", body: { status: "ended" } }); await onSaved(); onClose(); }}>Beendet</button>`}
      <button type="button" onClick=${onClose}>Abbrechen</button><button class="primary" disabled=${busy}>Speichern</button>`}>
    ${contract?.payment_count > 0 && html`<p class="muted">${contract.price_change && `${priceChange(contract)}. `}<a href=${link("umsaetze", { recurring_id: contract.id, period: "all" })}>${count(contract.payment_count, "Zahlung", "Zahlungen")} ansehen</a></p>`}
    <div class="form-grid">
      <${Field} label="Bezeichnung" class="full"><input required maxlength="120" autofocus placeholder=${once ? "z. B. Sommerurlaub" : "z. B. Miete"} ...${field("name")} /><//>
      <${Field} label="Betrag" class="full"><${SignedMoneyInput} value=${values.amount_cents} onChange=${(v) => patch({ amount_cents: v })} /><//>
      ${!once && html`<${Field} label="Turnus"><select ...${field("interval")} onChange=${field("interval").onInput}>${Object.entries(INTERVALS).map(([id, text]) => html`<option value=${id} key=${id}>${text}</option>`)}</select><//>`}
      ${!detected && html`<${Field} label=${once ? "Datum" : "Ein Zahlungstermin"} hint=${!once && "Daraus ergeben sich alle weiteren Termine."}><input type="date" required ...${field("anchor_date")} /><//>`}
      <${Field} label="Konto"><${AccountSelect} empty="Nicht festgelegt" value=${values.account_id} onChange=${(v) => patch({ account_id: v })} /><//>
      <${Field} label="Kategorie"><${CategorySelect} value=${values.category_id} onChange=${(v) => patch({ category_id: v })} /><//>
      ${!once && html`<${Field} label="Läuft bis" hint="Leer lassen, wenn unbefristet."><input type="date" ...${field("end_date")} /><//>
        <${Field} label="Kündbar bis" hint="Erinnerung auf der Übersicht, 45 Tage vorher."><input type="date" ...${field("cancel_by")} /><//>`}
      ${!detected && !once && html`<${Field} label="Umsätze erkennen an" class="full" hint="Text aus Empfänger oder Verwendungszweck. Ohne Angabe zählen Name, Betrag und Termin."><input maxlength="100" ...${field("match_text")} /><//>`}
      <${Field} label="Notiz" class="full"><input ...${field("note")} /><//>
    </div>
    ${twin && html`<${Notice} kind="warning">„${contractName(twin)}“ läuft schon mit ähnlichem Betrag. Ist das derselbe Vertrag, trage unter „Umsätze erkennen an“ den Empfänger ein, dann ersetzt dieser hier den anderen. Sonst zählt der Forecast beide.<//>`}
    ${detected && html`<p class="hint">Termine und Betrag stammen aus deinen Umsätzen. Änderst du Betrag, Turnus oder Kategorie, bleibt dein Wert bestehen.</p>`}
    <${FormError} error=${error} /><//>`;
}
