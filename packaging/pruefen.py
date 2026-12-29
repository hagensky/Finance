"""Spielt das fertige Programm so durch, wie es jemand ohne Vorkenntnisse benutzen würde.

    python packaging/pruefen.py --setup dist/Finanzen-Setup.exe     Windows: mit Installation, Update und Deinstallation
    python packaging/pruefen.py --programm dist/Finanzen/Finanzen   nur das Programm

Braucht playwright, unter Windows zusätzlich pywinauto und pillow. Alle Daten sind erfunden und liegen in einem
Wegwerf-Verzeichnis. Die Bankadresse zeigt absichtlich ins Leere.
"""

from __future__ import annotations

import argparse
import json
import os
import ssl
import subprocess
import sys
import tempfile
import threading
import time
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path

from playwright.sync_api import Page, expect, sync_playwright

sys.path.insert(0, str(Path(__file__).parents[1] / "tests"))
import samples  # noqa: E402

PASSWORD = "nur-zum-pruefen"  # noqa: S105
WINDOWS = sys.platform == "win32"


class Disturbed(BaseHTTPRequestHandler):
    """Bankserver mit einer Störung."""

    def do_POST(self) -> None:
        self.rfile.read(int(self.headers["Content-Length"]))
        self.send_error(503)

    def log_message(self, *_args) -> None:
        pass


def wait_for(condition, seconds: float, what: str):
    deadline = time.monotonic() + seconds
    while time.monotonic() < deadline:
        if result := condition():
            return result
        time.sleep(0.2)
    raise SystemExit(f"FEHLER: {what} (nach {seconds} s)")


class Check:
    def __init__(self, program: Path | None, setup: Path | None, pictures: Path) -> None:
        self.setup, self.pictures = setup, pictures
        self.program = program or Path(os.environ["LOCALAPPDATA"], "Programs", "Finanzen", "Finanzen.exe")
        if setup and self.program.exists():
            raise SystemExit("Finanzen ist hier schon installiert. Die Prüfung würde es am Ende entfernen.")
        self.data = Path(tempfile.mkdtemp(prefix="finanzen-pruefen-")) / "Daten mit Ümlaut"
        os.environ["FINANZEN_DATA_DIR"] = str(self.data)  # erben Installationsprogramm und Programm
        self.count = 0
        pictures.mkdir(parents=True, exist_ok=True)

    def done(self, text: str) -> None:
        print(f"ok  {text}", flush=True)

    def picture(self, name: str, page: Page | None = None) -> None:
        self.count += 1
        path = self.pictures / f"{self.count:02}-{name}.png"
        if page:
            page.screenshot(path=path)
        elif WINDOWS:
            from PIL import ImageGrab

            ImageGrab.grab().save(path)

    # --- Programm ---------------------------------------------------------------------------------

    def url(self) -> str | None:
        try:
            return f"http://127.0.0.1:{json.loads((self.data / 'laeuft.json').read_text('utf-8'))['port']}"
        except (OSError, ValueError):
            return None

    def start(self, *options: str) -> subprocess.Popen:
        return subprocess.Popen([self.program, "--kein-browser", *options])  # noqa: S603

    def start_and_wait(self) -> str:
        before = time.monotonic()
        process = self.start()
        url = wait_for(lambda: self.url() or process.poll() is not None, 40, "Programm startet nicht")
        if process.poll() is not None:
            raise SystemExit("FEHLER: Programm hat sich beim Start beendet")
        self.done(f"gestartet in {time.monotonic() - before:.1f} s")
        return url

    def is_running(self, *names: str) -> bool:
        tasks = subprocess.run(["tasklist"], capture_output=True, check=True).stdout.lower()  # noqa: S607
        return any(name.lower().encode() in tasks for name in names)

    def ended(self) -> bool:
        return not self.is_running("Finanzen.exe") if WINDOWS else self.url() is None

    # --- Installation -----------------------------------------------------------------------------

    def install_by_hand(self) -> None:
        """Doppelklick auf das Installationsprogramm, dann nur die vorgeschlagenen Knöpfe drücken."""
        from pywinauto import Desktop

        subprocess.Popen([self.setup])  # noqa: S603
        window = Desktop(backend="win32").window(title_re="Setup - Finanzen.*", class_name="TWizardForm")
        window.wait("visible enabled ready", timeout=60)
        self.picture("setup-anfang")
        self.show("Installation, erste Seite", window)
        window.child_window(title_re="&?Installieren", class_name="TNewButton").click()
        finish = window.child_window(title_re="&?Fertigstellen", class_name="TNewButton")
        finish.wait("visible enabled ready", timeout=180)
        self.picture("setup-fertig")
        self.show("Installation, letzte Seite", window)
        finish.click()
        self.done("von Hand installiert")

    def show(self, what: str, window) -> str:
        texts = [c.window_text().strip() for c in window.descendants() if c.is_visible() and c.window_text().strip()]
        print(f"    {what}: {' | '.join(texts)}", flush=True)
        return " ".join(texts)

    def window_titles(self) -> list[str]:
        import win32gui

        found = []
        win32gui.EnumWindows(lambda handle, _: found.append((win32gui.GetClassName(handle), win32gui.GetWindowText(handle))), None)
        return [title for kind, title in found if title and ("Chrome_Widget" in kind or "Mozilla" in kind)]

    def browser_opened(self) -> bool:
        return any("Finanzen" in title for title in self.window_titles())

    def dialogs(self, answers: tuple[str, ...], finished) -> str:
        """Meldungen wegklicken, bis `finished` zutrifft und keine mehr kommt. Liefert ihre Texte."""
        from pywinauto import Desktop

        def open_dialogs():
            for window in Desktop(backend="win32").windows(class_name="#32770", visible_only=True):
                yield window, f"{window.window_text()} | {' '.join(c.window_text() for c in window.children())}"

        texts, quiet_since, deadline = [], time.monotonic(), time.monotonic() + 60
        while time.monotonic() - quiet_since < 4 or not finished():
            if time.monotonic() > deadline:
                raise SystemExit(f"FEHLER: Meldungen nehmen kein Ende: {[text for _, text in open_dialogs()]}")
            for window, text in open_dialogs():
                button = next((b for b in window.children(class_name="Button") if b.window_text().strip("&") in answers), None)
                if button and "Finanz" in text:
                    self.picture("meldung")
                    texts.append(text)
                    print(f"    Meldung: {text}", flush=True)
                    button.click()
                    quiet_since = time.monotonic()
            time.sleep(0.3)
        return " ".join(texts)

    def start_problem(self) -> None:
        """Ohne Konsole muss ein Startfehler als Fenster erscheinen."""
        broken = self.data.parent / "ist-eine-datei"
        broken.touch()
        process = subprocess.Popen([self.program, "--kein-browser"], env={**os.environ, "FINANZEN_DATA_DIR": str(broken)})  # noqa: S603
        assert "konnte nicht gestartet werden" in self.dialogs(("OK",), lambda: process.poll() is not None)
        self.done("Startfehler wird angezeigt")

    def uninstall_by_hand(self) -> None:
        normal = Path(os.environ["APPDATA"], "Finanzen")
        if os.environ.get("CI"):
            normal.mkdir(exist_ok=True)  # nur auf Wegwerf-Rechnern: löst den Hinweis auf die verbliebenen Daten aus
        subprocess.Popen([self.program.parent / "unins000.exe"])  # noqa: S603
        texts = self.dialogs(("Ja", "Yes", "OK"), lambda: not self.is_running("unins", "_iu"))
        assert str(normal) in texts or not normal.exists()

    def run_silently(self, program: Path) -> None:
        subprocess.run([program, "/VERYSILENT", "/SUPPRESSMSGBOXES", "/NORESTART"], check=True, timeout=300)  # noqa: S603

    def shortcuts(self) -> list[str]:
        menu = Path(os.environ["APPDATA"], "Microsoft", "Windows", "Start Menu", "Programs", "Finanzen")
        desktop = Path(os.environ["USERPROFILE"], "Desktop", "Finanzen.lnk")
        return sorted(p.name for p in [*menu.glob("*"), desktop] if p.exists())

    # --- Ablauf -----------------------------------------------------------------------------------

    def try_demo(self, page: Page, url: str) -> None:
        """Vor der Einrichtung in die Demo, dort eine Datei einlesen und Umsätze abrufen, dann zurück."""
        page.goto(url)
        page.get_by_role("button", name="Mit erfundenen Daten ausprobieren").click()
        expect(page.get_by_text("Gesamtvermögen")).to_be_visible()
        self.picture("demo", page)
        self.tour(page)
        page.get_by_role("link", name="Mein Plan").click()
        page.get_by_role("button", name="So machen").first.click()
        decided = page.get_by_role("listitem").filter(has_text="Kredite vor den Zielen bezahlen")
        expect(decided).to_contain_text("Schuldenfrei im")
        self.picture("mein-plan", page)
        decided.get_by_role("button", name="Zurücknehmen").click()
        expect(decided).to_have_count(0)
        self.done("Entscheidung in „Mein Plan“ getroffen und zurückgenommen")
        page.goto(page.url.split("#")[0] + "#/umsaetze?period=all&q=ALDI")
        page.locator(".tx-name").first.click()
        opened = page.get_by_role("dialog")
        opened.get_by_label("Kategorie").first.select_option(label="Freizeit")
        opened.get_by_role("button", name="ähnliche Umsätze anwenden").click()  # steht im Fenster, nicht verdeckt dahinter
        opened.get_by_role("button", name="Rückgängig").click()
        expect(opened.get_by_text("Zurückgenommen.")).to_be_visible()
        opened.get_by_role("button", name="Abbrechen").click()
        self.done("Kategorie geändert, für ähnliche Umsätze übernommen und zurückgenommen")
        page.get_by_role("link", name="Datei-Import").click()
        page.get_by_role("listitem").filter(has_text="Girokonto der DKB").get_by_role("button", name="Einlesen").click()
        page.get_by_role("button", name="5 Umsätze übernehmen").click()
        expect(page.get_by_role("cell", name="DKB-Umsatzliste.csv")).to_be_visible()
        self.done("Beispieldatei in der Demo eingelesen")
        page.get_by_role("link", name="Bankverbindung").click()
        page.get_by_role("button", name="Jetzt abrufen").click()
        dialog = page.get_by_role("dialog")
        dialog.get_by_role("button", name="Abrufen", exact=True).click()
        expect(dialog.get_by_text("3 neu", exact=True)).to_be_visible(timeout=20_000)
        dialog.locator("footer").get_by_role("button", name="Schließen").click()
        self.done("Abruf mit der simulierten Bank")
        page.get_by_role("button", name="Von vorn beginnen").click()
        # Danach lädt die Seite neu. Auf einem ausgelasteten Rechner kann das dauern, ein Fehler soll trotzdem gleich auffallen.
        with page.expect_event("load", timeout=60_000):
            with page.expect_response("**/api/demo", timeout=60_000) as answer:
                page.get_by_role("dialog").get_by_role("button", name="Von vorn beginnen").click()
            assert answer.value.ok, f"Demo ließ sich nicht neu anlegen ({answer.value.status})"
        page.get_by_role("link", name="Datei-Import").click()
        expect(page.get_by_role("cell", name="Demodaten").first).to_be_visible()
        expect(page.get_by_role("cell", name="DKB-Umsatzliste.csv")).to_have_count(0)
        page.get_by_role("link", name="Demo verlassen").click()
        expect(page.get_by_role("heading", name="Willkommen")).to_be_visible()
        page.get_by_role("button", name="Rundgang starten").click()  # führt aus der Anmeldeseite geradewegs hinein
        tour = page.get_by_role("region", name="Rundgang")
        expect(tour.get_by_role("heading")).to_contain_text("1 von ")
        tour.get_by_role("button", name="Rundgang beenden").click()
        expect(tour).to_have_count(0)
        page.get_by_role("link", name="Demo verlassen").click()
        expect(page.get_by_role("heading", name="Willkommen")).to_be_visible()
        assert not (self.data / "finanzen.db").exists()
        self.done("Demo neu begonnen und verlassen, eigene Daten unberührt")

    def tour(self, page: Page) -> None:
        """Alle Stationen des Rundgangs. Jede muss ihre Stelle finden, sie zeigen und bedienbar lassen."""
        tour = page.get_by_role("region", name="Rundgang")
        expect(tour).to_have_count(0)  # startet nie von selbst
        page.get_by_role("button", name="Rundgang starten").click()
        count, seen = 0, set()
        while True:
            count += 1
            heading = tour.get_by_role("heading")
            expect(heading).to_contain_text(f"{count} von ")
            total = int(heading.inner_text().split(" von ")[1].split()[0])
            page.wait_for_function("""() => {
                const ring = document.querySelector(".tour-ring:not([hidden])"), card = document.querySelector(".tour");
                if (card?.dataset.missing) throw new Error(`Rundgang findet die Stelle „${card.dataset.missing}“ nicht`);
                if (!ring) return false;
                const at = ring.getBoundingClientRect(), covered = card.getBoundingClientRect();
                return at.width > 20 && at.height > 20 && at.top > -20 && at.top + 30 < covered.top;
            }""")
            seen.add(heading.inner_text())
            if count == 2:
                page.locator('[data-tour="umsatz"] .chip').click()  # Die gezeigte Stelle lässt sich benutzen.
                expect(page.locator(".picker input")).to_be_focused()
                page.keyboard.press("Escape")
                expect(page.locator(".picker")).to_have_count(0)
                expect(tour).to_be_visible()
            if count == total:
                break
            tour.get_by_role("button", name="Weiter").press("Enter")
        assert len(seen) == total >= 8
        tour.get_by_role("button", name="Zurück", exact=True).press("Enter")
        expect(tour.get_by_role("heading")).to_contain_text(f"{total - 1} von ")
        page.keyboard.press("Escape")
        expect(tour).to_have_count(0)
        self.done(f"Rundgang mit {total} Stationen")

    def first_steps(self, page: Page, url: str) -> None:
        page.goto(url)
        expect(page.get_by_role("heading", name="Willkommen")).to_be_visible()
        self.picture("willkommen", page)
        page.get_by_role("button", name="Hilfe").click()
        for topic in ("Passwort vergessen", "Sichern, wiederherstellen, umziehen"):
            expect(page.get_by_role("dialog").get_by_role("heading", name=topic)).to_be_visible()
        page.keyboard.press("Escape")
        expect(page.get_by_role("dialog")).to_have_count(0)
        for box in page.locator("input[type=password]").all():
            box.fill(PASSWORD)
        page.get_by_role("button", name="Passwort festlegen").click()
        expect(page.get_by_role("heading", name="Dein Wiederherstellungsschlüssel")).to_be_visible()
        page.locator("input[type=checkbox]").check()
        page.get_by_role("button", name="Weiter").click()
        self.checklist(page)
        page.get_by_role("link", name="Datei importieren").click()
        self.done("Passwort und Wiederherstellungsschlüssel eingerichtet")

    def checklist(self, page: Page) -> None:
        """Neue Benutzer sehen die Checkliste. Sie lässt sich abhaken, ausblenden und zurückholen."""
        steps = page.locator(".first-steps")
        expect(steps).to_contain_text("0 von 7 erledigt")
        self.picture("erste-schritte", page)
        steps.get_by_label("Wiederherstellungsschlüssel aufbewahrt").first.check()
        expect(steps).to_contain_text("1 von 7 erledigt")
        steps.get_by_role("button", name="Ausblenden").click()
        expect(steps).to_have_count(0)
        page.get_by_role("link", name="Einstellungen").click()
        page.get_by_label("Checkliste auf der Übersicht zeigen").check()
        page.get_by_role("link", name="Übersicht").click()
        expect(steps).to_contain_text("1 von 7 erledigt")
        self.done("Checkliste abgehakt, ausgeblendet und zurückgeholt")

    def use(self, page: Page) -> None:
        """Alles, was auf mitgelieferte Bibliotheken angewiesen ist, einmal anfassen."""
        call = """async ([method, path, body, file]) => {
            const options = { method, headers: { "X-Finanzen": "1" } };
            if (file) { options.body = new FormData(); options.body.append("file", new File([file[1]], file[0])); }
            else if (body) { options.body = JSON.stringify(body); options.headers["Content-Type"] = "application/json"; }
            const answer = await fetch("/api" + path, options);
            return [answer.status, await answer.json()];
        }"""

        def api(method, path, body=None, file=None):
            status, answer = page.evaluate(call, [method, path, body, file])
            if status >= 400:
                raise SystemExit(f"FEHLER: {method} {path}: {status} {answer}")
            return answer

        self.api = api
        api("POST", "/imports/commit", file=["giro.csv", samples.DKB_GIRO])
        api("POST", "/imports/commit", file=["auszug.xml", samples.CAMT])
        assert api("GET", "/transactions")["total"] > 3
        self.done("Kontoauszüge importiert (CSV und XML)")
        before = time.monotonic()
        for _ in range(10):
            api("GET", "/dashboard")
        self.done(f"Übersicht lädt in {(time.monotonic() - before) * 100:.0f} ms")
        api("PUT", "/settings", {"fints_product_id": "ERFUNDEN"})

        def failed_sync(url: str) -> str:
            connection = api("POST", "/bank/connections", {"name": "Prüfung", "login_name": "erfunden", "url": url})
            session, state = api("POST", f"/bank/connections/{connection['id']}/sync", {"pin": "erfunden"}), {}

            def answered():
                state.update(api("GET", f"/bank/sync/{session['id']}"))
                return state["status"] not in ("running", "starting")

            wait_for(answered, 60, "Bankabruf hängt")
            report = api("GET", f"/bank/connections/{connection['id']}/diagnostics")
            api("DELETE", f"/bank/connections/{connection['id']}")
            return json.dumps([state, report], ensure_ascii=False)

        # Port 9 nimmt niemand an: Die Meldung zeigt, dass die Bankanbindung bis zum Verbindungsaufbau kommt.
        answer = failed_sync("https://127.0.0.1:9/")
        assert "nicht erreichbar" in answer, answer
        self.done("Bankanbindung vollständig (Verbindungsaufbau ins Leere)")
        # Das Zertifikat hat ein unbekannter Aussteller. Es abzulehnen gelingt nur, wenn die Liste der anerkannten mitgeliefert ist.
        context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
        certificate = Path(__file__).parents[1] / "tests" / "unbekannter_aussteller.pem"
        context.load_cert_chain(certificate)
        with HTTPServer(("127.0.0.1", 0), Disturbed) as server:
            server.socket = context.wrap_socket(server.socket, server_side=True)
            server.handle_error = lambda *_: None  # Der Blick auf das Zertifikat endet ohne Anfrage.
            threading.Thread(target=server.serve_forever, daemon=True).start()
            address = f"https://localhost:{server.server_port}/"
            unknown = failed_sync(address)
            known = self.trusting(certificate, lambda: failed_sync(address)) if WINDOWS and os.environ.get("CI") else None
            server.shutdown()
        assert "unbekannten Stelle („Erfundener Virenschutz“)" in unknown, unknown
        self.done("Unbekanntes Zertifikat abgelehnt")
        if known:
            assert "Störung (Fehler 503)" in known, known
            self.done("Zertifikat angenommen, das Windows kennt")
        page.goto(page.url.split("#")[0] + "#/")
        expect(page.get_by_text("Gesamtvermögen")).to_be_visible()
        self.picture("uebersicht", page)

    def trusting(self, certificate: Path, action):
        """Nur auf dem Prüfrechner: Der Aussteller gilt für Windows vorübergehend als anerkannt, wie bei einem Virenschutz."""
        text = certificate.read_text(encoding="utf-8")
        plain = self.data.parent / "aussteller.cer"
        plain.write_bytes(ssl.PEM_cert_to_DER_cert(text[text.index("-----BEGIN CERTIFICATE"):]))
        subprocess.run(["certutil", "-f", "-addstore", "Root", str(plain)], check=True, capture_output=True)  # noqa: S603, S607
        try:
            return action()
        finally:
            subprocess.run(["certutil", "-delstore", "Root", "Erfundener Virenschutz"], check=True, capture_output=True)  # noqa: S603, S607

    def quit(self, page: Page) -> None:
        page.get_by_role("button", name="Beenden").click()
        expect(page.get_by_text("Finanzen ist beendet.")).to_be_visible()
        wait_for(self.ended, 20, "Programm läuft nach „Beenden“ weiter")
        self.done("über den Knopf beendet")

    def login(self, page: Page, url: str) -> None:
        page.goto(url)
        page.locator("input[type=password]").fill(PASSWORD)
        page.get_by_role("button", name="Anmelden").click()
        expect(page.get_by_role("button", name="Abmelden")).to_be_visible()
        assert self.api("GET", "/transactions")["total"] > 3
        self.done("wieder angemeldet, Umsätze sind da")

    def run(self, page: Page) -> None:
        if self.setup:
            self.install_by_hand()
            url = wait_for(self.url, 60, "Programm startet nach der Installation nicht")
            try:
                wait_for(self.browser_opened, 40, "Browser öffnet sich nicht")
            finally:
                print(f"    Browserfenster: {self.window_titles()}", flush=True)
            self.picture("browser-nach-installation")
            self.done("Browser hat sich von selbst geöffnet")
            assert len(self.shortcuts()) == 3, self.shortcuts()
        else:
            url = self.start_and_wait()
        self.try_demo(page, url)
        self.first_steps(page, url)
        self.use(page)
        second = self.start()
        assert second.wait(30) == 0 and self.url() == url
        self.done("zweiter Doppelklick startet nichts Zweites")
        if self.setup:
            self.run_silently(self.setup)  # Update, während das Programm läuft
            assert self.ended()
            self.done("im laufenden Betrieb aktualisiert")
        else:
            self.quit(page)
        self.login(page, self.start_and_wait())
        self.quit(page)
        demo = self.start("--demo")
        time.sleep(5)
        assert demo.poll() is None and self.url() is None  # eigenes Verzeichnis
        demo.kill()
        demo.wait()
        self.done("Demo startet")
        if self.setup:
            self.start_problem()
            self.start_and_wait()
            self.uninstall_by_hand()
            wait_for(lambda: not self.program.exists() and not self.shortcuts(), 30, "Reste nach der Deinstallation")
            assert self.ended() and (self.data / "finanzen.db").exists()
            self.done("deinstalliert, Daten sind noch da")
        problems = self.data / "fehler.log"
        if problems.exists():
            raise SystemExit("FEHLER: fehler.log ist nicht leer\n" + problems.read_text("utf-8"))


def main() -> None:
    sys.stdout.reconfigure(encoding="utf-8")
    sys.stderr.reconfigure(encoding="utf-8")
    parser = argparse.ArgumentParser()
    parser.add_argument("--programm", type=Path)
    parser.add_argument("--setup", type=Path)
    parser.add_argument("--bilder", type=Path, default=Path("bilder"))
    args = parser.parse_args()
    check = Check(args.programm, args.setup, args.bilder)
    with sync_playwright() as playwright:
        # Edge ist auf jedem Windows vorhanden.
        options = {"channel": "msedge"} if WINDOWS else {"executable_path": os.environ.get("CHROMIUM")}
        browser = playwright.chromium.launch(**options)
        page = browser.new_page(viewport={"width": 1280, "height": 860}, locale="de-DE")
        page.set_default_timeout(20_000)
        errors = []
        page.on("pageerror", lambda e: errors.append(str(e)))
        try:
            check.run(page)
        except BaseException:
            check.picture("fehler", page)
            check.picture("fehler-bildschirm")
            raise
        browser.close()
    if errors:
        raise SystemExit(f"FEHLER im Browser: {errors}")
    print("Alles in Ordnung.")


if __name__ == "__main__":
    main()
