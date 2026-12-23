import { api } from "../api.js";
import { Check, Field, FormError, Icon, Modal, MoneyInput, Notice, PageHead, confirmAction, toast, useStore } from "../components.js";
import { ACCOUNT_TYPES, accountLink, count, dateDe, dateTimeDe, eur, go, html, ibanSpaced, link, today, useApi, useForm, useState, useSubmit } from "../util.js";
import { receiptWarning } from "../receipts.js";
import { TransactionForm } from "./transactions.js";

export function Accounts() {
  const { accounts, reload } = useStore();
  const [dialog, setDialog] = useState(null);
  const close = () => setDialog(null);
  const active = accounts.filter((a) => !a.archived);
  const total = active.filter((a) => a.include_in_total).reduce((s, a) => s + a.balance_cents, 0);
  const gaps = active.flatMap((a) => a.gaps.map((g) => ({ ...g, account: a })));
  const row = (a) => html`<tr key=${a.id} class=${a.archived ? "faded" : ""}>
    <td><a class="tx-name" href=${accountLink(a)}>${a.name}</a>
      <div class="tx-purpose">${[a.institution, a.iban ? ibanSpaced(a.iban) : a.card_last4 && `Karte •••• ${a.card_last4}`, a.note].filter(Boolean).join(" · ")}</div></td>
    <td>${ACCOUNT_TYPES[a.type]}${!a.include_in_total ? html`<span class="hint">zählt nicht zum Vermögen</span>` : ""}${!a.include_in_forecast ? html`<span class="hint">kein Alltagskonto</span>` : ""}</td>
    <td class="muted">${a.connection_name ? html`${a.connection_name}<span class="hint">zuletzt ${dateTimeDe(a.last_sync_at)}</span>` : count(a.transaction_count, "Umsatz", "Umsätze")}</td>
    <td class="num"><strong>${eur(a.balance_cents)}</strong>${a.last_anchor && html`<span class="hint">bestätigt am ${dateDe(a.last_anchor.date)}</span>`}</td>
    <td class="actions-cell">${a.type === "depot" && html`<a class="button quiet small" href=${accountLink(a)}>Positionen</a>`}${a.type === "loan" && html`<a class="button quiet small" href=${accountLink(a)}>Tilgungsplan</a>`}
      <button class="quiet small" onClick=${() => setDialog(["balance", a])}>Kontostand</button><button class="quiet small" onClick=${() => setDialog(["edit", a])}>Bearbeiten</button></td></tr>`;
  const archived = accounts.filter((a) => a.archived);
  return html`<${PageHead} title="Konten">
      <button disabled=${!active.length} onClick=${() => setDialog(["transaction"])}>Umsatz erfassen</button>
      <button class="primary" onClick=${() => setDialog(["create"])}><${Icon} name="plus" />Konto anlegen</button><//>
    ${gaps.map((g, i) => html`<${Notice} key=${i} kind="warning"><strong>${g.account.name}:</strong> Zwischen ${dateDe(g.from)} und ${dateDe(g.to)} passen Kontostand und Umsätze nicht zusammen, es fehlen ${eur(g.difference_cents)}.
      Wahrscheinlich fehlt ein Teil der Umsätze. Importiere eine Datei für diesen Zeitraum, dann schließt sich die Lücke.<//>`)}
    <section class="card">${active.length ? html`<div class="table-scroll"><table>
      <thead><tr><th>Konto</th><th>Art</th><th>Quelle</th><th class="num">Kontostand</th><th></th></tr></thead>
      <tbody>${active.map(row)}<tr class="total"><td colspan="3">Gesamtvermögen</td><td class="num">${eur(total)}</td><td></td></tr></tbody></table></div>`
      : html`<p class="empty">Noch keine Konten. Sie entstehen beim ersten Bankabruf oder Datei-Import von selbst, oder du legst sie von Hand an.</p>`}</section>
    ${archived.length > 0 && html`<details class="card"><summary>${count(archived.length, "archiviertes Konto", "archivierte Konten")}</summary><div class="table-scroll"><table><tbody>${archived.map(row)}</tbody></table></div></details>`}
    ${dialog?.[0] === "create" && html`<${AccountForm} onClose=${close} onSaved=${reload} />`}
    ${dialog?.[0] === "edit" && html`<${AccountForm} account=${dialog[1]} onClose=${close} onSaved=${reload} />`}
    ${dialog?.[0] === "balance" && html`<${BalanceForm} account=${dialog[1]} onClose=${close} onSaved=${reload} />`}
    ${dialog?.[0] === "transaction" && html`<${TransactionForm} onClose=${close} onSaved=${reload} />`}`;
}

function AccountForm({ account, onClose, onSaved }) {
  const { values, field, check, patch } = useForm({
    name: "", type: "cash", institution: "", iban: "", card_last4: "", note: "", include_in_total: true, include_in_forecast: true, archived: false,
    opening_balance_cents: null, opening_date: today(), ...account,
  });
  const { busy, error, submit } = useSubmit(async () => {
    const keys = ["name", "type", "institution", "iban", "card_last4", "note", "include_in_total", "include_in_forecast"];
    const body = Object.fromEntries(keys.map((k) => [k, k.startsWith("include") ? Boolean(values[k]) : values[k]]));
    if (account) await api(`/accounts/${account.id}`, { method: "PATCH", body: { ...body, archived: Boolean(values.archived) } });
    // Schulden sind negativ. Eingetragen werden sie als Restschuld, ohne an das Vorzeichen denken zu müssen.
    const opening = values.type === "loan" ? -Math.abs(values.opening_balance_cents ?? 0) : values.opening_balance_cents ?? 0;
    const created = account ? null : await api("/accounts", { body: { ...body, opening_balance_cents: opening, opening_date: values.opening_date } });
    await onSaved();
    onClose();
    if (created && ["depot", "loan"].includes(values.type)) go(values.type === "loan" ? "kredit" : "depot", { id: created.id });
  });
  const remove = async () => {
    const text = `Das Konto „${account.name}“ und ${count(account.transaction_count, "zugehöriger Umsatz", "alle zugehörigen Umsätze")} werden gelöscht.${receiptWarning(account.receipt_count)} Archivieren blendet das Konto nur aus und behält die Umsätze in den Auswertungen.`;
    if (!(await confirmAction({ title: "Konto löschen?", text, confirm: "Konto und Umsätze löschen" }))) return;
    try {
      await api(`/accounts/${account.id}`, { method: "DELETE" });
      onClose();
      await onSaved();
      toast("Konto gelöscht.");
    } catch (e) { toast(e.message, { kind: "error" }); }
  };
  const changeType = (e) => patch({ type: e.target.value, ...(account ? {} : { include_in_forecast: !["depot", "loan", "other"].includes(e.target.value) }) });
  return html`<${Modal} title=${account ? "Konto bearbeiten" : "Konto anlegen"} onClose=${onClose} onSubmit=${submit} footer=${html`
      ${account && html`<button type="button" class="quiet left" onClick=${remove}>Löschen</button>`}
      <button type="button" onClick=${onClose}>Abbrechen</button><button class="primary" disabled=${busy}>Speichern</button>`}>
    <div class="form-grid">
      <${Field} label="Name"><input required maxlength="100" autofocus placeholder="z. B. Portemonnaie" ...${field("name")} /><//>
      <${Field} label="Art"><select value=${values.type} onChange=${changeType}>${Object.entries(ACCOUNT_TYPES).map(([id, text]) => html`<option value=${id} key=${id}>${text}</option>`)}</select><//>
      <${Field} label="Bank oder Anbieter"><input ...${field("institution")} /><//>
      ${values.type === "credit_card" ? html`<${Field} label="Letzte 4 Ziffern der Karte" hint="Ordnet importierte Dateien zu."><input maxlength="4" pattern="\\d{4}" inputmode="numeric" ...${field("card_last4")} /><//>`
        : html`<${Field} label="IBAN" hint="Ordnet Importe zu und erkennt Umbuchungen."><input ...${field("iban")} /><//>`}
      ${!account && html`<${Field} label=${values.type === "loan" ? "Restschuld" : "Anfangsbestand"}><${MoneyInput} value=${values.opening_balance_cents} onChange=${(v) => patch({ opening_balance_cents: v })} /><//>
        <${Field} label="Stand am" hint="Umsätze ab diesem Tag zählen dazu."><input type="date" required max=${today()} ...${field("opening_date")} /><//>`}
      <${Field} label="Notiz" class="full"><input ...${field("note")} /><//>
    </div>
    <${Check} label="Zählt zum Gesamtvermögen" ...${check("include_in_total")} />
    <${Check} label="Alltagskonto" hint="Von diesem Konto bezahlst du laufende Ausgaben. Der Forecast zeigt, wie sich das Geld auf allen Alltagskonten entwickelt. Sparkonten, Depots und Kredite eher nicht." ...${check("include_in_forecast")} />
    ${account && html`<${Check} label="Archivieren" hint="Für geschlossene Konten. Die Umsätze bleiben in den Auswertungen." ...${check("archived")} />`}
    <${FormError} error=${error} /><//>`;
}

function BalanceForm({ account, onClose, onSaved }) {
  const { data: anchors, reload } = useApi(`/accounts/${account.id}/anchors`);
  const loan = account.type === "loan"; // Restschuld ohne Vorzeichen eintragen
  const { values, field, patch } = useForm({ date: today(), amount_cents: loan ? -account.balance_cents : account.balance_cents });
  const { busy, error, submit } = useSubmit(async () => {
    if (values.amount_cents == null) throw new Error("Bitte den Kontostand eingeben.");
    await api(`/accounts/${account.id}/balance`, { method: "PUT", body: { ...values, amount_cents: loan ? -Math.abs(values.amount_cents) : values.amount_cents } });
    await onSaved();
    onClose();
  });
  const remove = async (anchor) => {
    try {
      await api(`/accounts/${account.id}/anchors/${anchor.id}`, { method: "DELETE" });
      await Promise.all([reload(), onSaved()]);
    } catch (e) { toast(e.message, { kind: "error" }); }
  };
  return html`<${Modal} title=${`Kontostand: ${account.name}`} onClose=${onClose} onSubmit=${submit} footer=${html`
      <button type="button" onClick=${onClose}>Schließen</button><button class="primary" disabled=${busy}>Übernehmen</button>`}>
    <p class="muted">Trage ein, was am Ende eines Tages auf dem Konto war. Davor und danach rechnet die Anwendung mit den Umsätzen weiter. ${account.type === "depot" ? " Bei einem Depot genügt es, ab und zu den aktuellen Wert einzutragen. Einzelne Positionen erfasst du auf der Seite des Depots." : ""}</p>
    <div class="form-grid">
      <${Field} label=${loan ? "Restschuld" : "Kontostand"}><${MoneyInput} autofocus value=${values.amount_cents} onChange=${(v) => patch({ amount_cents: v })} /><//>
      <${Field} label="Am Ende des Tages"><input type="date" required max=${today()} ...${field("date")} /><//></div>
    <${FormError} error=${error} />
    ${anchors?.length > 0 && html`<div><h3>Bekannte Kontostände</h3><ul class="simple-list">${anchors.slice(0, 12).map((a) => html`<li key=${a.id}><time>${dateDe(a.date)}</time>
      <span class="grow muted">${{ manual: "eingetragen", fints: "von der Bank", csv: "aus Datei" }[a.source] || a.source}</span><span class="num">${eur(a.amount_cents)}</span>
      <button type="button" class="quiet icon-only" aria-label="Eintrag löschen" disabled=${anchors.length === 1} onClick=${() => remove(a)}><${Icon} name="close" /></button></li>`)}</ul></div>`}<//>`;
}
