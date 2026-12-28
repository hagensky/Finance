import { Icon, Modal, PageHead } from "../components.js";
import { GROUPS, TOPICS } from "../help-texts.js";
import { count, html, link, replaceRoute, useEffect, useRef, useState } from "../util.js";

const rich = (text) => text.split("*").map((part, i) => (i % 2 ? html`<strong key=${i}>${part}</strong>` : part));
const plain = (block) => (typeof block === "string" ? [block] : block.head ? [block.head] : block.steps || block.list).map((t) => t.replaceAll("*", ""));

function Block({ block }) {
  if (typeof block === "string") return html`<p>${rich(block)}</p>`;
  if (block.head) return html`<h3>${block.head}</h3>`;
  const items = (block.steps || block.list).map((t, i) => html`<li key=${i}>${rich(t)}</li>`);
  return block.steps ? html`<ol class="steps">${items}</ol>` : html`<ul class="steps">${items}</ul>`;
}

/** Ein Hilfethema. Ohne `onTopic` nur der Text: Vor der Anmeldung führt noch kein Weg weiter. */
function Topic({ topic, onTopic, onGo }) {
  return html`<div class="help-topic">${topic.text.map((block, i) => html`<${Block} key=${i} block=${block} />`)}
    ${onTopic && html`<div class="row">${topic.to.map(([page, label, params], i) => html`<a key=${label} class=${`button ${i ? "" : "primary"}`} href=${link(page, params)} onClick=${onGo}>${label}</a>`)}</div>
      <div><h3>Passt dazu</h3><ul class="help-links">${topic.see.map((id) => html`<li key=${id}><button class="link" onClick=${() => onTopic(id)}>${TOPICS.find((t) => t.id === id).title}</button></li>`)}</ul></div>`}</div>`;
}

/** Hilfe am Rand. Die Seite daneben bleibt bedienbar, damit man die Schritte gleich ausführen kann. */
export function HelpPanel({ id, onTopic, onClose }) {
  const topic = TOPICS.find((t) => t.id === id);
  const head = useRef(null);
  useEffect(() => { head.current.focus(); head.current.closest("aside").scrollTo(0, 0); }, [id]);
  useEffect(() => {
    const escape = (e) => { if (e.key === "Escape" && !e.defaultPrevented && !document.querySelector("dialog[open], .picker")) onClose(); };
    addEventListener("keydown", escape);
    return () => removeEventListener("keydown", escape);
  }, [onClose]);
  // Auf schmalen Bildschirmen verdeckt die Hilfe die Seite, dann macht „Dorthin“ sie zu.
  const go = () => matchMedia("(max-width: 760px)").matches && onClose();
  return html`<aside class="help-panel" aria-label="Hilfe">
    <header><h2 ref=${head} tabindex="-1">${topic.title}</h2><button class="quiet icon-only" aria-label="Hilfe schließen" onClick=${onClose}><${Icon} name="close" /></button></header>
    <${Topic} topic=${topic} onTopic=${onTopic} onGo=${go} />
    <p><a href=${link("hilfe")} onClick=${go}>Alle Hilfethemen</a></p></aside>`;
}

/** Was sich ohne Anmeldung lesen lassen muss. */
export function EarlyHelp({ onClose }) {
  return html`<${Modal} title="Hilfe" side onClose=${onClose}>${TOPICS.filter((t) => t.early).reverse().map((t) => html`<section class="stack" key=${t.id}><h2>${t.title}</h2><${Topic} topic=${t} /></section>`)}<//>`;
}

const fold = (text) => text.toLowerCase().replaceAll("ä", "ae").replaceAll("ö", "oe").replaceAll("ü", "ue").replaceAll("ß", "ss");
const FOUND_IN = [["title", 4], ["words", 2]];

/** Themen, in denen jedes Suchwort vorkommt, die passendsten zuerst. Dazu die Stelle im Text. */
function search(text) {
  const words = fold(text).split(/[^a-z0-9]+/).filter((w) => w.length > 1);
  if (!words.length) return [];
  return TOPICS.map((topic) => {
    const lines = topic.text.flatMap(plain);
    let score = 0;
    for (const word of words) {
      const points = FOUND_IN.reduce((sum, [field, value]) => sum + (fold(topic[field]).includes(word) ? value : 0), lines.some((l) => fold(l).includes(word)) ? 1 : 0);
      if (!points) return null;
      score += points;
    }
    return { topic, score, line: lines.find((l) => words.every((w) => fold(l).includes(w))) || lines.find((l) => words.some((w) => fold(l).includes(w))) || lines[0] };
  }).filter(Boolean).sort((a, b) => b.score - a.score);
}

export function Help({ params }) {
  const [text, setText] = useState("");
  const topic = TOPICS.find((t) => t.id === params.thema);
  const open = (id) => { setText(""); location.hash = link("hilfe", { thema: id }); scrollTo(0, 0); };
  const entry = (t, line) => html`<li key=${t.id}><button class="link" onClick=${() => open(t.id)}>${t.title}</button>${line && html`<p class="hint">${line}</p>`}</li>`;
  const found = search(text);
  return html`<${PageHead} title="Hilfe" text="Kurze Anleitungen zu allem, was Finanzen kann. Auf jeder Seite öffnet das „?“ neben der Überschrift das passende Thema." />
    <input type="search" class="help-search" placeholder="Wonach suchst du? Zum Beispiel: Kontostand, Aktien, neuer Rechner" aria-label="Hilfe durchsuchen" value=${text} onInput=${(e) => setText(e.target.value)} />
    ${text.trim().length > 1 ? html`<section class="card" aria-live="polite"><header class="card-head"><h2>${found.length ? count(found.length, "Thema gefunden", "Themen gefunden") : "Nichts gefunden"}</h2></header>
        ${found.length ? html`<ul class="help-links results">${found.map(({ topic: t, line }) => entry(t, line))}</ul>` : html`<p class="muted">Versuche es mit einem einzelnen Wort oder sieh in der Übersicht nach.</p>`}</section>`
    : topic ? html`<section class="card help-page"><button class="link" onClick=${() => replaceRoute("hilfe", {})}>Alle Themen</button><h2>${topic.title}</h2><${Topic} topic=${topic} onTopic=${open} /></section>`
    : html`<div class="grid">${GROUPS.map((group) => html`<section class="card span-6" key=${group}><h2>${group}</h2><ul class="help-links">${TOPICS.filter((t) => t.group === group).map((t) => entry(t))}</ul></section>`)}</div>`}`;
}
