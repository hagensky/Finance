# Betrieb auf einem Server

Die Anwendung ist für eine Person gedacht. Auf einem Server liegen dort alle Umsätze, und beim Abruf wird das Banking-Passwort dorthin übertragen. Nutze deshalb nur einen Server, den du selbst kontrollierst.

**Empfehlung:** nicht offen ins Internet stellen, sondern über ein privates Netz wie WireGuard oder Tailscale erreichbar machen. HTTPS ist in beiden Fällen sinnvoll.

## Mit Docker

Im Ordner des Repositorys eine Datei `.env` anlegen:

```
FINANZEN_ALLOWED_HOSTS=finanzen.example.org
FINANZEN_HTTPS=1
```

Zuerst das Passwort setzen, dann starten. So kann niemand der Einrichtung zuvorkommen. Dabei erscheint der Wiederherstellungsschlüssel, notiere ihn:

```bash
docker compose build
docker compose run --rm finanzen finanzen passwort
docker compose up -d
```

Der Container ist nur auf dem Server selbst erreichbar (`127.0.0.1:8765`). Davor gehört ein Webserver, der HTTPS übernimmt. Mit Caddy genügt diese `Caddyfile`, das Zertifikat besorgt Caddy selbst:

```
finanzen.example.org {
    reverse_proxy 127.0.0.1:8765
}
```

## Vorhandene Daten mitnehmen

1. Auf dem eigenen Rechner unter „Einstellungen“ eine Sicherung anlegen und herunterladen.
2. Als `umzug.sicherung` auf den Server kopieren und einspielen, solange die Anwendung dort nicht läuft:

```bash
docker compose down
chmod 644 umzug.sicherung   # der Container läuft als eigener Benutzer
docker compose run --rm -v "$PWD/umzug.sicherung:/umzug.sicherung:ro" finanzen \
  finanzen wiederherstellen /umzug.sicherung
docker compose up -d
```

Passwort und Wiederherstellungsschlüssel kommen aus der Sicherung mit. Danach nur noch auf dem Server arbeiten, denn zwei Datenbanken werden nicht abgeglichen.

## Einstellungen

| Variable | Bedeutung |
|---|---|
| `FINANZEN_ALLOWED_HOSTS` | Hostnamen, unter denen die Anwendung antwortet, mit Komma getrennt. Alle anderen werden abgewiesen. |
| `FINANZEN_HTTPS` | `1`, wenn der Zugriff über HTTPS läuft. Das Sitzungs-Cookie wird dann nur verschlüsselt übertragen. |
| `FINANZEN_HOST`, `FINANZEN_PORT` | Adresse und Port, Standard `127.0.0.1` und `8765` |
| `FINANZEN_DATA_DIR` | Datenverzeichnis, im Container `/daten` |
| `FINANZEN_BEHIND_PROXY` | `1`, wenn ein Webserver davor steht. Schaltet die Demo ohne Anmeldung und den Hinweis auf fehlendes HTTPS beim Start ab. Im Container gesetzt. |

## Betrieb

- **Nach jedem Neustart** ist die Datenbank gesperrt, bis du dich anmeldest. Solange die Anwendung danach läuft, liegt der Schlüssel im Arbeitsspeicher des Servers, auch wenn du dich abmeldest. Die Verschlüsselung schützt also Festplatte, Volume und Sicherungen, nicht vor jemandem mit Administratorrechten auf dem laufenden Server.
- **Sicherungen** liegen verschlüsselt im selben Datenverzeichnis. Kopiere sie regelmäßig an einen anderen Ort.
- **Älteren Stand einspielen:** `docker compose down`, dann `docker compose run --rm finanzen finanzen wiederherstellen` und wieder `docker compose up -d`.
- **Passwort vergessen:** über die Anmeldeseite mit dem Wiederherstellungsschlüssel.
- **Aktualisieren:** `git pull && docker compose up -d --build`. Die Datenbank wird beim Start angepasst.
- **Nur ein Prozess:** Laufende Bankabrufe leben im Arbeitsspeicher. Nicht mehrere Instanzen mit denselben Daten starten.
- Nach fünf fehlgeschlagenen Anmeldungen folgt eine Wartezeit.
