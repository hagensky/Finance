import { api } from "./api.js";
import { Icon, Notice, Overlays, Spinner, Store, confirmAction, toast } from "./components.js";
import { html, link, readRoute, render, replaceRoute, useCallback, useEffect, useErrorBoundary, useRef, useState } from "./util.js";
import { Login, RenewRecoveryKey, ShowRecoveryKey } from "./pages/login.js";
import { Dashboard } from "./pages/dashboard.js";
import { Transactions } from "./pages/transactions.js";
import { Review } from "./pages/review.js";
import { Reports } from "./pages/reports.js";
import { Savings } from "./pages/savings.js";
import { Forecast } from "./pages/forecast.js";
import { Contracts } from "./pages/contracts.js";
import { Budgets } from "./pages/budgets.js";
import { Accounts } from "./pages/accounts.js";
import { Imports } from "./pages/imports.js";
import { Bank } from "./pages/bank.js";
import { Categories } from "./pages/categories.js";
import { Plan } from "./pages/plan.js";
import { Goals } from "./pages/goals.js";
import { Depot } from "./pages/depot.js";
import { Loan } from "./pages/loan.js";
import { Settings } from "./pages/settings.js";
import { Help, HelpPanel } from "./pages/help.js";
import { Tour } from "./tour.js";

// [Adresse, Titel, Symbol, Komponente]
const PAGES = [
  ["", "Übersicht", "home", Dashboard],
  ["plan", "Mein Plan", "flag", Plan],
  ["umsaetze", "Umsätze", "list", Transactions],
  ["auswertung", "Auswertung", "chart", Reports],
  ["sparpotenzial", "Sparpotenzial", "idea", Savings],
  ["forecast", "Forecast", "trend", Forecast],
  ["vertraege", "Verträge", "repeat", Contracts],
  ["budgets", "Budgets", "gauge", Budgets],
  ["sparziele", "Sparziele", "target", Goals],
];
const ADMIN = [
  ["konten", "Konten", "wallet", Accounts],
  ["bank", "Bankverbindung", "bank", Bank],
  ["import", "Datei-Import", "upload", Imports],
  ["kategorien", "Kategorien & Regeln", "tag", Categories],
  ["einstellungen", "Einstellungen", "settings", Settings],
  ["hilfe", "Hilfe", "help", Help],
];

// Seiten ohne eigenen Menüpunkt. [Adresse, Titel, im Menü markierte Seite, Komponente]
const SUB_PAGES = [["pruefen", "Zuordnung prüfen", "umsaetze", Review], ["depot", "Depot", "konten", Depot], ["kredit", "Kredit", "konten", Loan]];

function NavLink({ page, current }) {
  const [path, title, icon] = page;
  return html`<a href=${link(path)} aria-current=${current === path ? "page" : null}><${Icon} name=${icon} />${title}</a>`;
}

function Page({ component: Component, params }) {
  const [error, reset] = useErrorBoundary();
  if (error) {
    return html`<${Notice} kind="error" action=${html`<button class="small" onClick=${reset}>Erneut versuchen</button>`}>
      Diese Seite konnte nicht angezeigt werden (${error.message}).<//>`;
  }
  return html`<${Component} params=${params} />`;
}

/** Die Demo innerhalb der Anwendung neu anlegen. Zuständig ist die eigentliche Anwendung, eine Ebene höher. */
async function startOver(setRenewing) {
  if (!(await confirmAction({ title: "Demo von vorn beginnen?", text: "Alles, was du in der Demo geändert hast, wird verworfen. Deine eigenen Daten sind davon nicht betroffen.", confirm: "Von vorn beginnen" }))) return;
  setRenewing(true); // Die alte Demo nicht mehr bedienen lassen: Was dort noch passiert, ginge beim Neuladen verloren.
  try { await api("/demo", { body: { fresh: true }, base: "../api" }); location.hash = ""; location.reload(); } catch (e) { setRenewing(false); toast(e.message, { kind: "error" }); }
}

function Shell({ session, onLogout, onRecoveryKey, onQuit }) {
  const [route, setRoute] = useState(readRoute);
  const [shared, setShared] = useState(null);
  const [renewing, setRenewing] = useState(false);
  const [help, setHelp] = useState(null); // Thema, das gerade am Rand steht
  const [station, setStation] = useState(null); // Rundgang, nur in der Demo
  const startTour = useCallback(() => setStation(0), []);
  const opener = useRef(null);
  const showHelp = useCallback((id) => { opener.current ??= document.activeElement; setHelp(id); }, []);
  const closeHelp = useCallback(() => { setHelp(null); opener.current?.focus(); opener.current = null; }, []);
  const reload = useCallback(async () => {
    const [accounts, categories, tags, taxTypes] = await Promise.all(["/accounts", "/categories", "/tags", "/tax/types"].map((path) => api(path)));
    setShared({ accounts, categories, tags, taxTypes });
  }, []);
  useEffect(() => {
    reload().catch((error) => error.status !== 401 && toast(error.message, { kind: "error" }));
    const update = () => setRoute(readRoute());
    addEventListener("hashchange", update);
    return () => removeEventListener("hashchange", update);
  }, []);
  // „Rundgang starten“ außerhalb der Demo führt mit diesem Zusatz hierher.
  useEffect(() => { if (route.params.rundgang) { replaceRoute(route.page, {}); if (session.demo) startTour(); } }, [route]);
  const current = [...PAGES, ...ADMIN, ...SUB_PAGES].find((p) => p[0] === route.page) || PAGES[0];
  const marked = SUB_PAGES.includes(current) ? current[2] : current[0];
  useEffect(() => {
    document.title = `${current[1]} · Finanzen${session.demo ? " (Demo)" : ""}`;
    scrollTo(0, 0);
  }, [current[0]]);

  return html`<${Store.Provider} value=${{ accounts: [], categories: [], tags: [], taxTypes: [], ...shared, reload, session, showRecoveryKey: onRecoveryKey, page: current[0], showHelp, startTour }}>
    ${renewing ? html`<div class="login"><div class="card"><${Spinner} text="Demo wird neu angelegt …" /></div></div>` : html`<div class=${`shell ${help ? "with-help" : ""} ${station == null ? "" : "with-tour"}`}>
      <nav class="sidebar" aria-label="Hauptmenü">
        <div class="brand"><img src="favicon.svg" alt="" />Finanzen</div>
        ${PAGES.map((p) => html`<${NavLink} key=${p[0]} page=${p} current=${marked} />`)}
        <div class="nav-label">Verwalten</div>
        ${ADMIN.map((p) => html`<${NavLink} key=${p[0]} page=${p} current=${marked} />`)}
        ${(!session.demo || onQuit) && html`<div class="sidebar-foot">
          ${!session.demo && html`<button class="quiet" onClick=${onLogout}><${Icon} name="logout" />Abmelden</button>`}
          ${onQuit && html`<button class="quiet" onClick=${onQuit}><${Icon} name="power" />Beenden</button>`}</div>`}
      </nav>
      <div>
        ${session.demo && html`<div class="demo-bar"><span><strong>Demo:</strong> Alles hier ist erfunden${session.embedded ? " und getrennt von deinen Daten" : ""}. Änderungen werden beim Beenden verworfen.</span>
          <span class="row">${station == null && html`<button class="link" onClick=${startTour}>Rundgang starten</button>`}${session.embedded && html`<button class="link" onClick=${() => startOver(setRenewing)}>Von vorn beginnen</button><a class="button small" href="../">Demo verlassen</a>`}</span></div>`}
        <main>${shared ? html`<${Page} key=${`${current[0]}${marked === "konten" ? route.params.id || "" : ""}`} component=${current[3]} params=${route.params} />` : html`<${Spinner} />`}</main>
      </div>
      ${help && html`<${HelpPanel} id=${help} onTopic=${setHelp} onClose=${closeHelp} />`}
      ${station != null && html`<${Tour} page=${current[0]} station=${station} onStation=${setStation} onEnd=${() => setStation(null)} showHelp=${showHelp} />`}
    </div>`}
    <${Overlays} />
  <//>`;
}

function App() {
  const [session, setSession] = useState(null);
  const [error, setError] = useState(null);
  const [ended, setEnded] = useState(false);
  const [recoveryKey, setRecoveryKey] = useState(null); // steht nur hier, bis er notiert ist
  const check = useCallback(() => api("/session").then((s) => { setSession(s); setError(null); }, (e) => setError(e.message)), []);
  useEffect(() => {
    check();
    addEventListener("finanzen:logged-out", check);
    return () => removeEventListener("finanzen:logged-out", check);
  }, []);
  // Ohne Konsole beendet sich das Programm, wenn sich länger keine offene Seite meldet.
  useEffect(() => {
    if (!session?.desktop || ended) return undefined;
    let missed = 0;
    const timer = setInterval(() => api("/session").then(() => { missed = 0; }, (e) => { if (e.status === 0 && (missed += 1) > 1) setEnded(true); }), 60000);
    return () => clearInterval(timer);
  }, [session?.desktop, ended]);
  const quit = () => api("/quit", { method: "POST" }).then(() => setEnded(true), (e) => setError(e.message));
  if (ended) {
    return html`<div class="login"><div class="card"><div class="brand"><img src="favicon.svg" alt="" />Finanzen</div>
      <p><strong>Finanzen ist beendet.</strong> Deine Daten sind gesperrt, du kannst diese Seite schließen.</p>
      <p class="muted">Zum Weiterarbeiten öffne Finanzen wieder über das Symbol auf dem Desktop oder im Startmenü.</p></div></div>`;
  }
  if (error) {
    return html`<div class="login"><div class="card"><${Notice} kind="error">${error}<//><button onClick=${check}>Erneut versuchen</button></div></div>`;
  }
  if (!session) return html`<${Spinner} />`;
  if (!session.authenticated) return html`<${Login} session=${session} onQuit=${session.desktop && quit} onDone=${(key) => { setRecoveryKey(key); return check(); }} />`;
  if (recoveryKey) return html`<${ShowRecoveryKey} value=${recoveryKey} onDone=${() => { setRecoveryKey(null); return check(); }} />`;
  if (session.recovery_pending) return html`<${RenewRecoveryKey} onKey=${setRecoveryKey} />`;
  const logout = () => api("/logout", { method: "POST" }).then(check);
  return html`<${Shell} session=${session} onLogout=${logout} onRecoveryKey=${setRecoveryKey} onQuit=${session.desktop && quit} />`;
}

render(html`<${App} />`, document.getElementById("app"));

// Eine Datei neben der Ablagefläche fallen zu lassen, würde sie statt der Anwendung öffnen und ungespeicherte Eingaben verwerfen.
// Dateifelder nehmen abgelegte Dateien selbst an.
for (const type of ["dragover", "drop"]) addEventListener(type, (e) => { if (e.dataTransfer?.types.includes("Files") && !e.target.closest?.('input[type="file"]')) e.preventDefault(); });
