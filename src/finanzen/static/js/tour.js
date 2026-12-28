// Rundgang durch die Demo. Er zeigt auf eine Stelle der Seite und lässt sie bedienbar, damit man sie gleich ausprobieren kann.
import { Icon, toast, useEscape } from "./components.js";
import { go, html, useEffect, useRef, useState } from "./util.js";

// `target`: Wert von data-tour an der gezeigten Stelle. packaging/pruefen.py geht alle Stationen durch und schlägt an, wenn eine fehlt.
export const STATIONS = [
  { page: "", target: "vermoegen", topic: "uebersicht", title: "Die Übersicht", text: "Hier siehst du, was du insgesamt hast, und darunter jedes Konto. Weiter unten folgen Einnahmen und Ausgaben. Fast alles lässt sich anklicken und führt zu den Umsätzen dahinter." },
  { page: "umsaetze", target: "umsatz", topic: "umsaetze", title: "Einen Umsatz öffnen und zuordnen", text: "Klicke auf die Kategorie, um sie zu ändern. Finanzen merkt sich das für diesen Empfänger. Ein Klick auf den Namen zeigt alle Einzelheiten, dort hängst du auch Belege an." },
  { page: "pruefen", target: "frage", topic: "zuordnung", title: "Nur Zweifelhaftes beantworten", text: "Eindeutiges ordnet Finanzen selbst zu. Hier fragt es nach, wenn es unsicher ist. Wähle eine Antwort, sie lässt sich wieder zurücknehmen." },
  { page: "kategorien", target: "regel", topic: "kategorien", title: "Eine Regel anlegen", text: "Soll etwas immer gelten, lege eine Regel an, zum Beispiel: Steht „Bio“ im Empfänger, dann Supermarkt. Die Vorschau zeigt vorher, welche Umsätze betroffen sind." },
  { page: "import", target: "beispieldateien", topic: "import", title: "Eine Datei importieren", text: "So kommen Umsätze herein. Klicke bei einer Beispieldatei auf „Einlesen“ und sieh dir die Vorschau an. Was schon da ist, wird erkannt." },
  { page: "auswertung", target: "auswertung", topic: "auswertung", title: "Wohin das Geld geht", text: "Alle Kategorien über die Monate. Eine Zeile zeigt ihren Verlauf, ein Betrag die Umsätze dahinter. Oben wechselst du zu Jahresvergleich, Schlagwörtern und Steuer." },
  { page: "vertraege", target: "vertraege", topic: "vertraege", title: "Verträge", text: "Regelmäßige Zahlungen erkennt Finanzen von selbst. Mit „Bearbeiten“ trägst du zum Beispiel eine Kündigungsfrist ein und wirst rechtzeitig erinnert." },
  { page: "forecast", target: "was-waere-wenn", topic: "forecast", title: "Der Forecast und „Was wäre, wenn …“", text: "Der Forecast rechnet weiter, wie es bisher lief. Verschiebe hier einen Regler und sieh, wie sich die Linie darüber verändert. Gespeichert wird davon nichts." },
  { page: "sparpotenzial", target: "veraenderung", topic: "sparpotenzial", title: "Was sich verändert hat und warum", text: "Bleibt weniger übrig als vor einem Jahr, steht hier, woran es liegt. Klicke auf eine Zeile, um den Verlauf zu sehen. Darunter folgen höchstens drei Vorschläge, was du tun kannst." },
  { page: "plan", target: "entscheidungen", topic: "mein-plan", title: "Mein Plan", text: "Das große Bild: wo du stehst, was als Nächstes zu entscheiden ist und was in zehn Jahren daraus wird. Klicke auf „Beträge anzeigen“ oder nimm einen Vorschlag an und sieh, wie sich die Rechnung darunter ändert." },
  { page: "einstellungen", target: "sicherungen", topic: "sicherung", title: "Sichern", text: "Lade ab und zu eine Sicherung herunter und lege sie auf einen USB-Stick. Geht der Rechner kaputt, ist sie deine einzige Kopie." },
];

const WAIT = 8000; // so lange darf eine Seite brauchen, bis die Stelle da ist

export function Tour({ page, station, onStation, onEnd, showHelp }) {
  const { page: home, target, topic, title, text } = STATIONS[station];
  const [missing, setMissing] = useState(false);
  const ring = useRef(null), head = useRef(null);
  const away = page !== home;
  const last = station === STATIONS.length - 1;
  const finish = () => { onEnd(); toast("Das war der Rundgang. In der Demo darfst du alles gefahrlos ausprobieren."); };

  useEffect(() => { go(home); head.current.focus({ preventScroll: true }); }, [station]);
  // Der Rahmen folgt der Stelle, auch wenn die Seite nachlädt, sich verschiebt oder die Größe ändert.
  useEffect(() => {
    if (away) return undefined;
    setMissing(false);
    const start = performance.now(), frameBox = ring.current;
    let frame, found = null;
    const follow = () => {
      frame = requestAnimationFrame(follow);
      const element = document.querySelector(`[data-tour="${target}"]`);
      frameBox.hidden = !element;
      if (!element) { if (performance.now() - start > WAIT) setMissing(true); return; }
      const at = element.getBoundingClientRect();
      if (!found) { scrollTo({ top: scrollY + at.top - 70, behavior: matchMedia("(prefers-reduced-motion: reduce)").matches ? "auto" : "smooth" }); setMissing(false); }
      found = element;
      Object.assign(frameBox.style, { left: `${at.left - 6}px`, top: `${at.top - 6}px`, width: `${at.width + 12}px`, height: `${at.height + 12}px` });
    };
    follow();
    return () => { cancelAnimationFrame(frame); frameBox.hidden = true; };
  }, [station, away]);
  useEscape(onEnd, ", .help-panel");
  return html`<div class="tour-ring" ref=${ring} hidden />
    <section class="tour" aria-label="Rundgang" data-missing=${missing ? target : null}>
      <header><h2 ref=${head} tabindex="-1"><span class="muted">${station + 1} von ${STATIONS.length}</span> ${title}</h2><button class="quiet icon-only" aria-label="Rundgang beenden" title="Beenden" onClick=${onEnd}><${Icon} name="close" /></button></header>
      <p>${text}</p>
      <div class="row spread"><button class="link" onClick=${() => showHelp(topic)}>Mehr dazu</button>
        <div class="row">${away && html`<button onClick=${() => go(home)}>Zurück zur Station</button>`}
          <button disabled=${station === 0} onClick=${() => onStation(station - 1)}>Zurück</button>
          <button class="primary" onClick=${last ? finish : () => onStation(station + 1)}>${last ? "Fertig" : "Weiter"}</button></div></div>
    </section>`;
}
