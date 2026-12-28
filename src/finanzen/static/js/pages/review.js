import { api } from "../api.js";
import { Field, FormError, Modal, Notice, PageHead, Segmented, SimilarCategory, Spinner, pickCategory, toast, useStore } from "../components.js";
import { count, dateDe, html, link, percent, signed, useApi, useForm, useLayoutEffect, useRef, useState, useSubmit } from "../util.js";

/** Eine Frage nach der anderen: nur bei Umsätzen, deren Kategorie die Anwendung nicht sicher bestimmen kann. */
export function Review() {
  const { reload: reloadStore } = useStore();
  const { data, error, loading, reload } = useApi("/review");
  // Reihenfolge, je Frage nach ihrem ersten Umsatz: auf „Später“ gelegt → wievieltes Mal, Rest einer geteilten Frage → -1
  const [later, setLater] = useState({});
  const [busy, setBusy] = useState(false);
  const act = async (path, body, message, rethrow) => {
    if (busy) return;
    setBusy(true);
    try {
      const result = await api(path, { body: body ?? {} });
      await Promise.all([reload(), reloadStore()]);
      message?.(result);
    } catch (e) {
      if (rethrow) throw e;
      toast(e.message, { kind: "error" });
    } finally { setBusy(false); }
  };
  const undo = () => act("/review/undo", {}, () => toast("Letzte Antwort zurückgenommen."));
  const turn = (q) => later[q.ids[0]] || 0;
  if (error) return html`<${Notice} kind="error">${error}<//>`;
  if (!data) return html`<${Spinner} />`;
  const queue = [...data.questions].sort((a, b) => turn(a) - turn(b));
  const [question] = queue;
  const split = (ids) => { const rest = question.ids.find((id) => !ids.includes(id)); if (rest) setLater({ ...later, [rest]: -1 }); };
  const answer = (category, mode, ids) => split(ids) || act("/review/answer", { ids, category_id: category.id, mode }, ({ also_cleared: more }) =>
    toast(`„${question.name || "Umsatz"}“ steht jetzt unter ${category.name}.${more ? ` ${count(more, "weiterer Umsatz ist", "weitere Umsätze sind")} damit auch geklärt.` : ""}`, { action: { label: "Rückgängig", run: undo } }));
  const create = (name, parent_id, mode, ids) => split(ids) || act("/review/new-category", { ids, name, parent_id, mode }, ({ also_cleared: more }) =>
    toast(`Kategorie „${name}“ angelegt.${more ? ` ${count(more, "weiterer Umsatz ist", "weitere Umsätze sind")} damit auch geklärt.` : ""}`, { action: { label: "Rückgängig", run: undo } }), true);
  const reject = (name) => act("/review/reject-category", { name }, () => toast(`„${name}“ wird nicht mehr vorgeschlagen.`));
  const older = (active) => act("/review/older", { active }, ({ found }) => active && !found && toast("Bei den älteren Umsätzen gibt es nichts, woran Finanzen zweifelt."));
  const total = data.new_count + data.older_count;
  return html`<${PageHead} title="Zuordnung prüfen" text="Was eindeutig ist, ordnet Finanzen selbst zu. Hier steht nur, was zweifelhaft ist. Aus jeder Antwort lernt die Anwendung.">
      ${data.undo && html`<button onClick=${undo} disabled=${busy}>Letzte Antwort zurücknehmen</button>`}
      ${data.older_count > 0 && html`<button onClick=${() => older(false)} disabled=${busy}>Ältere wieder ausblenden</button>`}<//>
    ${data.created.map((c) => html`<${NewCategoryNotice} key=${`neu${c.id}`} entry=${c} onDone=${() => Promise.all([reload(), reloadStore()])} />`)}
    ${question ? html`<div class="stack" aria-busy=${busy || loading}><p class="muted" aria-live="polite">Noch ${count(total, "Frage", "Fragen")}${question.older ? " zu älteren Umsätzen" : ""}</p>
        <${Question} key=${`${question.ids[0]}-${question.ids.length}`} question=${question} rest=${turn(question) < 0} answer=${answer} create=${create} reject=${reject} busy=${busy} last=${queue.length === 1}
          onLater=${() => setLater({ ...later, [question.ids[0]]: Math.max(0, ...Object.values(later)) + 1 })} onUndo=${data.undo ? undo : null} /></div>`
    : html`<section class="card" data-tour="frage"><p class="empty">Nichts zu prüfen, alle neuen Umsätze sind zugeordnet.</p></section>`}
    ${!data.older_count && html`<section class="card demo-offer"><div><h2>Ältere Umsätze durchgehen</h2>
      <p class="muted">Freiwillig: Finanzen sucht frühere automatische Zuordnungen heraus, bei denen es heute zweifelt oder anders entscheiden würde. Geändert wird nur, was du beantwortest.</p></div>
      <button onClick=${() => older(true)} disabled=${busy}>Ältere Umsätze prüfen</button></section>`}
    <${Learned} key=${`${data.statistics.assigned}-${data.statistics.changed}-${total}`} onChange=${reload} />`;
}

/** Hinweis auf eine Kategorie, die Finanzen von selbst angelegt hat. Auch auf der Übersicht. */
export function NewCategoryNotice({ entry, onDone }) {
  const run = (what, message) => api(`/review/created/${entry.id}/${what}`, { method: "POST" }).then(() => { if (message) toast(message); return onDone(); }, (e) => toast(e.message, { kind: "error" }));
  return html`<${Notice} action=${html`<a href=${link("umsaetze", { category: entry.category_id, period: "all" })}>Ansehen</a>
      <button class="small" onClick=${() => run("undo", `„${entry.name}“ entfernt. Die Umsätze sind wieder wie vorher.`)}>Rückgängig</button>
      <button class="small" onClick=${() => run("seen")}>In Ordnung</button>`}>
    <strong>Neue Kategorie „${entry.name}“</strong>${entry.parent_name && ` unter „${entry.parent_name}“`} für ${count(entry.count, "Umsatz", "Umsätze")}${entry.payees.length > 0 && `, z. B. ${entry.payees.join(", ")}`}. Bisher hatten sie keine passende.<//>`;
}

function NewCategory({ proposal, incoming, create, reject, take, onClose }) {
  const { categories } = useStore();
  const kind = incoming ? "income" : "expense";
  const { values, field } = useForm({ name: proposal.name, parent_id: proposal.parent_id ?? "" });
  const { busy, error, submit } = useSubmit(() => create(values.name.trim(), values.parent_id ? Number(values.parent_id) : null));
  return html`<${Modal} title="Neue Kategorie" onClose=${onClose} onSubmit=${submit} footer=${html`
      ${proposal.usual && html`<button type="button" class="quiet left" onClick=${() => { onClose(); reject(proposal.name); }}>Nicht mehr vorschlagen</button>`}
      <button type="button" onClick=${onClose}>Abbrechen</button><button class="primary" disabled=${busy}>Anlegen und zuordnen</button>`}>
    <${Field} label="Name"><input required maxlength="60" autofocus ...${field("name")} /><//>
    <${SimilarCategory} name=${values.name} kind=${kind} action=${(c) => html`<button type="button" class="small" onClick=${() => { onClose(); take(c); }}>Diese nehmen</button>`} />
    <${Field} label="Gehört zu"><select ...${field("parent_id")} onChange=${field("parent_id").onInput}><option value="">Eigene Hauptkategorie</option>
      ${categories.filter((c) => !c.parent_id && c.kind === kind).map((c) => html`<option value=${c.id} key=${c.id}>${c.name}</option>`)}</select><//>
    <${FormError} error=${error} /><//>`;
}

const HOW = { always: "Immer so", purpose: "Bei diesem Zweck", learn: "Je nach Umsatz", once: "Nur diese Umsätze", ask: "Jedes Mal fragen" };
const EFFECT = {
  always: "Künftige Umsätze dieses Empfängers bekommen dieselbe Kategorie, ohne zu fragen, auch bei anderem Zweck.",
  purpose: "Künftige Umsätze mit diesem Empfänger und diesem Zweck bekommen dieselbe Kategorie. Bei einem anderen Zweck fragt Finanzen nach.",
  learn: "Finanzen achtet auf Zweck und Betrag und fragt nach, solange es nicht eindeutig ist.",
  once: "Gilt nur für das, was hier steht. Die Anwendung lernt nichts daraus.",
  ask: "Finanzen schlägt künftig etwas vor, wartet aber bei jedem Umsatz auf deine Bestätigung.",
};
const SHOWN_AT_ONCE = 5;

function Question({ question, rest, answer: send, create, reject, onLater, onUndo, busy, last }) {
  const [without, setWithout] = useState([]); // abgewählte Umsätze, sie bleiben als eigene Frage stehen
  const [whole, setWhole] = useState(false);
  const [chosen, setMode] = useState(null);
  const [creating, setCreating] = useState(false);
  const all = question.transactions, many = all.length > 1;
  const picked = all.filter((t) => !without.includes(t.id)), ids = picked.map((t) => t.id);
  // Wer eine Frage teilt, sagt damit: Bei diesem Empfänger gibt es Verschiedenes, das sich nicht am Zweck erkennen lässt.
  const modes = without.length ? question.modes.filter((m) => m === "once" || m === "ask") : question.modes;
  const mode = modes.includes(chosen) ? chosen : without.length ? "once" : rest && modes.includes("ask") ? "ask" : modes[0];
  const how = mode === "learn" && question.by_purpose ? "purpose" : mode;
  const answer = (category) => ids.length && send(category, mode, ids);
  const { categories } = useStore();
  const other = useRef(null);
  const choose = async () => {
    const id = await pickCategory(other.current, null, question.incoming ? "income" : "expense");
    const category = categories.find((c) => c.id === id);
    if (category) answer(category);
  };
  // Tasten wirken nur, wenn gerade nichts anderes die Eingabe hat. Sofort nach jeder Änderung, damit keine noch die alte Auswahl abschickt.
  useLayoutEffect(() => {
    const keys = (e) => {
      if (e.ctrlKey || e.metaKey || e.altKey || busy || document.querySelector("dialog[open], .picker") || !ids.length || (/^(INPUT|SELECT|TEXTAREA)$/.test(e.target.tagName) && e.target.type !== "checkbox")) return;
      const hit = question.suggestions[Number(e.key) - 1];
      const run = hit ? () => answer(hit) : { a: choose, n: () => setCreating(true), s: !last && onLater, z: onUndo }[e.key.toLowerCase()];
      if (run) { e.preventDefault(); run(); }
    };
    addEventListener("keydown", keys);
    return () => removeEventListener("keydown", keys);
  });
  const fresh = question.new_category;
  const off = busy || !ids.length;
  return html`<section class="card question" data-tour="frage" aria-labelledby="frage">
    <header class="card-head"><div><h2 id="frage">${question.name || all[0].purpose || "Ohne Namen"}</h2>
        <p>${without.length ? `${picked.length} von ${all.length} Umsätzen ausgewählt` : many ? `${count(all.length, "Umsatz", "Umsätze")} von ${dateDe(question.first_date)} bis ${dateDe(question.last_date)}` : dateDe(question.last_date)}</p></div>
      <strong class=${`stat-value ${question.incoming ? "positive" : ""}`}>${signed(picked.reduce((sum, t) => sum + t.amount_cents, 0))}</strong></header>
    <ul class="simple-list">${(whole ? all : all.slice(0, SHOWN_AT_ONCE)).map((t) => html`<li key=${t.id}>
      ${many && html`<input type="checkbox" checked=${!without.includes(t.id)} aria-label=${`Umsatz vom ${dateDe(t.booking_date)} über ${signed(t.amount_cents)} mit zuordnen`}
        onChange=${(e) => setWithout(e.target.checked ? without.filter((id) => id !== t.id) : [...without, t.id])} />`}<time>${dateDe(t.booking_date)}</time>
      <span class="grow" title=${`${t.counterparty} ${t.purpose}`.trim()}>${t.counterparty && t.counterparty !== question.name && html`<strong>${t.counterparty}</strong> · `}${t.merchant_items || t.purpose || "Ohne Verwendungszweck"}<span class="muted"> · ${t.account_name}</span></span><span class="num">${signed(t.amount_cents)}</span></li>`)}</ul>
    ${many && html`<div class="row"><span class="hint">Passt nicht alles zusammen? Nimm den Haken weg, der Rest bleibt als eigene Frage stehen.</span>
      ${!whole && all.length > SHOWN_AT_ONCE && html`<button class="small" onClick=${() => setWhole(true)}>Alle ${all.length} anzeigen</button>`}
      <button class="small" onClick=${() => { setWithout(without.length ? [] : all.map((t) => t.id)); setWhole(true); }}>${without.length ? "Alle auswählen" : "Einzeln auswählen"}</button></div>`}
    <h3>Wohin gehört das?</h3>
    <div class="answers">
      ${question.suggestions.map((s, i) => html`<button key=${s.id} class="answer" disabled=${off} onClick=${() => answer(s)}>
        <kbd>${i + 1}</kbd><span><strong>${s.name}</strong>${s.parent_name && html`<span class="muted"> · ${s.parent_name}</span>`}<span class="hint">${s.reason}</span></span></button>`)}
      <button class="answer" ref=${other} disabled=${off} onClick=${choose}><kbd>A</kbd><span><strong>${question.suggestions.length ? "Andere Kategorie" : "Kategorie wählen"}</strong><span class="hint">Aus allen Kategorien aussuchen</span></span></button>
      <button class="answer" disabled=${off} onClick=${() => setCreating(true)}><kbd>N</kbd><span><strong>Neue Kategorie${fresh.usual ? ` „${fresh.name}“` : ""}</strong><span class="hint">${fresh.usual ? "Gebräuchlich, gibt es bei dir aber noch nicht" : "Falls keine vorhandene passt"}</span></span></button>
    </div>
    <div class="row spread">${question.modes.length === 1
        ? html`<span class="hint">Weder Händler noch Zweck sind erkennbar, deshalb gilt die Antwort nur für diesen Umsatz.${/paypal/i.test(question.name) && html` Mit der <a href=${link("import")}>Umsatzdatei von PayPal</a> erkennt Finanzen die Händler.`}</span>`
        : html`<div class="stack" style="gap:4px"><span class="field-label">Und beim nächsten Mal?</span>
        <${Segmented} label="Und beim nächsten Mal?" value=${mode} onChange=${setMode} options=${modes.map((m) => [m, m === "once" && ids.length < 2 ? "Nur dieser Umsatz" : HOW[m === "learn" && question.by_purpose ? "purpose" : m]])} />
        <span class="hint">${EFFECT[how]}${mode === "always" && question.others > 0 && html` <strong>Das gilt sofort auch für ${count(question.others, "weiteren offenen Umsatz", "weitere offene Umsätze")} dieses Empfängers.</strong>`}</span></div>`}
      ${!last && html`<button class="quiet" disabled=${busy} onClick=${onLater}><kbd>S</kbd>Später</button>`}</div>
    ${creating && html`<${NewCategory} proposal=${fresh} incoming=${question.incoming} create=${(name, parent_id) => create(name, parent_id, mode, ids)} reject=${reject} take=${answer} onClose=${() => setCreating(false)} />`}
  </section>`;
}

const SHOWN = 12;

/** Was die Anwendung aus den Zuordnungen des Benutzers weiß, einzeln änderbar. */
function Learned({ onChange }) {
  const { data, error, reload } = useApi("/learned");
  const [text, setText] = useState("");
  const [all, setAll] = useState(false);
  if (error) return html`<${Notice} kind="error">${error}<//>`;
  if (!data) return html`<${Spinner} />`;
  const { entries, statistics: s } = data;
  const act = (promise, message) => promise.then(() => { toast(message); return Promise.all([reload(), onChange()]); }, (e) => toast(e.message, { kind: "error" }));
  const key = ({ payee_key, incoming }) => ({ payee_key, incoming });
  const found = entries.filter((e) => `${e.name} ${e.categories.map((c) => c.name).join(" ")}`.toLowerCase().includes(text.trim().toLowerCase()));
  const shown = all || text ? found : found.slice(0, SHOWN);
  return html`<section class="card"><header class="card-head"><div><h2>Was Finanzen gelernt hat</h2>
      <p>${s.assigned ? `Von ${count(s.assigned, "sicher zugeordneten Umsatz", "sicher zugeordneten Umsätzen")} hast du ${s.changed} geändert (${percent(1 - s.changed / s.assigned, 1)} richtig).` : "Sobald Finanzen Umsätze ohne Rückfrage zuordnet, steht hier, wie oft es richtig lag."}</p></div>
      ${entries.length > SHOWN && html`<input type="search" style="width:220px" placeholder="Empfänger oder Kategorie" aria-label="Gelerntes durchsuchen" value=${text} onInput=${(e) => setText(e.target.value)} />`}</header>
    ${!entries.length ? html`<p class="empty">Noch nichts. Ordne einen Umsatz zu, dann merkt sich Finanzen den Empfänger.</p>` : html`<div class="table-scroll"><table>
      <thead><tr><th>Empfänger oder Auftraggeber</th><th>Kategorie</th><th class="num">Zuordnungen</th><th>Vorgehen</th><th></th></tr></thead>
      <tbody>${shown.map((e) => html`<tr key=${`${e.payee_key}${e.incoming}`}><td><a href=${link("umsaetze", { payee: e.payee_key, period: "all" })}>${e.name}</a>${e.incoming && html` <span class="tag">Eingang</span>`}</td>
        <td>${e.categories.map((c) => c.name).join(", ") || "–"}</td><td class="num">${e.count}</td>
        <td><select aria-label=${`Vorgehen bei ${e.name}`} value=${e.mode} onChange=${(ev) => act(api("/learned", { method: "PUT", body: { ...key(e), mode: ev.target.value } }), "Gespeichert.")}>
          <option value="learn">Nach Erfahrung</option><option value="always" disabled=${!e.categories.length}>Immer ${e.categories[0]?.name || "so"}</option><option value="ask">Jedes Mal fragen</option></select></td>
        <td class="actions-cell"><button class="quiet small" title="Die Zuordnungen selbst bleiben" onClick=${() => act(api("/learned/forget", { body: key(e) }), `„${e.name}“ vergessen. Deine bisherigen Zuordnungen bleiben.`)}>Vergessen</button></td></tr>`)}</tbody></table></div>
      ${!shown.length && html`<p class="empty">Nichts gefunden.</p>`}
      ${found.length > shown.length && html`<div style="margin-top:10px"><button class="small" onClick=${() => setAll(true)}>Alle ${found.length} anzeigen</button></div>`}`}</section>`;
}
