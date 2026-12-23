# Betrieb auf einem Server

Die Anwendung ist für eine Person gedacht. Auf einem Server liegen dort alle Umsätze, und beim Abruf wird das Banking-Passwort dorthin übertragen. Nutze deshalb nur einen Server, den du selbst kontrollierst.

**Empfehlung:** nicht offen ins Internet stellen, sondern über ein privates Netz wie WireGuard oder Tailscale erreichbar machen. HTTPS ist in beiden Fällen sinnvoll.

## Mit Docker

Im Ordner des Repositorys eine Datei `.env` anlegen:

```
FINANZEN_ALLOWED_HOSTS=finanzen.example.org
FINANZEN_HTTPS=1
```

Zuerst das Passwort setzen, dann starten. So kann niemand der Einrichtung zuvorkommen:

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
2. Als `sicherung.db` auf den Server kopieren und einspielen, solange die Anwendung dort nicht läuft:

```bash
docker compose down
docker compose run --rm -T finanzen \
  sh -c 'rm -f /daten/finanzen.db-wal /daten/finanzen.db-shm && cat > /daten/finanzen.db' < sicherung.db
docker compose up -d
```

Das Passwort der Anwendung kommt aus der Sicherung mit. Danach nur noch auf dem Server arbeiten, denn zwei Datenbanken werden nicht abgeglichen.

## Einstellungen

| Variable | Bedeutung |
|---|---|
| `FINANZEN_ALLOWED_HOSTS` | Hostnamen, unter denen die Anwendung antwortet, mit Komma getrennt. Alle anderen werden abgewiesen. |
| `FINANZEN_HTTPS` | `1`, wenn der Zugriff über HTTPS läuft. Das Sitzungs-Cookie wird dann nur verschlüsselt übertragen. |
| `FINANZEN_HOST`, `FINANZEN_PORT` | Adresse und Port, Standard `127.0.0.1` und `8765` |
| `FINANZEN_DATA_DIR` | Datenverzeichnis, im Container `/daten` |
| `FINANZEN_BEHIND_PROXY` | Unterdrückt den Hinweis auf fehlendes HTTPS beim Start. Im Container gesetzt. |

## Betrieb

- **Sicherungen** liegen im selben Datenverzeichnis. Kopiere sie regelmäßig verschlüsselt an einen anderen Ort.
- **Aktualisieren:** `git pull && docker compose up -d --build`. Die Datenbank wird beim Start angepasst.
- **Nur ein Prozess:** Laufende Bankabrufe leben im Arbeitsspeicher. Nicht mehrere Instanzen mit denselben Daten starten.
- Nach fünf fehlgeschlagenen Anmeldungen folgt eine Wartezeit.
