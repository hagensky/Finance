import { api } from "../api.js";
import {
  AccountFilter, AccountSelect, CategorySelect, Check, Field, FormError, Icon, Modal, MoneyInput, Notice, PageHead, PeriodFilter,
  SignedMoneyInput, Spinner, TagInput, TaxSelect, confirmAction, pickCategory, resolvePeriod, toast, useStore,
} from "../components.js";
import {
  count, dateDe, eur, html, ibanSpaced, link, query, replaceRoute, signed, today, txName, useApi, useDebounced, useEffect, useForm, useRef,
  useState, useSubmit,
} from "../util.js";
import { ReceiptPicker, Receipts, receiptWarning, reportFailed, uploadReceipts } from "../receipts.js";

const LIMIT = 100;
const TYPE_LABEL = { manual: "Von Hand erfasst", csv: "Datei-Import", fints: "Bankabruf", demo: "Demo" };

const contractLabel = (t) => (t?.planned ? "Geplante Zahlung" : "Vertrag");

export function Transactions({ params }) {
  const { accounts, categories, tags, taxTypes, reload: reloadStore } = useStore();
  const [text, setText] = useState(params.q || "");
  const search = useDebounced(text);
  const [selected, setSelected] = useState(new Set());
  // Der ganze Umsatz statt nur der Nummer: der Dialog bleibt offen, auch wenn der Umsatz nicht mehr zum Filter passt.
  const [open, setOpen] = useState(null);
  const [adding, setAdding] = useState(false);
  const [marking, setMarking] = useState(false);
  const page = Number(params.page || 0);
  const period = { period: params.period || "3m", from: params.from || "", to: params.to || "" };
  const set = (changes) => { setSelected(new Set()); replaceRoute("umsaetze", { ...params, page: "", ...changes }); };
  useEffect(() => { if (search !== (params.q || "")) set({ q: search }); }, [search]);
  useEffect(() => { setText(params.q || ""); }, [params.q]);

  const range = resolvePeriod(period);
  const { sort = "date" } = params;
  const keys = ["q", "accounts", "category", "direct", "kind", "amount_min", "amount_max", "recurring_id", "import_id", "payee", "tag", "tax", "receipt"];
  const filter = range && { ...Object.fromEntries(keys.map((k) => [k, params[k]])), from: range[0], to: range[1] };
  const { data, error, loading, reload } = useApi(filter && `/transactions${query({ ...filter, sort, limit: LIMIT, offset: page * LIMIT })}`);
  const refresh = () => Promise.all([reload(), reloadStore()]);

  const act = async (run) => { try { await run(); } catch (e) { toast(e.message, { kind: "error" }); } };
  const applyTo = (tx, id, scope) => act(async () => {
    const { copied, undo } = await api(`/transactions/${tx.id}/category`, { method: "PUT", body: { category_id: id, apply_to: scope } });
    await refresh();
    toast(`${count(copied, "weiterer Umsatz", "weitere Umsätze")} zugeordnet.`, { topic: "category", action: undo && {
      label: "Rückgängig", run: () => act(async () => { await api(`/review/undo/${undo}`, { method: "POST" }); await refresh(); toast("Zurückgenommen."); }) } });
  });
  const setCategory = (tx, id) => act(async () => {
    const { same, payee, own, changed } = await api(`/transactions/${tx.id}/category`, { method: "PUT", body: { category_id: id } });
    setOpen((current) => (current?.id === tx.id ? { ...current, category_id: id, category_source: id ? "manual" : null, category_reason: "", review: 0 } : current));
    await refresh();
    const name = categories.find((c) => c.id === id)?.name;
    const text = [`„${txName(tx) || "Umsatz"}“ steht jetzt ${name ? `unter ${name}` : "ohne Kategorie da"}.`,
      changed && `${count(changed, "offener Umsatz ist", "offene Umsätze sind")} damit auch geklärt.`,
      own && `${own < payee ? `${own} der übrigen` : own === 1 ? "Den anderen" : "Die übrigen"} hast du selbst zugeordnet.`].filter(Boolean).join(" ");
    const both = same && payee > same;
    const actions = [
      same && { label: both ? `Auf ${same} mit gleichem Zweck anwenden` : `Auf ${count(same, "ähnlichen Umsatz", "ähnliche Umsätze")} anwenden`, run: () => applyTo(tx, id, "same") },
      payee > same && { label: both ? `Auf alle ${payee} dieses Empfängers anwenden` : `Auf ${count(payee, "weiteren Umsatz", "weitere Umsätze")} dieses Empfängers anwenden`,
        run: () => applyTo(tx, id, "payee") },
    ].filter(Boolean);
    toast(text, { actions, topic: "category" });
  });
  const choose = async (event, tx) => {
    const id = await pickCategory(event.currentTarget, tx.category_id, tx.amount_cents > 0 ? "income" : "expense");
    if (id !== undefined && id !== tx.category_id) setCategory(tx, id);
  };
  const bulk = async (body, message) => {
    try {
      await api("/transactions/bulk", { body: { ids: [...selected], ...body } });
      setSelected(new Set());
      await refresh();
      toast(message);
    } catch (e) { toast(e.message, { kind: "error" }); }
  };
  const bulkCategory = async (event) => {
    const id = await pickCategory(event.currentTarget, null);
    if (id !== undefined) bulk({ category_id: id, set_category: true }, `${count(selected.size, "Umsatz", "Umsätze")} zugeordnet.`);
  };
  const toggle = (id) => setSelected((s) => { const next = new Set(s); if (!next.delete(id)) next.add(id); return next; });
  const sortHead = (key, label, numeric) => html`<th class=${numeric ? "num" : ""} aria-sort=${sort === key ? "descending" : sort === `-${key}` ? "ascending" : null}>
    <button class="sort" onClick=${() => set({ sort: sort === key ? `-${key}` : key })}>${label}${sort === key ? " ↓" : sort === `-${key}` ? " ↑" : ""}</button></th>`;
  const items = data?.items || [];
  const sample = Math.max(0, items.findIndex((t) => t.category_id && !t.transfer_peer_id)); // zeigt der Rundgang
  const extraFilter = params.recurring_id ? `${contractLabel(items[0])}: ${items[0]?.recurring_name || "…"}` : params.import_id ? "Nur aus einem Import"
    : params.payee ? `Empfänger wie „${(items[0]?.counterparty_key && params.payee.startsWith(items[0].counterparty_key) ? items[0].counterparty : items[0]?.merchant) || params.payee}“` : params.direct ? "Ohne Unterkategorien" : null;
  const active = keys.some((k) => params[k]) || params.period;

  return html`<${PageHead} title="Umsätze">
      <a class="button" href=${link("pruefen")}>Zuordnung prüfen</a>
      <a class="button" href=${`api/transactions/export.csv${filter ? query({ ...filter, sort }) : ""}`} download>Als CSV exportieren</a>
      <button class="primary" disabled=${!accounts.length} onClick=${() => setAdding(true)}><${Icon} name="plus" />Umsatz erfassen</button>
    <//>
    <div class="filters">
      <input type="search" style="width:260px" placeholder="Name, Zweck, IBAN oder Betrag" aria-label="Umsätze durchsuchen" value=${text} onInput=${(e) => setText(e.target.value)} />
      <${PeriodFilter} all value=${period} onChange=${set} />
    </div>
    <div class="filters" style="margin-top:-8px">
      <${AccountFilter} value=${params.accounts || ""} onChange=${(v) => set({ accounts: v })} />
      <${CategorySelect} aria-label="Kategorie" value=${params.category || ""} onChange=${(v) => set({ category: v, direct: "" })} empty="Alle Kategorien" extra=${html`<option value="none">Ohne Kategorie</option><option value="review">Zu prüfen</option>`} />
      <select aria-label="Art" value=${params.kind || ""} onChange=${(e) => set({ kind: e.target.value })}>
        <option value="">Alle Arten</option><option value="income">Einnahmen</option><option value="expense">Ausgaben</option><option value="transfer">Umbuchungen</option></select>
      ${(tags.length > 0 || params.tag) && html`<select aria-label="Schlagwort" value=${params.tag || ""} onChange=${(e) => set({ tag: e.target.value })}>
        <option value="">Alle Schlagwörter</option>${tags.map((t) => html`<option value=${t.id} key=${t.id}>${t.name}</option>`)}</select>`}
      <${TaxSelect} aria-label="Steuer" value=${params.tax || ""} onChange=${(v) => set({ tax: v })} empty="Steuer: alle" extra=${html`<option value="any">Alles mit Steuer-Merker</option>`} />
      <select aria-label="Belege" value=${params.receipt || ""} onChange=${(e) => set({ receipt: e.target.value })}>
        <option value="">Belege: alle</option><option value="yes">Mit Beleg</option><option value="no">Ohne Beleg</option></select>
      <${AmountRange} params=${params} set=${set} />
      ${extraFilter && html`<button class="chip" onClick=${() => set({ recurring_id: "", import_id: "", payee: "", direct: "" })} title="Filter entfernen"><span>${extraFilter}</span> ✕</button>`}
      ${active && html`<button class="quiet small" onClick=${() => { setText(""); replaceRoute("umsaetze", {}); }}>Filter zurücksetzen</button>`}
    </div>
    ${error && html`<${Notice} kind="error">${error}<//>`}
    ${selected.size > 0 && html`<div class="selection-bar"><strong>${selected.size} ausgewählt</strong>
      <button onClick=${bulkCategory}>Kategorie setzen</button>
      <button onClick=${() => setMarking(true)}>Schlagwörter und Steuer</button>
      <button onClick=${() => bulk({ excluded: true }, "Aus den Auswertungen genommen.")}>Nicht auswerten</button>
      <button onClick=${() => bulk({ excluded: false }, "Zählt wieder in den Auswertungen.")}>Wieder auswerten</button>
      <button class="quiet" onClick=${() => setSelected(new Set())}>Auswahl aufheben</button></div>`}
    ${!data ? !error && html`<${Spinner} />` : html`<section class="card" aria-busy=${loading}>
      <header class="card-head"><p>${count(data.total, "Umsatz", "Umsätze")}</p>
        <p class="num">Eingänge ${signed(data.incoming_cents)} · Ausgänge ${eur(data.outgoing_cents)} · Saldo ${signed(data.incoming_cents + data.outgoing_cents)}</p></header>
      ${!items.length ? html`<p class="empty">Keine Umsätze gefunden.</p>` : html`<div class="table-scroll"><table class="tx-table">
        <thead><tr><th class="col-check"><input type="checkbox" aria-label="Alle auf dieser Seite auswählen" checked=${items.every((t) => selected.has(t.id))}
            onChange=${(e) => setSelected(new Set(e.target.checked ? items.map((t) => t.id) : []))} /></th>
          ${sortHead("date", "Datum")}${sortHead("counterparty", "Empfänger oder Auftraggeber")}<th>Kategorie</th><th class="col-account">Konto</th>${sortHead("amount", "Betrag", true)}</tr></thead>
        <tbody>${items.map((t, i) => html`<tr key=${t.id} data-tour=${i === sample ? "umsatz" : null} class=${`clickable ${t.excluded ? "faded" : ""}`} onClick=${(e) => !e.target.closest("button, input, a") && setOpen(t)}>
          <td class="col-check"><input type="checkbox" aria-label="Auswählen" checked=${selected.has(t.id)} onChange=${() => toggle(t.id)} /></td>
          <td class="col-date">${dateDe(t.booking_date)}</td>
          <td class="col-main"><div><button class="link tx-name" style="color:inherit" onClick=${() => setOpen(t)}>${txName(t) || t.booking_type || "Ohne Namen"}</button>
            ${t.recurring_id && html` <span class="tag" title=${`${contractLabel(t)}: ${t.recurring_name}`}>${t.planned ? "war geplant" : "Vertrag"}</span>`}
            ${t.excluded ? html` <span class="tag">nicht ausgewertet</span>` : ""}
            ${t.booking_date > today() && html` <span class="tag">geplant</span>`}
            ${t.tax_type && html` <span class="tag" title=${taxTypes.find((x) => x.id === t.tax_type)?.name}>Steuer</span>`}
            ${t.receipts.length > 0 && html` <span class="tag" title=${t.receipts.map((r) => r.name).join("\n")}>${t.receipts.length === 1 ? "Beleg" : `${t.receipts.length} Belege`}</span>`}
            ${t.tags.map((name) => html` <span class="tag strong" key=${name}>${name}</span>`)}</div>
            <div class="tx-purpose" title=${[t.merchant_items, t.purpose].filter(Boolean).join("\n")}>${[t.merchant_items, t.merchant && `über ${t.counterparty}`, !t.merchant && !t.merchant_items && t.purpose, t.note && `Notiz: ${t.note}`].filter(Boolean).join(" · ")}</div></td>
          <td>${t.splits.length ? html`<button class="chip" onClick=${() => setOpen(t)}><span>Aufgeteilt (${t.splits.length})</span></button>`
            : html`<button class=${`chip ${t.category_id ? "" : "none"}`} title=${t.parent_name ? `${t.parent_name} › ${t.category_name}` : null} onClick=${(e) => choose(e, t)}><span>${t.category_name || "Zuordnen"}</span></button>`}
            ${t.review === 1 && html` <span class="tag warning" title=${t.category_id ? `Vorläufig. ${t.category_reason}` : "Noch keine passende Kategorie gefunden"}>zu prüfen</span>`}
            ${t.peer_account_name && html`<div class="tx-purpose">${t.amount_cents < 0 ? "an" : "von"} ${t.peer_account_name}</div>`}</td>
          <td class="col-account muted">${t.account_name}</td>
          <td class=${`num ${t.amount_cents > 0 ? "positive" : ""}`}>${signed(t.amount_cents)}</td></tr>`)}</tbody>
      </table></div>`}
      ${data.total > LIMIT && html`<div class="row" style="justify-content:center;padding-top:12px">
        <button disabled=${page === 0} onClick=${() => set({ page: page - 1 || "" })}>Zurück</button>
        <span class="muted">Seite ${page + 1} von ${Math.ceil(data.total / LIMIT)}</span>
        <button disabled=${(page + 1) * LIMIT >= data.total} onClick=${() => set({ page: page + 1 })}>Weiter</button></div>`}
    </section>`}
    ${open && html`<${Detail} key=${open.id} tx=${items.find((t) => t.id === open.id) || open} onClose=${() => setOpen(null)} refresh=${refresh} setCategory=${setCategory} />`}
    ${marking && html`<${BulkMarks} size=${selected.size} present=${[...new Set(items.filter((t) => selected.has(t.id)).flatMap((t) => t.tags))]} onClose=${() => setMarking(false)} onSave=${bulk} />`}
    ${adding && html`<${TransactionForm} onClose=${() => setAdding(false)} onSaved=${refresh} accountId=${(params.accounts || "").split(",")[0]} />`}`;
}

/** Schlagwörter und Steuer-Merker für mehrere Umsätze. */
function BulkMarks({ size, present, onClose, onSave }) {
  const { values, patch } = useForm({ add_tags: [], remove_tags: [], tax: "" });
  const { busy, error, submit } = useSubmit(async () => {
    const { add_tags, remove_tags, tax } = values;
    if (!add_tags.length && !remove_tags.length && !tax) throw new Error("Bitte erst etwas auswählen.");
    onClose();
    await onSave({ add_tags, remove_tags, ...(tax ? { set_tax: true, tax_type: tax === "none" ? null : tax } : {}) }, `${count(size, "Umsatz", "Umsätze")} geändert.`);
  });
  const toggle = (name) => patch({ remove_tags: values.remove_tags.includes(name) ? values.remove_tags.filter((n) => n !== name) : [...values.remove_tags, name] });
  return html`<${Modal} title=${`${count(size, "Umsatz", "Umsätze")} markieren`} onClose=${onClose} onSubmit=${submit} footer=${html`
      <button type="button" onClick=${onClose}>Abbrechen</button><button class="primary" disabled=${busy}>Übernehmen</button>`}>
    <${TagInput} label="Schlagwörter hinzufügen" value=${values.add_tags} onChange=${(add_tags) => patch({ add_tags })} />
    ${present.length > 0 && html`<div class="field"><span class="field-label">Schlagwörter entfernen</span><div class="row">${present.map((name) => html`<${Check} key=${name} label=${name} checked=${values.remove_tags.includes(name)} onChange=${() => toggle(name)} />`)}</div></div>`}
    <${Field} label="Steuer"><${TaxSelect} value=${values.tax} onChange=${(tax) => patch({ tax })} empty="Unverändert lassen" extra=${html`<option value="none">Nicht steuerlich relevant</option>`} /><//>
    <${FormError} error=${error} /><//>`;
}

function AmountRange({ params, set }) {
  const [range, setRange] = useState([params.amount_min, params.amount_max].map((v) => (v ? Number(v) : null)));
  const settled = useDebounced(range, 400);
  useEffect(() => {
    const next = { amount_min: settled[0] == null ? "" : Math.abs(settled[0]), amount_max: settled[1] == null ? "" : Math.abs(settled[1]) };
    if (String(next.amount_min) !== (params.amount_min || "") || String(next.amount_max) !== (params.amount_max || "")) set(next);
  }, [settled]);
  useEffect(() => { if (!params.amount_min && !params.amount_max) setRange([null, null]); }, [params.amount_min, params.amount_max]);
  return html`<span class="range"><span style="width:100px"><${MoneyInput} aria-label="Betrag ab" placeholder="ab" value=${range[0]} onChange=${(v) => setRange([v, range[1]])} /></span>
    <span style="width:100px"><${MoneyInput} aria-label="Betrag bis" placeholder="bis" value=${range[1]} onChange=${(v) => setRange([range[0], v])} /></span></span>`;
}

/** Umsatz von Hand erfassen, auch für die Zukunft. */
export function TransactionForm({ onClose, onSaved, accountId }) {
  const { accounts, categories } = useStore();
  const usable = accounts.filter((a) => !a.archived);
  const first = usable.find((a) => String(a.id) === String(accountId)) || usable.find((a) => a.type === "cash") || usable[0];
  const { values, field, patch } = useForm({ account_id: first?.id ?? "", booking_date: today(), amount_cents: null, counterparty: "", purpose: "", category_id: "", note: "", tags: [], tax_type: "" });
  const [files, setFiles] = useState([]);
  const { busy, error, submit } = useSubmit(async () => {
    if (!values.amount_cents) throw new Error("Bitte einen Betrag eingeben.");
    const { id } = await api("/transactions", { body: { ...values, account_id: Number(values.account_id), category_id: values.category_id ? Number(values.category_id) : null, tax_type: values.tax_type || null } });
    reportFailed(await uploadReceipts(id, files));
    await onSaved();
    toast("Umsatz gespeichert.");
    onClose();
  });
  const imported = accounts.find((a) => a.id === Number(values.account_id))?.connection_name;
  return html`<${Modal} title="Umsatz erfassen" onClose=${onClose} onSubmit=${submit} footer=${html`
      <button type="button" onClick=${onClose}>Abbrechen</button><button class="primary" disabled=${busy}>Speichern</button>`}>
    <div class="form-grid">
      <${Field} label="Betrag" class="full"><${SignedMoneyInput} autofocus value=${values.amount_cents} onChange=${(v) => patch({ amount_cents: v })} /><//>
      <${Field} label="Konto"><${AccountSelect} value=${values.account_id} onChange=${(v) => patch({ account_id: v })} /><//>
      <${Field} label="Datum"><input type="date" required ...${field("booking_date")} /><//>
      <${Field} label="Empfänger oder Auftraggeber" class="full"><input maxlength="200" ...${field("counterparty")} /><//>
      <${Field} label="Verwendungszweck" class="full"><input ...${field("purpose")} /><//>
      <${Field} label="Kategorie" hint="Leer lassen, um automatisch zuzuordnen." class="full"><${CategorySelect} value=${values.category_id} empty="Automatisch" onChange=${(v) => patch({ category_id: v })} /><//>
      <${TagInput} value=${values.tags} onChange=${(tags) => patch({ tags })} />
      <${Field} label="Steuer" class="full"><${TaxSelect} value=${values.tax_type} onChange=${(v) => patch({ tax_type: v })} /><//>
    </div>
    <${ReceiptPicker} files=${files} onChange=${setFiles} saving=${busy} />
    ${imported && html`<${Notice}>Dieses Konto wird von der Bank abgerufen. Taucht dieselbe Buchung dort auf, werden beide zusammengeführt.<//>`}
    ${values.booking_date > today() && html`<${Notice}>Das Datum liegt in der Zukunft. Der Umsatz erscheint im Forecast.<//>`}
    <${FormError} error=${error} /><//>`;
}

// Hauptkategorien, zu denen ein Steuer-Merker gehört. Er wird nur angeboten, nie von selbst gesetzt.
const TAX_BY_CATEGORY = { rental: "rental", business: "business" };

const marksOf = (tx) => ({ tags: tx.tags, tax_type: tx.tax_type || "", tax_amount_cents: tx.tax_amount_cents == null ? null : Math.abs(tx.tax_amount_cents) });
const sameMarks = (a, b) => JSON.stringify([a.tags, a.tax_type, a.tax_amount_cents]) === JSON.stringify([b.tags, b.tax_type, b.tax_amount_cents]);
const partsOf = (tx) => tx.splits.map(({ category_id, amount_cents, note }) => ({ category_id, amount_cents, note }));

function Detail({ tx, onClose, refresh, setCategory }) {
  const { categories, taxTypes } = useStore();
  const manual = tx.source === "manual";
  const { values, field, check, patch } = useForm({
    note: tx.note, excluded: Boolean(tx.excluded), booking_date: tx.booking_date, amount_cents: tx.amount_cents, counterparty: tx.counterparty, purpose: tx.purpose,
    ...marksOf(tx),
  });
  // Regeln können Schlagwörter und Steuerart vergeben, während der Dialog offen ist. Was der Benutzer hier selbst geändert hat, geht vor.
  const marks = marksOf(tx);
  const known = useRef(marks);
  useEffect(() => {
    const before = known.current;
    known.current = marks;
    if (sameMarks(before, marks)) return;
    const added = values.tags.filter((t) => !before.tags.includes(t) && !marks.tags.includes(t));
    const kept = marks.tags.filter((t) => values.tags.includes(t) || !before.tags.includes(t));
    const own = values.tax_type !== before.tax_type || values.tax_amount_cents !== before.tax_amount_cents;
    patch({ tags: [...kept, ...added], ...(own ? {} : { tax_type: marks.tax_type, tax_amount_cents: marks.tax_amount_cents }) });
  }, [JSON.stringify(marks)]);
  const [parts, setParts] = useState(partsOf(tx)); // leer: nicht aufgeteilt
  const splitting = parts.length > 0;
  // Eigene Abfrage: Mit dem Filter „Ohne Beleg“ verschwindet der Umsatz nach dem Anhängen aus der Liste, der Dialog bleibt offen.
  const { data: attached, reload: reloadReceipts } = useApi(`/transactions/${tx.id}/receipts`);
  const receipts = attached || tx.receipts;
  const saved = JSON.stringify(partsOf(tx));
  const first = useRef(true);
  // Eine geänderte Zuordnung zu PayPal oder Amazon kann den Umsatz neu aufteilen.
  useEffect(() => { if (first.current) first.current = false; else setParts(JSON.parse(saved)); }, [saved]);
  const sign = tx.amount_cents < 0 ? -1 : 1;
  const total = manual ? values.amount_cents ?? 0 : tx.amount_cents;
  const rest = total - parts.reduce((sum, p) => sum + (p.amount_cents || 0), 0);
  const setPart = (index, changes) => setParts(parts.map((p, i) => (i === index ? { ...p, ...changes } : p)));
  const { busy, error, submit } = useSubmit(async () => {
    if (manual && !values.amount_cents) throw new Error("Bitte einen Betrag eingeben.");
    if (splitting && rest !== 0) throw new Error("Die Teilbeträge ergeben zusammen noch nicht den Betrag des Umsatzes.");
    const { note, excluded, tags, tax_type, tax_amount_cents, ...own } = values;
    if (tax_type && tax_amount_cents > Math.abs(total)) throw new Error("Der steuerlich relevante Teil darf nicht größer sein als der Umsatz.");
    // Nur Geändertes senden: Was von Hand gesetzt ist, fassen Regeln und Zuordnungen später nicht mehr an.
    // Schlagwörter zuerst, denn mit einem neuen Empfänger können Regeln gleich weitere vergeben.
    if (JSON.stringify(tags) !== JSON.stringify(tx.tags)) await api(`/transactions/${tx.id}/tags`, { method: "PUT", body: { tags } });
    await api(`/transactions/${tx.id}`, { method: "PATCH", body: { note, excluded, ...(manual ? own : {}) } });
    if (JSON.stringify(parts) !== saved || (splitting && total !== tx.amount_cents)) {
      await api(`/transactions/${tx.id}/splits`, { method: "PUT", body: parts.map((p) => ({ category_id: p.category_id, amount_cents: p.amount_cents || 0, note: p.note || "" })) });
    }
    const direction = total < 0 ? -1 : 1;
    if (!sameMarks({ ...marks, tax_type, tax_amount_cents }, marks) || (tax_amount_cents && direction !== sign)) {
      await api(`/transactions/${tx.id}/tax`, { method: "PUT", body: { tax_type: tax_type || null, amount_cents: tax_type && tax_amount_cents ? tax_amount_cents * direction : null } });
    }
    await refresh();
    onClose();
  });
  const remove = async () => {
    const text = manual ? `Der von Hand erfasste Umsatz wird gelöscht.${receiptWarning(receipts.length)}` : `Der Umsatz wird gelöscht und beim nächsten Abruf nicht wieder angelegt.${receiptWarning(receipts.length)} Der Kontostand passt danach möglicherweise nicht mehr zur Bank. Soll er nur nicht in den Auswertungen zählen, nutze stattdessen „Nicht auswerten“.`;
    if (!(await confirmAction({ title: "Umsatz löschen?", text, confirm: "Löschen" }))) return;
    try {
      await api(`/transactions/${tx.id}`, { method: "DELETE" });
      onClose();
      await refresh();
      toast("Umsatz gelöscht.", { topic: "category" });
    } catch (e) { toast(e.message, { kind: "error" }); }
  };
  const main = categories.find((c) => c.id === tx.category_id);
  const group = main && (categories.find((c) => c.id === main.parent_id) || main);
  const fitting = !values.tax_type && !splitting && taxTypes.find((t) => t.id === TAX_BY_CATEGORY[group?.slug]);
  const facts = [
    ["Konto", tx.account_name], ["Buchung", dateDe(tx.booking_date)], ["Wertstellung", tx.value_date && tx.value_date !== tx.booking_date && dateDe(tx.value_date)],
    ["Gebucht über", tx.merchant && tx.counterparty],
    ["Zweck", !manual && tx.purpose], ["IBAN", ibanSpaced(tx.counterparty_iban)], ["Art", tx.booking_type], ["Fremdwährung", tx.original_amount],
    ["Gläubiger-ID", tx.creditor_id], ["Mandat", tx.mandate_ref], ["Gegenkonto", tx.peer_account_name],
    [contractLabel(tx), tx.recurring_id && html`<a href=${link("umsaetze", { recurring_id: tx.recurring_id, period: "all" })} onClick=${onClose}>${tx.recurring_name}</a>`],
    ["Herkunft", TYPE_LABEL[tx.source] || tx.source],
  ].filter(([, v]) => v);
  const startSplit = () => setParts([{ category_id: tx.category_id, amount_cents: total, note: "" }, { category_id: null, amount_cents: null, note: "" }]);
  return html`<${Modal} side title=${txName(tx) || "Umsatz"} onClose=${onClose} onSubmit=${submit} footer=${html`
      <button type="button" class="quiet left" onClick=${remove}>Löschen</button>
      <button type="button" onClick=${onClose}>Abbrechen</button><button class="primary" disabled=${busy}>Speichern</button>`}>
    <div class=${`stat-value ${tx.amount_cents > 0 ? "positive" : ""}`}>${signed(tx.amount_cents)}</div>
    <dl class="details">${facts.map(([name, value]) => html`<dt key=${`t${name}`}>${name}</dt><dd key=${`d${name}`}>${value}</dd>`)}</dl>
    <${LinkedOrders} tx=${tx} refresh=${refresh} splitting=${splitting} onSplit=${(next) => setParts(next.map((p) => ({ ...p, category_id: tx.category_id })))} />
    ${manual && html`<div class="form-grid">
      <${Field} label="Betrag" class="full"><${SignedMoneyInput} value=${values.amount_cents} onChange=${(v) => patch({ amount_cents: v })} /><//>
      <${Field} label="Datum"><input type="date" required ...${field("booking_date")} /><//>
      <${Field} label="Empfänger"><input maxlength="200" ...${field("counterparty")} /><//>
      <${Field} label="Verwendungszweck" class="full"><input ...${field("purpose")} /><//></div>`}
    ${!splitting ? html`<${Field} label="Kategorie"><${CategorySelect} value=${tx.category_id} onChange=${(v) => setCategory(tx, v ? Number(v) : null)} />
        <${Origin} tx=${tx} confirm=${() => setCategory(tx, tx.category_id)} /><//>
      <div><button type="button" class="small" onClick=${startSplit}>Auf mehrere Kategorien aufteilen</button></div>`
    : html`<div class="stack" style="gap:8px"><div class="row spread"><h3>Aufteilung</h3><button type="button" class="quiet small" onClick=${() => setParts([])}>Aufteilung entfernen</button></div>
      ${parts.map((part, i) => html`<div key=${i}><div class="row" style="flex-wrap:nowrap">
        <${CategorySelect} aria-label="Kategorie des Teils" value=${part.category_id} onChange=${(v) => setPart(i, { category_id: v ? Number(v) : null })} />
        <span style="width:130px;flex:none"><${MoneyInput} aria-label="Teilbetrag" value=${part.amount_cents == null ? null : part.amount_cents * sign} onChange=${(v) => setPart(i, { amount_cents: v == null ? null : v * sign })} /></span>
        <button type="button" class="quiet icon-only" aria-label="Teil entfernen" disabled=${parts.length <= 2} onClick=${() => setParts(parts.filter((_, j) => j !== i))}><${Icon} name="close" /></button></div>
        ${part.note && html`<span class="hint">${part.note}</span>`}</div>`)}
      <div class="row spread"><button type="button" class="small" onClick=${() => setParts([...parts, { category_id: null, amount_cents: rest || null, note: "" }])}><${Icon} name="plus" />Teil hinzufügen</button>
        <span class="muted">${rest === 0 ? "Geht auf" : html`Rest ${eur(rest * sign)}${" "}<button type="button" class="link" onClick=${() => setPart(parts.length - 1, { amount_cents: (parts[parts.length - 1].amount_cents || 0) + rest })}>dem letzten Teil zuschlagen</button>`}</span></div></div>`}
    <${TagInput} value=${values.tags} onChange=${(tags) => patch({ tags })} />
    <div class="form-grid"><${Field} label="Steuer" class=${values.tax_type ? "" : "full"}><${TaxSelect} value=${values.tax_type} onChange=${(v) => patch({ tax_type: v })} />
        ${fitting && html`<span class="hint">Passt zur Kategorie: <button type="button" class="link" onClick=${() => patch({ tax_type: fitting.id })}>„${fitting.name}“ übernehmen</button></span>`}<//>
      ${values.tax_type && html`<${Field} label="Davon steuerlich relevant" hint="Leer lassen für den ganzen Betrag."><${MoneyInput} placeholder=${eur(Math.abs(total)).replace(/\s?€/, "")} value=${values.tax_amount_cents} onChange=${(v) => patch({ tax_amount_cents: v })} /><//>`}</div>
    <${Receipts} transactionId=${tx.id} items=${receipts} onChange=${() => Promise.all([reloadReceipts(), refresh()])} />
    <${Field} label="Notiz"><textarea ...${field("note")}></textarea><//>
    <${Check} label="Nicht auswerten" hint="Zählt weiter für den Kontostand, aber nicht für Einnahmen, Ausgaben und Forecast." ...${check("excluded")} />
    <${FormError} error=${error} /><//>`;
}

const ORIGIN = { manual: "Von dir zugeordnet", rule: "Deine Regel", learned: "Gelernt aus deinen Zuordnungen", keyword: "Bekanntes Stichwort", transfer: "Als Umbuchung zwischen deinen Konten erkannt" };

/** Woher die Kategorie kommt. Eine vorläufige lässt sich hier gleich bestätigen. */
function Origin({ tx, confirm }) {
  const reason = tx.category_reason || ORIGIN[tx.category_source];
  if (tx.review === 1) return html`<span class="hint">${tx.category_id ? html`<strong>Vorläufig.</strong> ${reason}. <button type="button" class="link" onClick=${confirm}>Stimmt so</button>` : "Hierfür hat Finanzen keinen brauchbaren Vorschlag."}</span>`;
  return reason && html`<span class="hint">${tx.category_source === "manual" ? reason : `Automatisch zugeordnet. ${reason}`}</span>`;
}

const PROVIDER_NAMES = { paypal: "PayPal", amazon: "Amazon" };
const orderText = (order) => [order.provider === "paypal" ? order.merchant : null, ...order.items.map((i) => i.name)].filter(Boolean).join(" · ") || order.merchant;

/** Zahlungen aus PayPal- oder Amazon-Dateien zu diesem Umsatz: ansehen, ändern, als Aufteilung übernehmen. */
function LinkedOrders({ tx, refresh, splitting, onSplit }) {
  const { data, reload } = useApi(`/transactions/${tx.id}/orders`);
  const [choosing, setChoosing] = useState(false);
  if (!data?.provider) return null;
  const name = PROVIDER_NAMES[data.provider];
  if (!data.linked.length && !data.others.length) {
    return html`<p class="hint">Was sich dahinter verbirgt, zeigt Finanzen, sobald du unter <a href=${link("import")}>Datei-Import</a> eine Datei von ${name} einliest.</p>`;
  }
  const save = async (orders) => {
    try {
      await api(`/transactions/${tx.id}/orders`, { method: "PUT", body: { order_ids: orders.map((o) => o.id) } });
      await Promise.all([reload(), refresh()]);
    } catch (e) { toast(e.message, { kind: "error" }); }
  };
  const sum = data.linked.reduce((s, o) => s + o.amount_cents, 0);
  const pieces = data.linked.flatMap((o) => (o.provider === "amazon" && o.items.every((i) => i.amount_cents != null)
    ? o.items.map((i) => ({ note: i.name.slice(0, 200), amount_cents: i.amount_cents })) : [{ note: orderText(o).slice(0, 200), amount_cents: o.amount_cents }]));
  const line = (order, action) => html`<li key=${order.id}><time>${dateDe(order.date)}</time><span class="grow" title=${orderText(order)}>${orderText(order)}</span><span class="num">${signed(order.amount_cents)}</span>${action}</li>`;
  return html`<div class="stack" style="gap:6px"><div class="row spread"><h3>Zahlungen laut ${name}</h3>
      ${data.others.length > 0 && html`<button type="button" class="quiet small" aria-expanded=${choosing} onClick=${() => setChoosing(!choosing)}>${choosing ? "Fertig" : data.linked.length ? "Weitere zuordnen" : "Zuordnen"}</button>`}</div>
    ${data.linked.length ? html`<ul class="simple-list">${data.linked.map((o) => line(o, html`<button type="button" class="quiet icon-only" aria-label=${`Zuordnung zu ${orderText(o)} lösen`} title="Zuordnung lösen" onClick=${() => save(data.linked.filter((x) => x.id !== o.id))}><${Icon} name="close" /></button>`))}</ul>`
      : html`<p class="hint">Noch keine Zahlung zugeordnet.</p>`}
    ${data.linked.length > 0 && sum !== tx.amount_cents && html`<p class="hint">Zusammen ${eur(Math.abs(sum))}, der Umsatz beträgt ${eur(Math.abs(tx.amount_cents))}.</p>`}
    ${choosing && data.others.length > 0 && html`<ul class="simple-list order-choices">${data.others.map((o) => line(o, html`<button type="button" class="small" onClick=${() => save([...data.linked, o])}>Zuordnen</button>`))}</ul>`}
    ${pieces.length > 1 && !splitting && html`<div><button type="button" class="small" onClick=${() => onSplit(pieces)}>${data.provider === "amazon" ? "Nach Artikeln aufteilen" : "Nach Zahlungen aufteilen"}</button></div>`}
  </div>`;
}
