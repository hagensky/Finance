import { api } from "../api.js";
import { BarList, ChartCard, LineChart } from "../charts.js";
import { Field, FormError, Icon, Modal, MoneyInput, Notice, PageHead, Spinner, Stat, useStore } from "../components.js";
import { addDays, count, dateDe, decimalDe, eur, eur0, html, link, parseDecimal, percent, signed, today, useApi, useState, useSubmit } from "../util.js";

export function Depot({ params }) {
  const { accounts, reload: reloadStore } = useStore();
  const account = accounts.find((a) => String(a.id) === params.id && a.type === "depot");
  const { data, error, loading, reload } = useApi(account && `/accounts/${account.id}/holdings`);
  const { data: anchors, reload: reloadAnchors } = useApi(account && `/accounts/${account.id}/anchors`);
  const [editing, setEditing] = useState(false);
  const [selected, setSelected] = useState(null);
  if (!account) return html`<${Notice} kind="error">Dieses Depot gibt es nicht. <a href=${link("konten")}>Zu den Konten</a><//>`;
  if (error) return html`<${Notice} kind="error">${error}<//>`;
  if (!data) return html`<${Spinner} />`;
  const { positions } = data;
  const known = positions.length > 0 && positions.every((p) => p.cost_cents != null);
  const cost = positions.reduce((sum, p) => sum + (p.cost_cents || 0), 0);
  const change = (value, paid) => `${value > paid ? "+" : ""}${percent((value - paid) / paid, 1)}`;
  const gain = (value, paid) => `${signed(value - paid)}${paid > 0 ? ` (${change(value, paid)})` : ""}`;
  const since = data.balance_cents - data.sum_cents;
  const refresh = () => Promise.all([reload(), reloadAnchors(), reloadStore()]);
  return html`<${PageHead} title=${account.name} text=${[account.institution, "Depot"].filter(Boolean).join(" · ")}>
      ${account.transaction_count > 0 && html`<a class="button" href=${link("umsaetze", { accounts: account.id, period: "all" })}>Umsätze</a>`}
      <button class="primary" onClick=${() => setEditing(true)}><${Icon} name="plus" />Bestand erfassen</button><//>
    <div class="stats">
      <${Stat} label="Depotwert" value=${eur0(data.balance_cents)} hint=${data.date ? `Bestand vom ${dateDe(data.date)}` : "ohne einzelne Positionen"} />
      ${known && html`<${Stat} label="Kaufwert" term="kaufwert" value=${eur0(cost)} /><${Stat} label=${data.sum_cents < cost ? "Verlust" : "Gewinn"} value=${signed(data.sum_cents - cost, eur0)} hint=${cost > 0 && `${change(data.sum_cents, cost)}, ohne Ausschüttungen und Gebühren`} />`}
      <${Stat} label="Positionen" value=${positions.length} />
    </div>
    ${!positions.length ? html`<section class="card"><p class="empty">Noch keine einzelnen Positionen. Meldet deine Bank sie beim Abruf, erscheinen sie hier von selbst. Sonst trägst du sie mit „Bestand erfassen“ ein.</p></section>`
    : html`<section class="card" aria-busy=${loading}><header class="card-head"><div><h2>Positionen</h2><p>Eine Zeile anklicken zeigt ihren Verlauf.</p></div></header><div class="table-scroll"><table class="plain-hover">
        <thead><tr><th>Wertpapier</th><th class="num">Stück</th><th class="num">Kurs</th><th class="num">Wert</th><th class="num">Kaufwert</th><th class="num">Gewinn oder Verlust</th></tr></thead>
        <tbody>${positions.map((p) => html`<tr key=${p.holding_id} class=${selected === p.holding_id ? "selected" : ""}><td><button class="link tx-name" style="color:inherit" aria-pressed=${selected === p.holding_id} onClick=${() => setSelected(selected === p.holding_id ? null : p.holding_id)}>${p.name}</button>${p.isin && p.isin !== p.name && html`<div class="tx-purpose">${p.isin}</div>`}</td>
            <td class="num">${decimalDe(p.quantity)}</td><td class="num">${decimalDe(p.price)} €</td><td class="num"><strong>${eur(p.value_cents)}</strong></td>
            <td class="num">${p.cost_cents == null ? html`<span class="muted">unbekannt</span>` : eur(p.cost_cents)}</td><td class=${`num ${p.cost_cents != null && p.value_cents > p.cost_cents ? "positive" : ""}`}>${p.cost_cents == null ? "–" : gain(p.value_cents, p.cost_cents)}</td></tr>`)}
          ${since !== 0 && html`<tr><td colspan="3">Seit dem ${dateDe(data.date)} verändert<span class="hint">Umsätze oder ein neuerer Depotwert ohne Positionen</span></td><td class="num">${signed(since)}</td><td colspan="2"></td></tr>`}
          <tr class="total"><td colspan="3">Depotwert</td><td class="num">${eur(data.balance_cents)}</td><td class="num">${known ? eur(cost) : ""}</td><td class="num">${known ? gain(data.sum_cents, cost) : ""}</td></tr></tbody></table></div></section>`}
    <div class="grid">
      <${History} data=${data} anchors=${anchors} selected=${selected} wide=${!positions.length} onReset=${() => setSelected(null)} />
      ${positions.length > 0 && html`<${ChartCard} class="span-5" title="Aufteilung" loading=${loading} table=${{ head: ["Wertpapier", "Wert", "Anteil"], rows: positions.map((p) => [p.name, eur(p.value_cents), data.sum_cents > 0 ? percent(p.value_cents / data.sum_cents, 1) : "–"]) }}>
        <${BarList} color="var(--series-1)" total=${data.sum_cents} limit=${12} onSelect=${(item) => setSelected(item.key)}
          items=${positions.map((p) => ({ key: p.holding_id, label: p.name, value: p.value_cents, text: data.sum_cents > 0 ? percent(p.value_cents / data.sum_cents, 1) : "–" }))} /><//>`}
    </div>
    ${editing && html`<${PositionsForm} account=${account} data=${data} onClose=${() => setEditing(false)} onSaved=${refresh} />`}`;
}

/** Verlauf des Depotwerts oder einer Position. Dazwischen liegen keine Werte, deshalb rastet die Anzeige an den bekannten Tagen ein. */
function History({ data, anchors, selected, wide, onReset }) {
  const holding = data.history.find((h) => h.holding_id === selected);
  const values = new Map(holding ? data.dates.map((d, i) => [d, holding.values[i]])
    : [...(anchors || []).map((a) => [a.date, a.amount_cents]), ...data.dates.map((d, i) => [d, data.history.reduce((sum, h) => sum + h.values[i], 0)]), [today(), data.balance_cents]]);
  const points = [...values].sort(([a], [b]) => (a < b ? -1 : 1)).map(([date, value]) => ({ date, value }));
  const dates = [];
  if (points.length) for (let day = points[0].date; day <= points[points.length - 1].date; day = addDays(day, 1)) dates.push(day);
  const title = holding ? `Verlauf: ${holding.name}` : "Verlauf des Depotwerts";
  return html`<${ChartCard} class=${wide ? "span-12" : "span-7"} title=${title} subtitle="Enthält auch Käufe und Verkäufe." actions=${holding && html`<button class="quiet small" onClick=${onReset}>Ganzes Depot</button>`}
      table=${points.length > 0 && { head: ["Datum", "Wert"], rows: [...points].reverse().map((p) => [dateDe(p.date), eur(p.value)]) }}>
    ${points.length > 1 ? html`<${LineChart} key=${selected} dates=${dates} snap height=${260} label=${title} axis=${dates.length > 1100 ? "years" : dates.length > 62 ? "months" : "days"}
      series=${[{ label: "Wert", color: "var(--series-1)", points }]} endLabels />` : html`<p class="empty">Der Verlauf erscheint, sobald Werte von mindestens zwei Tagen bekannt sind.</p>`}<//>`;
}

const emptyRow = () => ({ key: Math.random(), name: "", isin: "", quantity: "", price: "", cost_cents: null });

function PositionsForm({ account, data, onClose, onSaved }) {
  const [day, setDay] = useState(today());
  const [items, setItems] = useState(data.positions.length ? data.positions.map((p) => ({ key: p.holding_id, name: p.name, isin: p.isin, quantity: decimalDe(p.quantity), price: decimalDe(p.price), cost_cents: p.cost_cents })) : [emptyRow()]);
  const set = (key, changes) => setItems(items.map((i) => (i.key === key ? { ...i, ...changes } : i)));
  const valueOf = (item) => {
    const [quantity, price] = [parseDecimal(item.quantity), parseDecimal(item.price)];
    return quantity == null || price == null ? null : Math.round(Number(quantity) * Number(price) * 100);
  };
  const filled = items.filter((i) => i.name.trim() || i.isin.trim() || i.quantity.trim() || i.price.trim());
  const { busy, error, submit } = useSubmit(async () => {
    const positions = filled.map((item) => {
      const label = item.name.trim() || item.isin.trim();
      const [quantity, price] = [parseDecimal(item.quantity), parseDecimal(item.price)];
      if (!label) throw new Error("Bitte jeder Position einen Namen geben.");
      if (quantity == null || Number(quantity) === 0) throw new Error(`Bitte bei „${label}“ die Stückzahl eintragen. Verkaufte Positionen entfernst du mit dem Kreuz.`);
      if (price == null) throw new Error(`Bitte bei „${label}“ den Kurs eintragen.`);
      return { name: label, isin: item.isin.trim(), quantity, price, cost_cents: item.cost_cents };
    });
    if (!positions.length && !data.positions.length) throw new Error("Bitte mindestens eine Position eintragen.");
    await api(`/accounts/${account.id}/holdings`, { method: "PUT", body: { date: day, positions } });
    await onSaved();
    onClose();
  });
  const decimal = (item, name, label) => html`<input inputmode="decimal" autocomplete="off" class="num" aria-label=${label} value=${item[name]} aria-invalid=${item[name].trim() !== "" && parseDecimal(item[name]) == null} onInput=${(e) => set(item.key, { [name]: e.target.value })} />`;
  return html`<${Modal} wide title=${`Bestand: ${account.name}`} onClose=${onClose} onSubmit=${submit} footer=${html`
      <button type="button" onClick=${onClose}>Abbrechen</button><button class="primary" disabled=${busy}>Speichern</button>`}>
    <p class="muted">Trage den ganzen Bestand eines Tages ein. Seine Summe wird der Depotwert, frühere Tage bleiben für den Verlauf erhalten. Der Kaufwert ist, was du für die Position insgesamt bezahlt hast.</p>
    <div style="width:170px"><${Field} label="Stand vom"><input type="date" required max=${today()} value=${day} onInput=${(e) => setDay(e.target.value)} /><//></div>
    <div class="table-scroll" style="margin:0;padding:0"><table class="edit-table"><thead><tr><th>Wertpapier</th><th>ISIN (optional)</th><th class="num">Stück</th><th class="num">Kurs in €</th><th class="num">Kaufwert (optional)</th><th class="num">Wert</th><th></th></tr></thead>
      <tbody>${items.map((item) => html`<tr key=${item.key}><td><input aria-label="Name" maxlength="200" value=${item.name} onInput=${(e) => set(item.key, { name: e.target.value })} /></td>
        <td style="width:150px"><input aria-label="ISIN" maxlength="20" value=${item.isin} onInput=${(e) => set(item.key, { isin: e.target.value })} /></td>
        <td style="width:105px">${decimal(item, "quantity", "Stück")}</td><td style="width:105px">${decimal(item, "price", "Kurs")}</td>
        <td style="width:130px"><${MoneyInput} aria-label="Kaufwert" placeholder="" value=${item.cost_cents} onChange=${(v) => set(item.key, { cost_cents: v })} /></td>
        <td class="num" style="width:105px;vertical-align:middle">${valueOf(item) == null ? "–" : eur(valueOf(item))}</td>
        <td><button type="button" class="quiet icon-only" aria-label=${`${item.name || "Position"} entfernen`} onClick=${() => setItems(items.filter((i) => i.key !== item.key))}><${Icon} name="close" /></button></td></tr>`)}
        <tr class="total"><td colspan="5"><button type="button" class="small" onClick=${() => setItems([...items, emptyRow()])}><${Icon} name="plus" />Position hinzufügen</button></td><td class="num">${eur(items.reduce((sum, i) => sum + (valueOf(i) || 0), 0))}</td><td></td></tr></tbody></table></div>
    <p class="hint">${count(filled.length, "Position", "Positionen")}. Der Wert in der Liste ist gerundet, gespeichert wird centgenau.</p>
    <${FormError} error=${error} /><//>`;
}
