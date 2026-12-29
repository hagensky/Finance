// Wiederverwendbare Bausteine der Oberfläche.
import { api } from "./api.js";
import { TERMS, TOPICS } from "./help-texts.js";
import {
  PERIODS, centsToInput, createContext, html, link, parseEuro, periodRange, query, today, useApi, useContext, useDebounced, useEffect, useLayoutEffect, useMemo, useRef, useState,
} from "./util.js";

/** Was fast jede Seite braucht: {accounts, categories, tags, taxTypes, reload, session, page, showHelp} */
export const Store = createContext({});
export const useStore = () => useContext(Store);

const ICONS = {
  home: "M3 9.5 10 3l7 6.5M5 8v9h10V8",
  list: "M4 5h12M4 10h12M4 15h8",
  chart: "M4 17V9M10 17V3M16 17v-6",
  trend: "M3 14l5-5 3 3 6-7M13 5h4v4",
  idea: "M7.5 14.5h5M8.5 17.5h3M10 2.5a5 5 0 0 0-3 9c.4.4.5 1.7.5 3h5c0-1.3.1-2.6.5-3a5 5 0 0 0-3-9z",
  repeat: "M4 8a6 6 0 0 1 11-2M16 3v3h-3M16 12a6 6 0 0 1-11 2M4 17v-3h3",
  gauge: "M3 14a7 7 0 1 1 14 0M10 14l3-5",
  wallet: "M3 6h12a2 2 0 0 1 2 2v7H5a2 2 0 0 1-2-2zM3 6l9-3v3M13 11h1",
  upload: "M10 13V3M6 7l4-4 4 4M3 13v4h14v-4",
  bank: "M3 8l7-5 7 5zM5 8v7M10 8v7M15 8v7M3 17h14",
  tag: "M3 3h7l7 7-7 7-7-7zM6.5 6.5h.01",
  flag: "M5 17.5V3M5 3.5h10l-2.5 3.5L15 10.5H5",
  target: "M10 17a7 7 0 1 0 0-14 7 7 0 0 0 0 14zM10 13a3 3 0 1 0 0-6 3 3 0 0 0 0 6zM10 10h.01",
  up: "M10 16V4M5 9l5-5 5 5",
  down: "M10 4v12M5 11l5 5 5-5",
  print: "M6 7V3h8v4M6 14H3V7h14v7h-3M6 11h8v6H6z",
  download: "M10 3v10M6 9l4 4 4-4M3 14v3h14v-3",
  settings: "M4 6h7M15 6h1M4 14h1M9 14h7M13 4v4M7 12v4",
  plus: "M10 4v12M4 10h12",
  clip: "M15.5 9.5l-5.7 5.7a3.2 3.2 0 0 1-4.6-4.6l6.4-6.3a2.1 2.1 0 0 1 3 3L8.4 13.5a1 1 0 0 1-1.5-1.5l5.4-5.3",
  file: "M5 2.5h6.5L15.5 6.5v11H5zM11.5 2.5v4h4M8 10.5h5M8 13.5h5",
  close: "M5 5l10 10M15 5L5 15",
  check: "M4 10l4 4 8-9",
  warning: "M10 3l8 14H2zM10 8v4M10 14.5h.01",
  info: "M10 17a7 7 0 1 0 0-14 7 7 0 0 0 0 14zM10 9v5M10 6.5h.01",
  help: "M10 17a7 7 0 1 0 0-14 7 7 0 0 0 0 14zM8 8a2 2 0 1 1 3 1.7c-.7.4-1 .8-1 1.5M10 13.5h.01",
  phone: "M6 2h8v16H6zM9.5 15.5h1",
  power: "M10 3v7M6 5.5a6.5 6.5 0 1 0 8 0",
  logout: "M8 3H4v14h4M12 6l4 4-4 4M16 10H8",
};
export const Icon = ({ name }) => html`<svg class="icon" viewBox="0 0 20 20" aria-hidden="true"><path d=${ICONS[name]} /></svg>`;

export const Spinner = ({ text = "Wird geladen …" }) => html`<p class="empty" role="status">${text}</p>`;

/** Hinweis mit Symbol und Text, nie nur über Farbe. kind: info | warning | error | success */
export const Notice = ({ kind = "info", children, action }) => html`<div class=${`notice ${kind}`} role=${kind === "error" ? "alert" : null}>
  <${Icon} name=${{ info: "info", success: "check" }[kind] || "warning"} /><div class="notice-text">${children}</div>${action}
</div>`;

export const FormError = ({ error }) => error && html`<${Notice} kind="error">${error}<//>`;

export const Field = ({ label, hint, children, class: extra = "" }) => html`<label class=${`field ${extra}`}>
  <span class="field-label">${label}</span>${children}${hint && html`<span class="hint">${hint}</span>`}
</label>`;

export const Check = ({ label, hint, ...props }) => html`<label class="check"><input type="checkbox" ...${props} />
  <span>${label}${hint && html`<span class="hint">${hint}</span>`}</span></label>`;

/** Betragsfeld. onChange bekommt Cent oder null, solange die Eingabe kein Betrag ist. */
export function MoneyInput({ value, onChange, ...props }) {
  const [text, setText] = useState(centsToInput(value));
  const last = useRef(value);
  useEffect(() => {
    if (value !== last.current) { last.current = value; setText(centsToInput(value)); }
  }, [value]);
  const input = (e) => {
    setText(e.target.value);
    last.current = parseEuro(e.target.value);
    onChange(last.current);
  };
  const invalid = text.trim() !== "" && parseEuro(text) == null;
  return html`<span class="money"><input inputmode="decimal" autocomplete="off" placeholder="0,00" ...${props} value=${text}
    aria-invalid=${invalid} onInput=${input} onBlur=${() => last.current != null && setText(centsToInput(last.current))} /><span>€</span></span>`;
}

let tagInputs = 0;
/** Schlagwörter als Marken mit Eingabefeld. value: Liste von Namen. Enter, Komma oder Verlassen des Felds übernimmt. */
export function TagInput({ value, onChange, label = "Schlagwörter", hint, placeholder = "z. B. Urlaub 2026", options }) {
  const { tags } = useStore();
  const [text, setText] = useState("");
  const id = useMemo(() => `schlagwort-${++tagInputs}`, []);
  const known = options || tags.map((t) => t.name);
  const same = (a, b) => a.toLowerCase() === b.toLowerCase();
  const add = () => {
    const next = [...value];
    for (const name of text.split(",").map((n) => n.trim().slice(0, 60)).filter(Boolean)) {
      if (!next.some((v) => same(v, name))) next.push(known.find((k) => same(k, name)) || name);
    }
    if (next.length > value.length) onChange(next);
    setText("");
  };
  const keys = (e) => {
    if (e.key === "," || (e.key === "Enter" && text.trim())) { e.preventDefault(); add(); }
  };
  return html`<div class="field full"><label class="field-label" for=${id}>${label}</label>
    <div class="tag-input">${value.map((name) => html`<span class="tag strong" key=${name}>${name}<button type="button" class="quiet icon-only"
        aria-label=${`„${name}“ entfernen`} onClick=${() => onChange(value.filter((v) => v !== name))}><${Icon} name="close" /></button></span>`)}
      <input id=${id} list=${`${id}-liste`} maxlength="200" autocomplete="off" placeholder=${value.length ? "Weiteres hinzufügen" : placeholder} value=${text}
        onInput=${(e) => setText(e.target.value)} onKeyDown=${keys} onBlur=${add} /></div>
    <datalist id=${`${id}-liste`}>${known.filter((k) => !value.some((v) => same(v, k))).map((k) => html`<option value=${k} key=${k} />`)}</datalist>
    ${hint && html`<span class="hint">${hint}</span>`}</div>`;
}

/** Steuerart für die Steuererklärung. value/onChange als Text ("" = keine). */
export function TaxSelect({ value, onChange, empty = "Nicht steuerlich relevant", extra, ...props }) {
  const { taxTypes } = useStore();
  return html`<select ...${props} value=${value ?? ""} onChange=${(e) => onChange(e.target.value)}>
    <option value="">${empty}</option>${extra}${taxTypes.map((t) => html`<option key=${t.id} value=${t.id}>${t.name}</option>`)}</select>`;
}

/** Betrag mit Umschalter Ausgabe/Einnahme statt Vorzeichen. */
export function SignedMoneyInput({ value, onChange, ...props }) {
  const [negative, setNegative] = useState(value == null || value <= 0);
  const [amount, setAmount] = useState(value == null ? null : Math.abs(value));
  const change = (isNegative, cents) => {
    setNegative(isNegative);
    setAmount(cents);
    onChange(cents == null ? null : isNegative ? -Math.abs(cents) : Math.abs(cents));
  };
  return html`<span class="signed-money">
    <${Segmented} label="Art" value=${negative ? "out" : "in"} onChange=${(v) => change(v === "out", amount)} options=${[["out", "Ausgabe"], ["in", "Einnahme"]]} />
    <${MoneyInput} value=${amount} onChange=${(cents) => change(negative, cents)} ...${props} />
  </span>`;
}

export const Segmented = ({ options, value, onChange, label }) => html`<span class="segmented" role="group" aria-label=${label}>
  ${options.map(([id, text]) => html`<button type="button" key=${id} aria-pressed=${value === id} onClick=${() => onChange(id)}>${text}</button>`)}
</span>`;

/** Dialogfenster. Das native <dialog> hält den Fokus und schließt mit Escape. */
export function Modal({ title, onClose, children, footer, wide, side, onSubmit }) {
  const ref = useRef(null);
  useLayoutEffect(() => {
    const dialog = ref.current;
    if (!dialog.open) dialog.showModal();
    dialog.querySelector("[autofocus]")?.focus();
    showToastsIn([...openDialogs, ref]);
    return () => { showToastsIn(openDialogs.filter((d) => d !== ref)); dialog.close(); };
  }, []);
  const body = html`<header><h2>${title}</h2><button type="button" class="quiet icon-only" aria-label="Schließen" onClick=${onClose}><${Icon} name="close" /></button></header>
    <div class="modal-body">${children}</div>
    ${footer && html`<footer>${footer}</footer>`}`;
  return html`<dialog ref=${ref} class=${`${wide ? "wide" : ""} ${side ? "side" : ""}`} aria-label=${title} onCancel=${(e) => { e.preventDefault(); onClose(); }}>
    ${onSubmit ? html`<form onSubmit=${onSubmit}>${body}</form>` : html`<div class="modal-content">${body}</div>`}
    <${Toasts} dialog=${ref} />
  </dialog>`;
}

/** Weist beim Benennen einer Kategorie auf eine vorhandene hin, die dasselbe meinen könnte. `except`: die gerade bearbeitete. */
export function SimilarCategory({ name, kind, except, action }) {
  const settled = useDebounced(name.trim());
  const { data } = useApi(settled ? `/categories/like${query({ name: settled, kind })}` : null);
  const found = data?.category;
  if (!settled || !found || found.id === except) return null;
  return html`<${Notice} kind="warning" action=${action?.(found)}>${found.same ? "Es gibt schon" : "Vielleicht passt schon"} <strong>${found.name}</strong>${found.parent_name && ` unter „${found.parent_name}“`}.<//>`;
}

// --- Rückfragen, Meldungen und Kategorieauswahl gibt es einmal pro Anwendung ------------------------

let showConfirm, showPicker;

// Ein offenes Fenster verdeckt und sperrt alles dahinter. Meldungen stehen deshalb immer im obersten.
let toasts = [], openDialogs = [];
const toastViews = new Set();
const setToasts = (next) => { toasts = next; toastViews.forEach((update) => update({})); };
const showToastsIn = (dialogs) => { openDialogs = dialogs; setToasts(toasts); };
const dismiss = (id) => setToasts(toasts.filter((t) => t.id !== id));

function Toasts({ dialog }) {
  const [, update] = useState();
  useLayoutEffect(() => { toastViews.add(update); update({}); return () => toastViews.delete(update); }, []);
  if (openDialogs[openDialogs.length - 1] !== dialog) return null;
  return html`<div class="toasts" aria-live="polite">${toasts.map((t) => html`<div class=${`toast ${t.kind}`} key=${t.id}>
    <${Icon} name=${t.kind === "error" ? "warning" : "check"} /><div class="toast-text"><span>${t.text}</span>
    ${t.actions.map(({ label, run }) => html`<button type="button" class="link" key=${label} onClick=${() => { dismiss(t.id); run(); }}>${label}</button>`)}</div>
    <button type="button" class="quiet icon-only" aria-label="Meldung schließen" onClick=${() => dismiss(t.id)}><${Icon} name="close" /></button>
  </div>`)}</div>`;
}

/** Rückfrage vor nicht umkehrbaren Aktionen. Liefert true oder false. */
export const confirmAction = (options) => new Promise((resolve) => showConfirm({ ...options, resolve }));
/**
 * Kurze Meldung unten rechts, auf Wunsch mit einer Aktion {label, run} oder mehreren. Mit `stay` bleibt sie, bis sie jemand schließt.
 * Mit `topic` ersetzt sie die vorige zum selben Thema.
 */
export const toast = (text, { kind = "success", action, actions = action ? [action] : [], stay, topic } = {}) => {
  const id = Math.random();
  const kept = toasts.filter((t) => !topic || t.topic !== topic);
  setToasts([...kept.filter((t, i) => t.stay || i >= kept.length - 2), { id, text, kind, actions, stay, topic }]);
  if (!stay) setTimeout(() => dismiss(id), !actions.length ? 5000 : topic ? 30000 : 12000);
};
/** Kategorie wählen. Liefert die ID, null (keine Kategorie) oder undefined (abgebrochen). */
export const pickCategory = (anchor, current, kind) =>
  new Promise((resolve) => showPicker({ rect: anchor.getBoundingClientRect(), current, kind, resolve, anchor }));

export function Overlays() {
  const [confirm, setConfirm] = useState(null);
  const [picker, setPicker] = useState(null);
  showConfirm = setConfirm;
  showPicker = (next) => setPicker((old) => { old?.resolve(undefined); return next; });
  const answer = (value) => { confirm.resolve(value); setConfirm(null); };
  return html`
    ${confirm && html`<${Modal} title=${confirm.title} onClose=${() => answer(false)} footer=${html`
        <button onClick=${() => answer(false)}>Abbrechen</button>
        <button class=${confirm.danger === false ? "primary" : "danger"} autofocus onClick=${() => answer(true)}>${confirm.confirm}</button>`}>
      <p>${confirm.text}</p><//>`}
    ${picker && html`<${CategoryPicker} key=${picker.rect.top} ...${picker} onDone=${(id) => { picker.resolve(id); setPicker(null); picker.anchor.focus?.(); }} />`}
    <${Toasts} />`;
}

const fold = (text) => text.toLowerCase().normalize("NFD").replace(/[\u0300-\u036f]/g, "");

function CategoryPicker({ rect, current, kind, onDone }) {
  const { categories } = useStore();
  const [text, setText] = useState("");
  const [index, setIndex] = useState(0);
  const box = useRef(null);
  const words = fold(text).split(/\s+/).filter(Boolean);
  const order = kind === "income" ? ["income", "transfer", "expense"] : ["expense", "transfer", "income"];
  const parents = new Set(categories.map((c) => c.parent_id));
  const items = [
    ...order.flatMap((k) => categoryGroups(categories, k).flatMap((g) => [g.top, ...g.children]))
      // Sammelkategorie „Einnahmen“ nur über ihre Unterkategorien anbieten.
      .filter((c) => c.kind !== "income" || c.parent_id || !parents.has(c.id))
      .filter((c) => words.every((w) => fold(`${c.parent_name || ""} ${c.name}`).includes(w))),
    ...(current && !text ? [{ id: null, name: "Keine Kategorie" }] : []),
  ];
  useEffect(() => { box.current.querySelector("input").focus(); }, []);
  useEffect(() => {
    const outside = (e) => !box.current?.contains(e.target) && onDone(undefined);
    document.addEventListener("pointerdown", outside, true);
    return () => document.removeEventListener("pointerdown", outside, true);
  }, []);
  useEffect(() => { box.current.querySelector("[aria-selected=true]")?.scrollIntoView({ block: "nearest" }); }, [index, text]);
  const keys = (e) => {
    if (e.key === "Escape") onDone(undefined);
    else if (e.key === "Enter") { e.preventDefault(); if (items[index]) onDone(items[index].id); }
    else if (e.key === "ArrowDown" || e.key === "ArrowUp") {
      e.preventDefault();
      setIndex((i) => Math.max(0, Math.min(items.length - 1, i + (e.key === "ArrowDown" ? 1 : -1))));
    }
  };
  const height = 340;
  const below = rect.bottom + height < innerHeight;
  const style = `left:${Math.min(rect.left, innerWidth - 300)}px;${below ? `top:${rect.bottom + 4}px` : `bottom:${Math.max(8, innerHeight - rect.top + 4)}px`};max-height:${height}px`;
  return html`<div class="picker" ref=${box} style=${style} onKeyDown=${keys}>
    <input type="search" placeholder="Kategorie suchen" aria-label="Kategorie suchen" value=${text} onInput=${(e) => { setText(e.target.value); setIndex(0); }} />
    <div role="listbox" class="picker-list">
      ${items.map((c, i) => html`<div key=${c.id} role="option" aria-selected=${i === index} class=${`${c.parent_id && !text ? "sub" : ""} ${c.id === current ? "current" : ""}`}
          onPointerMove=${() => i !== index && setIndex(i)} onClick=${() => onDone(c.id)}>
        ${c.name}${text && c.parent_name && html`<span class="muted"> · ${c.parent_name}</span>`}</div>`)}
      ${!items.length && html`<p class="empty">Keine passende Kategorie.</p>`}
    </div>
  </div>`;
}

/** Hauptkategorien einer Art mit ihren Unterkategorien. */
export const categoryGroups = (categories, kind) =>
  categories.filter((c) => !c.parent_id && (!kind || c.kind === kind))
    .map((top) => ({ top, children: categories.filter((c) => c.parent_id === top.id) }));

const KIND_NAMES = { expense: "Ausgaben", income: "Einnahmen", transfer: "Umbuchungen" };

/** Kategorieauswahl für Formulare und Filter. value/onChange als Text ("" = leer). */
export function CategorySelect({ value, onChange, kinds = ["expense", "income", "transfer"], empty = "Keine Kategorie", extra, filter = () => true, ...props }) {
  const categories = useStore().categories.filter(filter);
  return html`<select ...${props} value=${value ?? ""} onChange=${(e) => onChange(e.target.value)}>
    ${empty && html`<option value="">${empty}</option>`}${extra}
    ${kinds.map((kind) => html`<optgroup key=${kind} label=${KIND_NAMES[kind]}>
      ${categoryGroups(categories, kind).flatMap(({ top, children }) => [
        html`<option key=${top.id} value=${top.id}>${top.name}</option>`,
        ...children.map((c) => html`<option key=${c.id} value=${c.id}>${"\u2003"}${c.name}</option>`),
      ])}</optgroup>`)}
  </select>`;
}

export function AccountSelect({ value, onChange, empty, filter = () => true, ...props }) {
  const { accounts } = useStore();
  return html`<select ...${props} value=${value ?? ""} onChange=${(e) => onChange(e.target.value)}>
    ${empty != null && html`<option value="">${empty}</option>`}
    ${accounts.filter((a) => !a.archived && filter(a)).map((a) => html`<option key=${a.id} value=${a.id}>${a.name}</option>`)}
  </select>`;
}

/** Mehrfachauswahl von Konten. value: "1,3" oder "" für alle. */
export function AccountFilter({ value, onChange }) {
  const { accounts } = useStore();
  const ref = useRef(null);
  const chosen = new Set((value || "").split(",").filter(Boolean).map(Number));
  const active = accounts.filter((a) => !a.archived);
  useEffect(() => {
    const outside = (e) => { if (!ref.current?.contains(e.target)) ref.current?.removeAttribute("open"); };
    document.addEventListener("pointerdown", outside);
    return () => document.removeEventListener("pointerdown", outside);
  }, []);
  const toggle = (id) => {
    if (!chosen.delete(id)) chosen.add(id);
    onChange(chosen.size === active.length ? "" : [...chosen].join(","));
  };
  const text = !chosen.size ? "Alle Konten" : chosen.size === 1 ? accounts.find((a) => chosen.has(a.id))?.name : `${chosen.size} Konten`;
  return html`<details class="dropdown" ref=${ref} onKeyDown=${(e) => e.key === "Escape" && ref.current.removeAttribute("open")}>
    <summary>${text}</summary>
    <div class="dropdown-menu">
      <label class="check"><input type="checkbox" checked=${!chosen.size} onChange=${() => onChange("")} /><span>Alle Konten</span></label><hr />
      ${active.map((a) => html`<label class="check" key=${a.id}><input type="checkbox" checked=${chosen.has(a.id)} onChange=${() => toggle(a.id)} /><span>${a.name}</span></label>`)}
    </div>
  </details>`;
}

/** Zeitraum: Voreinstellungen zuerst, dann freie Eingabe. value: {period, from, to} */
export function PeriodFilter({ value, onChange, all }) {
  const custom = value.period === "custom";
  const choose = (id) => {
    if (id === "custom") {
      const [from, to] = periodRange(value.period) || [value.from || "", value.to || today()];
      onChange({ period: "custom", from, to });
    } else onChange({ period: id, from: "", to: "" });
  };
  return html`<span class="period">
    <${Segmented} label="Zeitraum" value=${value.period} onChange=${choose}
      options=${[...(all ? [["all", "Alle"]] : []), ...PERIODS.map(([id, text]) => [id, text]), ["custom", "Eigener"]]} />
    ${custom && html`<span class="range"><input type="date" aria-label="Von" value=${value.from} max=${value.to || null} onChange=${(e) => onChange({ ...value, from: e.target.value })} />
      <span>bis</span><input type="date" aria-label="Bis" value=${value.to} min=${value.from || null} onChange=${(e) => onChange({ ...value, to: e.target.value })} /></span>`}
  </span>`;
}
/** Gewählter Zeitraum als [von, bis]; null solange unvollständig. */
export function resolvePeriod({ period, from, to }) {
  if (period === "all") return ["", ""];
  if (period !== "custom") return periodRange(period);
  return from && to && from <= to ? [from, to] : null;
}

/** Öffnet die Demo mit erfundenen Daten, getrennt von den eigenen. Erscheint nur, wo es sie gibt. `page` ist die Seite, mit der sie beginnt. */
/** Öffnet die Demo, mit `tour` gleich den Rundgang darin. */
export function DemoButton({ session, page = "", tour, class: extra = "", children = "Mit erfundenen Daten ausprobieren" }) {
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState(null);
  if (!session.demo_offered) return null;
  const open = async () => {
    setBusy(true);
    try { await api("/demo", { method: "POST" }); location.href = `demo/${link(page, { rundgang: tour ? 1 : "" })}`; } catch (e) { setError(e.message); }
    setBusy(false);
  };
  return html`<${FormError} error=${error} /><button type="button" class=${extra} disabled=${busy} onClick=${open}>${busy ? "Demo wird vorbereitet …" : children}</button>`;
}

/** Überschrift einer Seite. Das „?“ öffnet das Hilfethema dieser Seite am Rand, `topic` wählt ein anderes. */
export function PageHead({ title, text, topic, children }) {
  const { page, showHelp } = useStore();
  const help = topic || TOPICS.find((t) => t.pages.includes(page))?.id;
  return html`<header class="page-head"><div><div class="page-title"><h1>${title}</h1>
      ${help && html`<button class="help-button" aria-label="Hilfe zu dieser Seite" title="Hilfe zu dieser Seite" onClick=${() => showHelp(help)}>?</button>`}</div>${text && html`<p>${text}</p>`}</div>
    <div class="page-actions">${children}</div></header>`;
}

/** Escape für etwas, das neben der Seite offen steht. Liegt etwas anderes darüber, schließt sich zuerst das. */
export function useEscape(run, above = "") {
  useEffect(() => {
    const escape = (e) => {
      if (e.key !== "Escape" || e.defaultPrevented || document.querySelector(`dialog[open], .picker, .term-box > span, .dropdown[open]${above}`)) return;
      e.preventDefault(); // ein Tastendruck schließt nur eines
      run();
    };
    addEventListener("keydown", escape, true); // vor allen anderen, solange das Obere noch da ist
    return () => removeEventListener("keydown", escape, true);
  }, [run]);
}

/** Kleines „i“ neben einem Begriff aus `TERMS`. Erklärt beim Darüberfahren, Anklicken und mit der Tastatur, Escape schließt. */
export function Term({ id }) {
  const [open, setOpen] = useState(false);
  const pinned = useRef(false); // angeklickt: bleibt offen, auch wenn die Maus weiterzieht
  const button = useRef(null), box = useRef(null);
  const [title, text] = TERMS[id];
  const show = (value, pin = false) => { pinned.current = value && pin; setOpen(value); };
  useLayoutEffect(() => {
    if (!open) return undefined;
    const at = button.current.getBoundingClientRect(), { offsetWidth: width, offsetHeight: height } = box.current;
    box.current.style.left = `${Math.max(8, Math.min(at.left + at.width / 2 - width / 2, document.documentElement.clientWidth - width - 8))}px`;
    box.current.style.top = `${at.bottom + 6 + height > innerHeight && at.top > height + 6 ? at.top - height - 6 : at.bottom + 6}px`;
    const close = (e) => { if (!button.current?.contains(e.target)) show(false); };
    // Escape schließt nur die Erklärung, nicht auch den Dialog oder die Hilfe dahinter.
    const escape = (e) => { if (e.key === "Escape") { e.preventDefault(); e.stopPropagation(); show(false); } };
    addEventListener("pointerdown", close);
    addEventListener("scroll", close, true);
    addEventListener("keydown", escape, true);
    return () => { removeEventListener("pointerdown", close); removeEventListener("scroll", close, true); removeEventListener("keydown", escape, true); };
  }, [open]);
  return html`<span class="term" onMouseEnter=${() => !open && show(true)} onMouseLeave=${() => !pinned.current && show(false)}>
    <button type="button" ref=${button} aria-label=${`Was heißt „${title}“?`} aria-expanded=${open} onClick=${() => (pinned.current ? show(false) : show(true, true))}
      onFocus=${(e) => e.target.matches(":focus-visible") && show(true)} onBlur=${() => show(false)}>i</button>
    <span class="term-box" role="status">${open && html`<span ref=${box}><strong>${title}</strong>${text}</span>`}</span></span>`;
}

/** Kennzahl mit Vergleich. better: "up" | "down" – welche Richtung erfreulich ist. */
export function Stat({ label, term, value, delta, better = "up", hint }) {
  const good = delta && (better === "up") === delta.positive;
  return html`<div class="stat"><span class="stat-label">${label}${term && html`<${Term} id=${term} />`}</span><span class="stat-value">${value}</span>
    ${delta && html`<span class=${`stat-delta ${good ? "good" : ""}`}>${delta.text}</span>`}
    ${hint && html`<span class="stat-hint">${hint}</span>`}</div>`;
}
