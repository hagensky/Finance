import { api } from "../api.js";
import {
  AccountFilter, AccountSelect, CategorySelect, Check, Field, FormError, Icon, Modal, MoneyInput, Notice, PageHead, PeriodFilter,
  SignedMoneyInput, Spinner, confirmAction, pickCategory, resolvePeriod, toast, useStore,
} from "../components.js";
import {
  count, dateDe, eur, html, ibanSpaced, link, query, replaceRoute, signed, today, useApi, useDebounced, useEffect, useForm, useState,
  useSubmit,
} from "../util.js";

const LIMIT = 100;
const TYPE_LABEL = { manual: "Von Hand erfasst", csv: "Datei-Import", fints: "Bankabruf", demo: "Demo" };

export function Transactions({ params }) {
  const { accounts, categories, reload: reloadStore } = useStore();
  const [text, setText] = useState(params.q || "");
  const search = useDebounced(text);
  const [selected, setSelected] = useState(new Set());
  // Der ganze Umsatz statt nur der Nummer: der Dialog bleibt offen, auch wenn der Umsatz nicht mehr zum Filter passt.
  const [open, setOpen] = useState(null);
  const [adding, setAdding] = useState(false);
  const page = Number(params.page || 0);
  const period = { period: params.period || "3m", from: params.from || "", to: params.to || "" };
  const set = (changes) => { setSelected(new Set()); replaceRoute("umsaetze", { ...params, page: "", ...changes }); };
  useEffect(() => { if (search !== (params.q || "")) set({ q: search }); }, [search]);
  useEffect(() => { setText(params.q || ""); }, [params.q]);

  const range = resolvePeriod(period);
  const { sort = "date" } = params;
  const keys = ["q", "accounts", "category", "kind", "amount_min", "amount_max", "recurring_id", "import_id"];
  const filter = range && { ...Object.fromEntries(keys.map((k) => [k, params[k]])), from: range[0], to: range[1] };
  const { data, error, loading, reload } = useApi(filter && `/transactions${query({ ...filter, sort, limit: LIMIT, offset: page * LIMIT })}`);
  const refresh = () => Promise.all([reload(), reloadStore()]);

  const setCategory = async (tx, id) => {
    try {
      const result = await api(`/transactions/${tx.id}/category`, { method: "PUT", body: { category_id: id } });
      setOpen((current) => (current?.id === tx.id ? { ...current, category_id: id } : current));
      await refresh();
      const name = categories.find((c) => c.id === id)?.name;
      if (result.similar) {
        toast(`„${tx.counterparty}“ steht jetzt unter ${name}.`, {
          action: {
            label: `Auf ${count(result.similar, "ähnlichen Umsatz", "ähnliche Umsätze")} anwenden`,
            run: async () => {
              const { changed } = await api(`/transactions/${tx.id}/category`, { method: "PUT", body: { category_id: id, apply_similar: true } });
              await refresh();
              toast(`${count(changed, "Umsatz", "Umsätze")} zugeordnet.`);
            },
          },
        });
      }
    } catch (e) { toast(e.message, { kind: "error" }); }
  };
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
  const extraFilter = params.recurring_id ? `Vertrag: ${items[0]?.recurring_name || "…"}` : params.import_id ? "Nur aus einem Import" : null;
  const active = keys.some((k) => params[k]) || params.period;

  return html`<${PageHead} title="Umsätze">
      <a class="button" href=${`api/transactions/export.csv${filter ? query({ ...filter, sort }) : ""}`} download>Als CSV exportieren</a>
      <button class="primary" disabled=${!accounts.length} onClick=${() => setAdding(true)}><${Icon} name="plus" />Umsatz erfassen</button>
    <//>
    <div class="filters">
      <input type="search" style="width:260px" placeholder="Name, Zweck, IBAN oder Betrag" aria-label="Umsätze durchsuchen" value=${text} onInput=${(e) => setText(e.target.value)} />
      <${PeriodFilter} all value=${period} onChange=${set} />
    </div>
    <div class="filters" style="margin-top:-8px">
      <${AccountFilter} value=${params.accounts || ""} onChange=${(v) => set({ accounts: v })} />
      <${CategorySelect} aria-label="Kategorie" value=${params.category || ""} onChange=${(v) => set({ category: v })} empty="Alle Kategorien" extra=${html`<option value="none">Ohne Kategorie</option>`} />
      <select aria-label="Art" value=${params.kind || ""} onChange=${(e) => set({ kind: e.target.value })}>
        <option value="">Alle Arten</option><option value="income">Einnahmen</option><option value="expense">Ausgaben</option><option value="transfer">Umbuchungen</option></select>
      <${AmountRange} params=${params} set=${set} />
      ${extraFilter && html`<button class="chip" onClick=${() => set({ recurring_id: "", import_id: "" })} title="Filter entfernen"><span>${extraFilter}</span> ✕</button>`}
      ${active && html`<button class="quiet small" onClick=${() => { setText(""); replaceRoute("umsaetze", {}); }}>Filter zurücksetzen</button>`}
    </div>
    ${error && html`<${Notice} kind="error">${error}<//>`}
    ${selected.size > 0 && html`<div class="selection-bar"><strong>${selected.size} ausgewählt</strong>
      <button onClick=${bulkCategory}>Kategorie setzen</button>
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
        <tbody>${items.map((t) => html`<tr key=${t.id} class=${`clickable ${t.excluded ? "faded" : ""}`} onClick=${(e) => !e.target.closest("button, input, a") && setOpen(t)}>
          <td class="col-check"><input type="checkbox" aria-label="Auswählen" checked=${selected.has(t.id)} onChange=${() => toggle(t.id)} /></td>
          <td class="col-date">${dateDe(t.booking_date)}</td>
          <td class="col-main"><div><button class="link tx-name" style="color:inherit" onClick=${() => setOpen(t)}>${t.counterparty || t.booking_type || "Ohne Namen"}</button>
            ${t.recurring_id && html` <span class="tag" title=${`Vertrag: ${t.recurring_name}`}>Vertrag</span>`}
            ${t.excluded ? html` <span class="tag">nicht ausgewertet</span>` : ""}
            ${t.booking_date > today() && html` <span class="tag">geplant</span>`}</div>
            <div class="tx-purpose" title=${t.purpose}>${[t.purpose, t.note && `Notiz: ${t.note}`].filter(Boolean).join(" · ")}</div></td>
          <td>${t.splits.length ? html`<button class="chip" onClick=${() => setOpen(t)}><span>Aufgeteilt (${t.splits.length})</span></button>`
            : html`<button class=${`chip ${t.category_id ? "" : "none"}`} title=${t.parent_name ? `${t.parent_name} › ${t.category_name}` : null} onClick=${(e) => choose(e, t)}><span>${t.category_name || "Zuordnen"}</span></button>`}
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
    ${adding && html`<${TransactionForm} onClose=${() => setAdding(false)} onSaved=${refresh} accountId=${(params.accounts || "").split(",")[0]} />`}`;
}

function AmountRange({ params, set }) {
  const [range, setRange] = useState([params.amount_min, params.amount_max].map((v) => (v ? Number(v) : null)));
  const settled = useDebounced(range, 400);
  useEffect(() => {
    const next = { amount_min: settled[0] == null ? "" : Math.abs(settled[0]), amount_max: settled[1] == null ? "" : Math.abs(settled[1]) };
    if (String(next.amount_min) !== (params.amount_min || "") || String(next.amount_max) !== (params.amount_max || "")) set(next);
  }, [settled]);
  useEffect(() => { if (!params.amount_min && !params.amount_max) setRange([null, null]); }, [params.amount_min, params.amount_max]);
  return html`<span class="range"><span style="width:110px"><${MoneyInput} aria-label="Betrag ab" placeholder="ab" value=${range[0]} onChange=${(v) => setRange([v, range[1]])} /></span>
    <span style="width:110px"><${MoneyInput} aria-label="Betrag bis" placeholder="bis" value=${range[1]} onChange=${(v) => setRange([range[0], v])} /></span></span>`;
}

/** Umsatz von Hand erfassen, auch für die Zukunft. */
export function TransactionForm({ onClose, onSaved, accountId }) {
  const { accounts, categories } = useStore();
  const usable = accounts.filter((a) => !a.archived);
  const first = usable.find((a) => String(a.id) === String(accountId)) || usable.find((a) => a.type === "cash") || usable[0];
  const { values, field, patch } = useForm({ account_id: first?.id ?? "", booking_date: today(), amount_cents: null, counterparty: "", purpose: "", category_id: "", note: "" });
  const save = async (again) => {
    if (!values.amount_cents) throw new Error("Bitte einen Betrag eingeben.");
    await api("/transactions", { body: { ...values, account_id: Number(values.account_id), category_id: values.category_id ? Number(values.category_id) : null } });
    await onSaved();
    toast("Umsatz gespeichert.");
    if (again) patch({ counterparty: "", purpose: "", note: "", category_id: "" });
    else onClose();
  };
  const { busy, error, submit } = useSubmit(() => save(false));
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
    </div>
    ${imported && html`<${Notice}>Dieses Konto wird von der Bank abgerufen. Taucht dieselbe Buchung dort auf, werden beide zusammengeführt.<//>`}
    ${values.booking_date > today() && html`<${Notice}>Das Datum liegt in der Zukunft. Der Umsatz erscheint im Forecast.<//>`}
    <${FormError} error=${error} /><//>`;
}

function Detail({ tx, onClose, refresh, setCategory }) {
  const manual = tx.source === "manual";
  const { values, field, check, patch } = useForm({ note: tx.note, excluded: Boolean(tx.excluded), booking_date: tx.booking_date, amount_cents: tx.amount_cents, counterparty: tx.counterparty, purpose: tx.purpose });
  const [splitting, setSplitting] = useState(tx.splits.length > 0);
  const [parts, setParts] = useState(tx.splits.length ? tx.splits : [{ category_id: tx.category_id, amount_cents: tx.amount_cents, note: "" }, { category_id: null, amount_cents: null, note: "" }]);
  const sign = tx.amount_cents < 0 ? -1 : 1;
  const total = manual ? values.amount_cents ?? 0 : tx.amount_cents;
  const rest = total - parts.reduce((sum, p) => sum + (p.amount_cents || 0), 0);
  const setPart = (index, changes) => setParts(parts.map((p, i) => (i === index ? { ...p, ...changes } : p)));
  const { busy, error, submit } = useSubmit(async () => {
    if (manual && !values.amount_cents) throw new Error("Bitte einen Betrag eingeben.");
    if (splitting && rest !== 0) throw new Error("Die Teilbeträge ergeben zusammen noch nicht den Betrag des Umsatzes.");
    const { note, excluded, ...own } = values;
    await api(`/transactions/${tx.id}`, { method: "PATCH", body: { note, excluded, ...(manual ? own : {}) } });
    if (splitting || tx.splits.length) {
      await api(`/transactions/${tx.id}/splits`, { method: "PUT", body: splitting ? parts.map((p) => ({ category_id: p.category_id ? Number(p.category_id) : null, amount_cents: p.amount_cents || 0, note: p.note || "" })) : [] });
    }
    await refresh();
    onClose();
  });
  const remove = async () => {
    const text = manual ? "Der von Hand erfasste Umsatz wird gelöscht." : "Der Umsatz wird gelöscht und beim nächsten Abruf nicht wieder angelegt. Der Kontostand passt danach möglicherweise nicht mehr zur Bank. Soll er nur nicht in den Auswertungen zählen, nutze stattdessen „Nicht auswerten“.";
    if (!(await confirmAction({ title: "Umsatz löschen?", text, confirm: "Löschen" }))) return;
    try {
      await api(`/transactions/${tx.id}`, { method: "DELETE" });
      onClose();
      await refresh();
      toast("Umsatz gelöscht.");
    } catch (e) { toast(e.message, { kind: "error" }); }
  };
  const facts = [
    ["Konto", tx.account_name], ["Buchung", dateDe(tx.booking_date)], ["Wertstellung", tx.value_date && tx.value_date !== tx.booking_date && dateDe(tx.value_date)],
    ["Zweck", !manual && tx.purpose], ["IBAN", ibanSpaced(tx.counterparty_iban)], ["Art", tx.booking_type], ["Fremdwährung", tx.original_amount],
    ["Gläubiger-ID", tx.creditor_id], ["Mandat", tx.mandate_ref], ["Gegenkonto", tx.peer_account_name],
    ["Vertrag", tx.recurring_id && html`<a href=${link("umsaetze", { recurring_id: tx.recurring_id, period: "all" })} onClick=${onClose}>${tx.recurring_name}</a>`],
    ["Herkunft", TYPE_LABEL[tx.source] || tx.source],
  ].filter(([, v]) => v);
  return html`<${Modal} side title=${tx.counterparty || "Umsatz"} onClose=${onClose} onSubmit=${submit} footer=${html`
      <button type="button" class="quiet left" onClick=${remove}>Löschen</button>
      <button type="button" onClick=${onClose}>Abbrechen</button><button class="primary" disabled=${busy}>Speichern</button>`}>
    <div class=${`stat-value ${tx.amount_cents > 0 ? "positive" : ""}`}>${signed(tx.amount_cents)}</div>
    <dl class="details">${facts.map(([name, value]) => html`<dt key=${`t${name}`}>${name}</dt><dd key=${`d${name}`}>${value}</dd>`)}</dl>
    ${manual && html`<div class="form-grid">
      <${Field} label="Betrag" class="full"><${SignedMoneyInput} value=${values.amount_cents} onChange=${(v) => patch({ amount_cents: v })} /><//>
      <${Field} label="Datum"><input type="date" required ...${field("booking_date")} /><//>
      <${Field} label="Empfänger"><input maxlength="200" ...${field("counterparty")} /><//>
      <${Field} label="Verwendungszweck" class="full"><input ...${field("purpose")} /><//></div>`}
    ${!splitting ? html`<${Field} label="Kategorie"><${CategorySelect} value=${tx.category_id} onChange=${(v) => setCategory(tx, v ? Number(v) : null)} /><//>
      <div><button type="button" class="small" onClick=${() => setSplitting(true)}>Auf mehrere Kategorien aufteilen</button></div>`
    : html`<div class="stack" style="gap:8px"><div class="row spread"><h3>Aufteilung</h3><button type="button" class="quiet small" onClick=${() => setSplitting(false)}>Aufteilung entfernen</button></div>
      ${parts.map((part, i) => html`<div class="row" key=${i} style="flex-wrap:nowrap">
        <${CategorySelect} aria-label="Kategorie des Teils" value=${part.category_id} onChange=${(v) => setPart(i, { category_id: v ? Number(v) : null })} />
        <span style="width:130px;flex:none"><${MoneyInput} aria-label="Teilbetrag" value=${part.amount_cents == null ? null : part.amount_cents * sign} onChange=${(v) => setPart(i, { amount_cents: v == null ? null : v * sign })} /></span>
        <button type="button" class="quiet icon-only" aria-label="Teil entfernen" disabled=${parts.length <= 2} onClick=${() => setParts(parts.filter((_, j) => j !== i))}><${Icon} name="close" /></button></div>`)}
      <div class="row spread"><button type="button" class="small" onClick=${() => setParts([...parts, { category_id: null, amount_cents: rest || null, note: "" }])}><${Icon} name="plus" />Teil hinzufügen</button>
        <span class="muted">${rest === 0 ? "Geht auf" : html`Rest ${eur(rest * sign)}${" "}<button type="button" class="link" onClick=${() => setPart(parts.length - 1, { amount_cents: (parts[parts.length - 1].amount_cents || 0) + rest })}>dem letzten Teil zuschlagen</button>`}</span></div></div>`}
    <${Field} label="Notiz"><textarea ...${field("note")}></textarea><//>
    <${Check} label="Nicht auswerten" hint="Zählt weiter für den Kontostand, aber nicht für Einnahmen, Ausgaben und Forecast." ...${check("excluded")} />
    <${FormError} error=${error} /><//>`;
}
