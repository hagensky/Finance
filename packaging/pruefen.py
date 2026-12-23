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
import subprocess
import sys
import tempfile
import time
from pathlib import Path

from playwright.sync_api import Page, expect, sync_playwright

sys.path.insert(0, str(Path(__file__).parents[1] / "tests"))
import samples  # noqa: E402

PASSWORD = "nur-zum-pruefen"  # noqa: S105
WINDOWS = sys.platform == "win32"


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

    def ended(self) -> bool:
        if not WINDOWS:
            return self.url() is None
        tasks = subprocess.run(["tasklist", "/FI", "IMAGENAME eq Finanzen.exe"], capture_output=True, check=True).stdout  # noqa: S603, S607
        return b"Finanzen.exe" not in tasks

    # --- Installation -----------------------------------------------------------------------------

    def install_by_hand(self) -> None:
        """Doppelklick auf das Installationsprogramm, dann nur die vorgeschlagenen Knöpfe drücken."""
        from pywinauto import Desktop

        subprocess.Popen([self.setup])  # noqa: S603
        window = Desktop(backend="win32").window(title_re="Setup - Finanzen.*", class_name="TWizardForm")
        window.wait("visible enabled ready", timeout=60)
        self.picture("setup-anfang")
        window.child_window(title_re="&?(Weiter|Installieren).*", class_name="TNewButton").click()
        finish = window.child_window(title_re="&?Fertigstellen", class_name="TNewButton")
        finish.wait("visible enabled ready", timeout=180)
        self.picture("setup-fertig")
        finish.click()
        self.done("von Hand installiert")

    def run_silently(self, program: Path) -> None:
        subprocess.run([program, "/VERYSILENT", "/SUPPRESSMSGBOXES", "/NORESTART"], check=True, timeout=300)  # noqa: S603

    def shortcuts(self) -> list[str]:
        menu = Path(os.environ["APPDATA"], "Microsoft", "Windows", "Start Menu", "Programs", "Finanzen")
        desktop = Path(os.environ["USERPROFILE"], "Desktop", "Finanzen.lnk")
        return sorted(p.name for p in [*menu.glob("*"), desktop] if p.exists())

    # --- Ablauf -----------------------------------------------------------------------------------

    def first_steps(self, page: Page, url: str) -> None:
        page.goto(url)
        expect(page.get_by_role("heading", name="Willkommen")).to_be_visible()
        self.picture("willkommen", page)
        for box in page.locator("input[type=password]").all():
            box.fill(PASSWORD)
        page.get_by_role("button", name="Passwort festlegen").click()
        expect(page.get_by_role("heading", name="Dein Wiederherstellungsschlüssel")).to_be_visible()
        page.locator("input[type=checkbox]").check()
        page.get_by_role("button", name="Weiter").click()
        page.get_by_role("link", name="Datei importieren").click()
        self.done("Passwort und Wiederherstellungsschlüssel eingerichtet")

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
        # Port 9 nimmt niemand an: Die Meldung zeigt, dass die Bankanbindung bis zum Verbindungsaufbau kommt.
        connection = api("POST", "/bank/connections", {"name": "Prüfung", "login_name": "erfunden", "url": "https://127.0.0.1:9/"})
        api("PUT", "/settings", {"fints_product_id": "ERFUNDEN"})
        session = api("POST", f"/bank/connections/{connection['id']}/sync", {"pin": "erfunden"})
        state = {}

        def answered():
            state.update(api("GET", f"/bank/sync/{session['id']}"))
            return state["status"] not in ("running", "starting")

        wait_for(answered, 60, "Bankabruf hängt")
        assert "nicht erreichbar" in json.dumps(state, ensure_ascii=False), state
        self.done("Bankanbindung vollständig (Verbindungsaufbau ins Leere)")
        page.goto(page.url.split("#")[0] + "#/")
        expect(page.get_by_text("Gesamtvermögen")).to_be_visible()
        self.picture("uebersicht", page)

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
            time.sleep(8)
            self.picture("browser-nach-installation")  # hat sich von selbst geöffnet
            assert len(self.shortcuts()) == 3, self.shortcuts()
        else:
            url = self.start_and_wait()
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
            self.start_and_wait()
            self.run_silently(self.program.parent / "unins000.exe")
            wait_for(lambda: not self.program.exists() and not self.shortcuts(), 30, "Reste nach der Deinstallation")
            assert self.ended() and (self.data / "finanzen.db").exists()
            self.done("deinstalliert, Daten sind noch da")
        problems = self.data / "fehler.log"
        if problems.exists():
            raise SystemExit("FEHLER: fehler.log ist nicht leer\n" + problems.read_text("utf-8"))


def main() -> None:
    sys.stdout.reconfigure(encoding="utf-8")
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
