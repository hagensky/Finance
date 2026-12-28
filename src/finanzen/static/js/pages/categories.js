import { api } from "../api.js";
import { AccountSelect, CategorySelect, Field, FormError, Icon, Modal, MoneyInput, Notice, PageHead, Segmented, SimilarCategory, Spinner, TagInput, TaxSelect, categoryGroups, toast, useStore } from "../components.js";
import { count, dateDe, eur, html, link, signed, useApi, useDebounced, useEffect, useForm, useState, useSubmit } from "../util.js";

const FIELDS = { any: "Empfänger oder Zweck", counterparty: "Empfänger", purpose: "Verwendungszweck", iban: "IBAN", creditor_id: "Gläubiger-ID" };
const MATCHES = { contains: "enthält", equals: "ist genau", regex: "passt auf Muster" };

export function Categories() {
  const { categories, taxTypes, reload } = useStore();
  const rules = useApi("/rules");
  const [kind, setKind] = useState("expense");
  const [dialog, setDialog] = useState(null);
  const close = () => setDialog(null);
  const refresh = () => Promise.all([reload(), rules.reload()]);
  const act = (promise, text) => promise.then((r) => { toast(text(r)); return refresh(); }, (e) => toast(e.message, { kind: "error" }));
  const run = () => act(api("/categorize", { method: "POST" }), (r) => `${count(r.changed, "Umsatz", "Umsätze")} zugeordnet, ${count(r.transfers, "Umbuchung", "Umbuchungen")} verknüpft.`);
  const line = (c, child) => html`<tr key=${c.id}><td style=${child ? "padding-left:30px" : "font-weight:600"}>${c.name}</td>
    <td class="num">${c.transaction_count > 0 && html`<a href=${link("umsaetze", { category: c.id, period: "all" })}>${c.transaction_count}</a>`}</td>
    <td class="actions-cell"><button class="quiet small" onClick=${() => setDialog(["category", c])}>Bearbeiten</button></td></tr>`;
  return html`<${PageHead} title="Kategorien & Regeln" text="Deine Regeln gehen vor. Ohne passende Regel lernt die Anwendung aus deinen Zuordnungen und nutzt zuletzt eine Liste bekannter Händler. Bei Zweifeln fragt sie nach.">
      <a class="button" href=${link("pruefen")}>Zuordnung prüfen</a>
      <button onClick=${run}>Umsätze neu zuordnen</button><//>
    <div class="grid">
      <section class="card span-5"><header class="card-head"><${Segmented} label="Art" value=${kind} onChange=${setKind} options=${[["expense", "Ausgaben"], ["income", "Einnahmen"], ["transfer", "Umbuchungen"]]} />
          <button class="small" onClick=${() => setDialog(["category", { kind }])}><${Icon} name="plus" />Kategorie</button></header>
        <div class="table-scroll"><table><tbody>${categoryGroups(categories, kind).flatMap(({ top, children }) => [line(top), ...children.map((c) => line(c, true))])}</tbody></table></div></section>
      <section class="card span-7" style="align-self:start"><header class="card-head"><div><h2>Regeln</h2><p>Bei Kategorie und Steuer gewinnt die Regel mit der kleinsten Rangzahl, Schlagwörter vergeben alle passenden.</p></div><button class="small primary" data-tour="regel" onClick=${() => setDialog(["rule", {}])}><${Icon} name="plus" />Regel</button></header>
        ${rules.error ? html`<${Notice} kind="error">${rules.error}<//>` : !rules.data ? html`<${Spinner} />` : !rules.data.length ? html`<p class="empty">Noch keine eigenen Regeln.</p>` : html`<div class="table-scroll"><table>
          <thead><tr><th>Bedingung</th><th>Ergebnis</th><th class="num">Rang</th><th></th></tr></thead>
          <tbody>${rules.data.map((r) => html`<tr key=${r.id} class=${r.active ? "" : "faded"}><td>${FIELDS[r.field]} ${MATCHES[r.match_type]} <strong>„${r.pattern}“</strong>
            ${(r.amount_min != null || r.amount_max != null) && html`<div class="tx-purpose">Betrag ${r.amount_min != null ? `ab ${eur(r.amount_min)} ` : ""}${r.amount_max != null ? `bis ${eur(r.amount_max)}` : ""}</div>`}
            ${r.account_name && html`<div class="tx-purpose">nur ${r.account_name}</div>`}${!r.active && html`<div class="tx-purpose">ausgeschaltet</div>`}</td>
            <td>${r.category_name}${r.tag && html`<div><span class="tag strong">${r.tag}</span></div>`}${r.tax_type && html`<div class="tx-purpose">Steuer: ${taxTypes.find((t) => t.id === r.tax_type)?.name}</div>`}</td><td class="num">${r.priority}</td><td class="actions-cell"><button class="quiet small" onClick=${() => setDialog(["rule", r])}>Bearbeiten</button></td></tr>`)}</tbody></table></div>`}</section>
    </div>
    ${dialog?.[0] === "category" && html`<${CategoryForm} category=${dialog[1]} onClose=${close} onSaved=${refresh} />`}
    ${dialog?.[0] === "rule" && html`<${RuleForm} rule=${dialog[1]} onClose=${close} onSaved=${refresh} />`}`;
}

function CategoryForm({ category, onClose, onSaved }) {
  const { categories } = useStore();
  const exists = Boolean(category.id);
  const [removing, setRemoving] = useState(false);
  const { values, field, patch } = useForm({ name: category.name || "", parent_id: category.parent_id ?? "", move_to: "" });
  const hasChildren = categories.some((c) => c.parent_id === category.id);
  const parents = categories.filter((c) => !c.parent_id && c.kind === category.kind && c.id !== category.id);
  const { busy, error, submit } = useSubmit(async () => {
    if (removing) await api(`/categories/${category.id}${values.move_to ? `?move_to=${values.move_to}` : ""}`, { method: "DELETE" });
    else {
      const parent_id = values.parent_id ? Number(values.parent_id) : null;
      if (exists) await api(`/categories/${category.id}`, { method: "PATCH", body: { name: values.name, ...(parent_id !== category.parent_id ? { parent_id } : {}) } });
      else await api("/categories", { body: { name: values.name, parent_id, kind: category.kind } });
    }
    await onSaved();
    onClose();
  });
  if (removing) {
    return html`<${Modal} title=${`„${category.name}“ löschen`} onClose=${onClose} onSubmit=${submit} footer=${html`<button type="button" onClick=${() => setRemoving(false)}>Zurück</button><button class="danger" disabled=${busy}>Löschen</button>`}>
      ${hasChildren && html`<${Notice} kind="warning">Die Unterkategorien werden mit gelöscht, ihre Umsätze sind danach ohne Kategorie.<//>`}
      <${Field} label=${`Wohin mit ${count(category.transaction_count, "Umsatz", "Umsätzen")}?`}><${CategorySelect} empty="Ohne Kategorie lassen" filter=${(c) => c.id !== category.id && c.parent_id !== category.id} value=${values.move_to} onChange=${(v) => patch({ move_to: v })} /><//><${FormError} error=${error} /><//>`;
  }
  return html`<${Modal} title=${exists ? "Kategorie bearbeiten" : "Kategorie anlegen"} onClose=${onClose} onSubmit=${submit} footer=${html`
      ${exists && html`<button type="button" class="quiet left" onClick=${() => setRemoving(true)}>Löschen</button>`}<button type="button" onClick=${onClose}>Abbrechen</button><button class="primary" disabled=${busy}>Speichern</button>`}>
    <${Field} label="Name"><input required maxlength="60" autofocus ...${field("name")} /><//>
    ${values.name !== category.name && html`<${SimilarCategory} name=${values.name} kind=${category.kind} except=${category.id} />`}
    ${!hasChildren && parents.length > 0 && html`<${Field} label="Gehört zu"><select ...${field("parent_id")} onChange=${field("parent_id").onInput}><option value="">Eigene Hauptkategorie</option>${parents.map((p) => html`<option value=${p.id} key=${p.id}>${p.name}</option>`)}</select><//>`}
    <${FormError} error=${error} /><//>`;
}

function RuleForm({ rule, onClose, onSaved }) {
  const { values, field, patch } = useForm({ field: "any", match_type: "contains", pattern: "", amount_min: null, amount_max: null, account_id: "", category_id: "", priority: 100, active: true, ...rule, tag: rule.tag || "", tax_type: rule.tax_type || "" });
  const body = {
    field: values.field, match_type: values.match_type, pattern: values.pattern, amount_min: values.amount_min, amount_max: values.amount_max,
    account_id: values.account_id ? Number(values.account_id) : null, category_id: Number(values.category_id) || null, tag: values.tag, tax_type: values.tax_type || null, priority: Number(values.priority) || 100, active: Boolean(values.active),
  };
  const [hits, setHits] = useState(null);
  const settled = useDebounced(JSON.stringify(body), 350);
  useEffect(() => {
    const draft = JSON.parse(settled);
    if (!draft.pattern) { setHits(null); return; }
    let active = true;
    // Die Vorschau hängt nur von der Bedingung ab. Ein Ergebnis verlangt das Backend trotzdem.
    api("/rules/preview", { body: { ...draft, category_id: null, tag: "Vorschau", tax_type: null } }).then((r) => active && setHits(r), (e) => active && setHits({ error: e.message }));
    return () => { active = false; };
  }, [settled]);
  const { busy, error, submit } = useSubmit(async () => {
    if (!body.category_id && !body.tag && !body.tax_type) throw new Error("Bitte eine Kategorie, ein Schlagwort oder eine Steuerart wählen.");
    const { changed } = await api(rule.id ? `/rules/${rule.id}` : "/rules", { method: rule.id ? "PUT" : "POST", body });
    await onSaved();
    onClose();
    toast(`Regel gespeichert, ${count(changed, "Umsatz", "Umsätze")} neu zugeordnet.`);
  });
  const remove = () => api(`/rules/${rule.id}`, { method: "DELETE" }).then(async () => { await onSaved(); onClose(); toast("Regel gelöscht."); }, (e) => toast(e.message, { kind: "error" }));
  const select = (name, options) => html`<select ...${field(name)} onChange=${field(name).onInput}>${Object.entries(options).map(([id, text]) => html`<option value=${id} key=${id}>${text}</option>`)}</select>`;
  return html`<${Modal} title=${rule.id ? "Regel bearbeiten" : "Regel anlegen"} onClose=${onClose} onSubmit=${submit} footer=${html`
      ${rule.id && html`<button type="button" class="quiet left" onClick=${remove}>Löschen</button>`}<button type="button" onClick=${onClose}>Abbrechen</button><button class="primary" disabled=${busy}>Speichern</button>`}>
    <div class="form-grid">
      <${Field} label="Wenn">${select("field", FIELDS)}<//><${Field} label="Vergleich">${select("match_type", MATCHES)}<//>
      <${Field} label="Text" class="full" hint="Groß- und Kleinschreibung spielt keine Rolle."><input required maxlength="200" autofocus ...${field("pattern")} /><//>
      <${Field} label="Betrag ab" hint="Ausgaben mit Minus, optional"><${MoneyInput} value=${values.amount_min} onChange=${(v) => patch({ amount_min: v })} /><//><${Field} label="Betrag bis"><${MoneyInput} value=${values.amount_max} onChange=${(v) => patch({ amount_max: v })} /><//>
      <${Field} label="Konto"><${AccountSelect} empty="Alle Konten" value=${values.account_id} onChange=${(v) => patch({ account_id: v })} /><//><${Field} label="Rang" hint="Kleinere Zahl gewinnt."><input type="number" min="1" ...${field("priority")} /><//>
      <${Field} label="Dann Kategorie" class="full"><${CategorySelect} empty="Kategorie nicht festlegen" value=${values.category_id} onChange=${(v) => patch({ category_id: v })} /><//>
      <${TagInput} label="Schlagwort" value=${values.tag ? [values.tag] : []} onChange=${(tags) => patch({ tag: tags[tags.length - 1] || "" })} />
      <${Field} label="Steuer" class="full"><${TaxSelect} value=${values.tax_type} onChange=${(v) => patch({ tax_type: v })} /><//>
    </div>
    <label class="check"><input type="checkbox" checked=${values.active} onChange=${(e) => patch({ active: e.target.checked })} /><span>Regel ist eingeschaltet</span></label>
    ${hits && (hits.error ? html`<p class="hint">${hits.error}</p>` : html`<div><h3>Trifft ${count(hits.count, "vorhandenen Umsatz", "vorhandene Umsätze")}</h3>
      <ul class="simple-list">${hits.examples.map((t) => html`<li key=${t.id}><time>${dateDe(t.booking_date)}</time><span class="grow">${t.counterparty || t.purpose}</span><span class="num">${signed(t.amount_cents)}</span></li>`)}</ul></div>`)}
    <${FormError} error=${error} /><//>`;
}
