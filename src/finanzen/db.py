"""SQLite-Zugriff und Schema-Migrationen.

Beträge stehen überall als ganze Cent (INTEGER) in der Datenbank, Datumsangaben als ISO-Text.
"""

from __future__ import annotations

import os
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import UTC, datetime
from pathlib import Path

from sqlcipher3 import dbapi2 as sqlite3

MIGRATIONS: list[str] = [
    # 1 – Grundschema
    """
    CREATE TABLE settings (
        key   TEXT PRIMARY KEY,
        value TEXT NOT NULL
    );

    CREATE TABLE login_sessions (
        token_hash TEXT PRIMARY KEY,
        created_at TEXT NOT NULL,
        expires_at TEXT NOT NULL
    );

    CREATE TABLE bank_connections (
        id            INTEGER PRIMARY KEY,
        name          TEXT NOT NULL,
        provider      TEXT NOT NULL DEFAULT 'fints',
        bank_code     TEXT NOT NULL,
        url           TEXT NOT NULL,
        login_name    TEXT NOT NULL,
        customer_id   TEXT NOT NULL DEFAULT '',
        tan_mechanism TEXT,
        tan_medium    TEXT,
        client_state  BLOB,
        last_sync_at  TEXT,
        last_status   TEXT,
        last_message  TEXT,
        diagnostics   TEXT,
        created_at    TEXT NOT NULL
    );

    CREATE TABLE accounts (
        id                  INTEGER PRIMARY KEY,
        name                TEXT NOT NULL,
        type                TEXT NOT NULL
            CHECK (type IN ('giro','savings','credit_card','depot','cash','loan','other')),
        institution         TEXT NOT NULL DEFAULT '',
        iban                TEXT NOT NULL DEFAULT '',
        card_last4          TEXT NOT NULL DEFAULT '',
        include_in_total    INTEGER NOT NULL DEFAULT 1,
        include_in_forecast INTEGER NOT NULL DEFAULT 1,
        archived            INTEGER NOT NULL DEFAULT 0,
        sort_order          INTEGER NOT NULL DEFAULT 0,
        note                TEXT NOT NULL DEFAULT '',
        connection_id       INTEGER REFERENCES bank_connections(id) ON DELETE SET NULL,
        bank_ref            TEXT,
        last_sync_at        TEXT,
        created_at          TEXT NOT NULL
    );

    -- Bekannte Kontostände zum Ende eines Tages (von der Bank gemeldet oder von Hand gesetzt).
    CREATE TABLE balance_anchors (
        id           INTEGER PRIMARY KEY,
        account_id   INTEGER NOT NULL REFERENCES accounts(id) ON DELETE CASCADE,
        date         TEXT NOT NULL,
        amount_cents INTEGER NOT NULL,
        source       TEXT NOT NULL,
        created_at   TEXT NOT NULL,
        UNIQUE (account_id, date)
    );

    CREATE TABLE categories (
        id         INTEGER PRIMARY KEY,
        slug       TEXT UNIQUE,
        name       TEXT NOT NULL,
        parent_id  INTEGER REFERENCES categories(id) ON DELETE CASCADE,
        kind       TEXT NOT NULL CHECK (kind IN ('income','expense','transfer')),
        sort_order INTEGER NOT NULL DEFAULT 0
    );

    CREATE TABLE imports (
        id              INTEGER PRIMARY KEY,
        account_id      INTEGER REFERENCES accounts(id) ON DELETE CASCADE,
        source          TEXT NOT NULL,
        label           TEXT NOT NULL,
        new_count       INTEGER NOT NULL DEFAULT 0,
        duplicate_count INTEGER NOT NULL DEFAULT 0,
        created_at      TEXT NOT NULL
    );

    CREATE TABLE recurring (
        id                 INTEGER PRIMARY KEY,
        key                TEXT UNIQUE,
        name               TEXT NOT NULL,
        account_id         INTEGER REFERENCES accounts(id) ON DELETE CASCADE,
        counter_account_id INTEGER REFERENCES accounts(id) ON DELETE SET NULL,
        category_id        INTEGER REFERENCES categories(id) ON DELETE SET NULL,
        amount_cents       INTEGER NOT NULL,
        amount_locked      INTEGER NOT NULL DEFAULT 0,  -- Betrag, Rhythmus und Kategorie von Hand festgelegt
        variable_amount    INTEGER NOT NULL DEFAULT 0,
        interval           TEXT NOT NULL
            CHECK (interval IN ('once','weekly','biweekly','monthly','bimonthly','quarterly','halfyearly','yearly')),
        anchor_date        TEXT NOT NULL,
        end_date           TEXT,
        last_seen          TEXT,
        status             TEXT NOT NULL CHECK (status IN ('suggested','active','ignored','ended')),
        source             TEXT NOT NULL CHECK (source IN ('detected','manual')),
        match_text         TEXT NOT NULL DEFAULT '',
        cancel_by          TEXT,
        note               TEXT NOT NULL DEFAULT '',
        created_at         TEXT NOT NULL
    );

    CREATE TABLE transactions (
        id                INTEGER PRIMARY KEY,
        account_id        INTEGER NOT NULL REFERENCES accounts(id) ON DELETE CASCADE,
        booking_date      TEXT NOT NULL,
        value_date        TEXT,
        amount_cents      INTEGER NOT NULL,
        original_amount   TEXT NOT NULL DEFAULT '',
        counterparty      TEXT NOT NULL DEFAULT '',
        counterparty_iban TEXT NOT NULL DEFAULT '',
        counterparty_key  TEXT NOT NULL DEFAULT '',
        purpose           TEXT NOT NULL DEFAULT '',
        booking_type      TEXT NOT NULL DEFAULT '',
        creditor_id       TEXT NOT NULL DEFAULT '',
        mandate_ref       TEXT NOT NULL DEFAULT '',
        end_to_end_ref    TEXT NOT NULL DEFAULT '',
        category_id       INTEGER REFERENCES categories(id) ON DELETE SET NULL,
        category_source   TEXT,
        transfer_peer_id  INTEGER REFERENCES transactions(id) ON DELETE SET NULL,
        recurring_id      INTEGER REFERENCES recurring(id) ON DELETE SET NULL,
        excluded          INTEGER NOT NULL DEFAULT 0,
        note              TEXT NOT NULL DEFAULT '',
        source            TEXT NOT NULL,
        import_id         INTEGER REFERENCES imports(id) ON DELETE SET NULL,
        fingerprint       TEXT NOT NULL,
        created_at        TEXT NOT NULL
    );
    CREATE INDEX idx_tx_account_date ON transactions(account_id, booking_date);
    CREATE INDEX idx_tx_date ON transactions(booking_date);
    CREATE INDEX idx_tx_fingerprint ON transactions(account_id, fingerprint);
    CREATE INDEX idx_tx_category ON transactions(category_id);
    CREATE INDEX idx_tx_counterparty ON transactions(counterparty_key);
    CREATE INDEX idx_tx_import ON transactions(import_id);
    CREATE INDEX idx_tx_recurring ON transactions(recurring_id);

    -- Von Hand gelöschte importierte Umsätze: verhindert, dass der nächste Abruf sie zurückholt.
    CREATE TABLE deleted_fingerprints (
        id          INTEGER PRIMARY KEY,
        account_id  INTEGER NOT NULL REFERENCES accounts(id) ON DELETE CASCADE,
        fingerprint TEXT NOT NULL
    );

    CREATE TABLE transaction_splits (
        id             INTEGER PRIMARY KEY,
        transaction_id INTEGER NOT NULL REFERENCES transactions(id) ON DELETE CASCADE,
        category_id    INTEGER REFERENCES categories(id) ON DELETE SET NULL,
        amount_cents   INTEGER NOT NULL,
        note           TEXT NOT NULL DEFAULT ''
    );
    CREATE INDEX idx_split_tx ON transaction_splits(transaction_id);

    CREATE TABLE rules (
        id           INTEGER PRIMARY KEY,
        field        TEXT NOT NULL CHECK (field IN ('any','counterparty','purpose','iban','creditor_id')),
        match_type   TEXT NOT NULL CHECK (match_type IN ('contains','equals','regex')),
        pattern      TEXT NOT NULL,
        amount_min   INTEGER,
        amount_max   INTEGER,
        account_id   INTEGER REFERENCES accounts(id) ON DELETE CASCADE,
        category_id  INTEGER NOT NULL REFERENCES categories(id) ON DELETE CASCADE,
        priority     INTEGER NOT NULL DEFAULT 100,
        active       INTEGER NOT NULL DEFAULT 1,
        created_at   TEXT NOT NULL
    );

    CREATE TABLE budgets (
        category_id  INTEGER PRIMARY KEY REFERENCES categories(id) ON DELETE CASCADE,
        amount_cents INTEGER NOT NULL CHECK (amount_cents > 0)
    );

    CREATE TABLE csv_profiles (
        id         INTEGER PRIMARY KEY,
        name       TEXT NOT NULL,
        header_key TEXT NOT NULL UNIQUE,
        mapping    TEXT NOT NULL,
        created_at TEXT NOT NULL
    );

    -- Buchungssätze für Auswertungen: aufgeteilte Umsätze erscheinen als einzelne Teile.
    CREATE VIEW entries AS
        SELECT t.id AS tx_id, t.account_id, t.booking_date, t.amount_cents, t.category_id,
               t.counterparty, t.counterparty_key, t.recurring_id, t.transfer_peer_id, t.excluded
          FROM transactions t
         WHERE NOT EXISTS (SELECT 1 FROM transaction_splits s WHERE s.transaction_id = t.id)
        UNION ALL
        SELECT t.id, t.account_id, t.booking_date, s.amount_cents, s.category_id,
               t.counterparty, t.counterparty_key, t.recurring_id, t.transfer_peer_id, t.excluded
          FROM transaction_splits s
          JOIN transactions t ON t.id = s.transaction_id;
    """,
    # 2 – Importe vollständig zurücknehmen, Gelöschtes und Beendetes dauerhaft merken
    """
    -- Dateiformat des Imports (z. B. "MT940"); unterscheidet Quellen, die alle "csv" heißen.
    ALTER TABLE transactions ADD COLUMN origin TEXT NOT NULL DEFAULT '';
    -- Von Hand erfasste Angaben (JSON), bevor eine Bankbuchung sie ersetzt hat.
    ALTER TABLE transactions ADD COLUMN merged_original TEXT;
    UPDATE transactions SET origin = COALESCE((
        SELECT CASE WHEN lower(i.label) LIKE '%.xml' THEN 'CAMT'
                    WHEN lower(i.label) LIKE '%.sta' OR lower(i.label) LIKE '%.mt940' OR lower(i.label) LIKE '%.940'
                    THEN 'MT940' ELSE '' END
          FROM imports i WHERE i.id = transactions.import_id), '')
     WHERE source = 'csv';

    -- Kontonummer aus der Datei. assigned = 1: das Konto hatte noch keine und hat sie von diesem Import.
    ALTER TABLE imports ADD COLUMN iban TEXT NOT NULL DEFAULT '';
    ALTER TABLE imports ADD COLUMN card_last4 TEXT NOT NULL DEFAULT '';
    ALTER TABLE imports ADD COLUMN assigned INTEGER NOT NULL DEFAULT 0;

    -- Mehrere Meldungen je Tag sind erlaubt, es gilt die jüngste. Nach einer Rücknahme gilt wieder die vorige.
    CREATE TABLE balance_anchors_new (
        id           INTEGER PRIMARY KEY,
        account_id   INTEGER NOT NULL REFERENCES accounts(id) ON DELETE CASCADE,
        date         TEXT NOT NULL,
        amount_cents INTEGER NOT NULL,
        source       TEXT NOT NULL,
        import_id    INTEGER REFERENCES imports(id) ON DELETE SET NULL,
        intraday     INTEGER NOT NULL DEFAULT 0,  -- Stand während des Tages, spätere Buchungen fehlen noch
        created_at   TEXT NOT NULL
    );
    INSERT INTO balance_anchors_new(id, account_id, date, amount_cents, source, intraday, created_at)
        SELECT id, account_id, date, amount_cents, source,
               source <> 'manual' AND date(created_at, 'localtime') IS date, created_at
          FROM balance_anchors;
    DROP TABLE balance_anchors;
    ALTER TABLE balance_anchors_new RENAME TO balance_anchors;
    CREATE INDEX idx_anchor_account_date ON balance_anchors(account_id, date);
    CREATE INDEX idx_anchor_import ON balance_anchors(import_id);
    CREATE VIEW current_anchors AS
        SELECT * FROM balance_anchors WHERE id IN (SELECT MAX(id) FROM balance_anchors GROUP BY account_id, date);

    -- Genug Angaben, um einen gelöschten Umsatz auch in einer anderen Quelle wiederzuerkennen.
    ALTER TABLE deleted_fingerprints ADD COLUMN booking_date TEXT;
    ALTER TABLE deleted_fingerprints ADD COLUMN amount_cents INTEGER;
    ALTER TABLE deleted_fingerprints ADD COLUMN counterparty TEXT NOT NULL DEFAULT '';
    ALTER TABLE deleted_fingerprints ADD COLUMN counterparty_iban TEXT NOT NULL DEFAULT '';
    ALTER TABLE deleted_fingerprints ADD COLUMN purpose TEXT NOT NULL DEFAULT '';
    ALTER TABLE deleted_fingerprints ADD COLUMN end_to_end_ref TEXT NOT NULL DEFAULT '';
    ALTER TABLE deleted_fingerprints ADD COLUMN source TEXT NOT NULL DEFAULT '';
    ALTER TABLE deleted_fingerprints ADD COLUMN origin TEXT NOT NULL DEFAULT '';

    -- Tag, an dem der Vertrag von Hand beendet wurde. NULL bei "ended": es kam länger keine Zahlung.
    ALTER TABLE recurring ADD COLUMN ended_on TEXT;

    -- Bis hierhin sind alle Konten der Verbindung lückenlos abgerufen.
    ALTER TABLE bank_connections ADD COLUMN complete_until TEXT;
    UPDATE bank_connections SET complete_until = CASE WHEN last_sync_at IS NOT NULL THEN COALESCE(
        (SELECT MIN(a.last_sync_at) FROM accounts a WHERE a.connection_id = bank_connections.id), last_sync_at) END;
    """,
]


def now_iso() -> str:
    return datetime.now(UTC).isoformat(timespec="microseconds")


class NewerDatabase(Exception):
    """Die Datenbank stammt aus einer neueren Programmversion."""


class CopyError(Exception):
    """Eine Kopie stimmt nicht mit dem Original überein."""


def is_plain(path: Path) -> bool:
    """Unverschlüsselte SQLite-Datei? Verschlüsselte Dateien beginnen mit Zufallszahlen."""
    try:
        with path.open("rb") as file:
            return file.read(16) == b"SQLite format 3\0"
    except FileNotFoundError:
        return False


def _raw_key(key: str) -> str:
    # Rohschlüssel statt Passwort: SQLCipher muss dann nicht bei jeder Verbindung erst einen Schlüssel ableiten.
    return f"x'{bytes.fromhex(key).hex()}'"


def open_file(path: Path, key: str | None = None) -> sqlite3.Connection:
    """Datei ohne weitere Einstellungen öffnen. Mit Schlüssel (64 Hex-Zeichen) verschlüsselt."""
    # FastAPI führt Abhängigkeit und Endpunkt ggf. in verschiedenen Threads aus; jede
    # Verbindung gehört trotzdem nur zu genau einer Anfrage.
    conn = sqlite3.connect(path, check_same_thread=False, timeout=15)
    if key:
        conn.execute("PRAGMA cipher_log_level = NONE")  # Fehler kommen als Ausnahme, nicht zusätzlich auf die Konsole
        conn.execute(f'PRAGMA key = "{_raw_key(key)}"')
    return conn


def connect(path: Path, key: str | None = None) -> sqlite3.Connection:
    conn = open_file(path, key)
    try:
        conn.row_factory = sqlite3.Row
        # SQLite kennt Groß-/Kleinschreibung nur für ASCII; so findet die Suche auch "Bäcker" und "BÄCKER".
        conn.create_function("fold", 1, lambda text: (text or "").casefold(), deterministic=True)
        conn.execute("PRAGMA foreign_keys = ON")
        conn.execute("PRAGMA journal_mode = WAL")
        conn.execute("PRAGMA synchronous = NORMAL")
    except BaseException:
        conn.close()  # etwa bei falschem Schlüssel
        raise
    return conn


@contextmanager
def session(path: Path, key: str | None = None) -> Iterator[sqlite3.Connection]:
    """Verbindung mit Commit bei Erfolg und Rollback bei Fehlern."""
    conn = connect(path, key)
    try:
        yield conn
        conn.commit()
    except BaseException:
        conn.rollback()
        raise
    finally:
        conn.close()


def prepare_folder(folder: Path) -> None:
    folder.mkdir(parents=True, exist_ok=True)
    if os.name == "posix":
        folder.chmod(0o700)


def init_db(path: Path, key: str | None = None) -> None:
    prepare_folder(path.parent)
    if os.name == "posix" and not path.exists():
        path.touch(mode=0o600)
    conn = connect(path, key)
    try:
        version = conn.execute("PRAGMA user_version").fetchone()[0]
        if version > len(MIGRATIONS):
            raise NewerDatabase("Die Datenbank stammt aus einer neueren Programmversion. Bitte aktualisieren.")
        for number, script in enumerate(MIGRATIONS[version:], start=version + 1):
            conn.executescript(f"BEGIN;\n{script}\nPRAGMA user_version = {number};\nCOMMIT;")
    finally:
        conn.close()


def remove(path: Path, only_side_files: bool = False) -> None:
    """Datenbankdatei samt Nebendateien löschen."""
    for suffix in ("-wal", "-shm", "-journal", *(() if only_side_files else ("",))):
        path.with_name(f"{path.name}{suffix}").unlink(missing_ok=True)


def leave_wal_mode(path: Path, key: str | None = None) -> None:
    """Alles in die Hauptdatei schreiben, danach gibt es keine WAL-Datei mehr. Scheitert, solange sonst jemand zugreift."""
    conn = open_file(path, key)
    try:
        mode = conn.execute("PRAGMA journal_mode = DELETE").fetchone()[0]
    finally:
        conn.close()
    if mode != "delete":
        raise CopyError("Die Datenbank ist noch in Benutzung.")


def is_intact(conn: sqlite3.Connection, schema: str = "main") -> bool:
    return [r[0] for r in conn.execute(f"PRAGMA {schema}.integrity_check")] == ["ok"]


def encrypt_copy(source: Path, target: Path, key: str) -> None:
    """Unverschlüsselte Datenbank verschlüsselt kopieren und die Kopie Zeile für Zeile vergleichen."""
    if os.name == "posix":
        target.touch(mode=0o600)
    conn = open_file(source)
    try:
        conn.execute("ATTACH DATABASE ? AS kopie KEY ?", (str(target), _raw_key(key)))
        conn.execute("SELECT sqlcipher_export('kopie')").fetchall()
        version = conn.execute("PRAGMA main.user_version").fetchone()[0]
        conn.execute(f"PRAGMA kopie.user_version = {version}")
        conn.commit()
        tables = [r[0] for r in conn.execute("SELECT name FROM main.sqlite_master WHERE type = 'table'")]
        same = _same_rows(conn, "sqlite_master", "type, name, tbl_name, sql") and all(_same_rows(conn, f'"{t}"', "*") for t in tables)
        if not same or not is_intact(conn, "kopie"):
            raise CopyError("Die verschlüsselte Kopie weicht vom Original ab.")
    finally:
        conn.close()


def _same_rows(conn: sqlite3.Connection, table: str, columns: str) -> bool:
    old, new = f"SELECT {columns} FROM main.{table}", f"SELECT {columns} FROM kopie.{table}"
    counts = conn.execute(f"SELECT (SELECT COUNT(*) FROM main.{table}), (SELECT COUNT(*) FROM kopie.{table})").fetchone()
    return counts[0] == counts[1] and not conn.execute(f"SELECT EXISTS ({old} EXCEPT {new})").fetchone()[0]


def rows(cursor: sqlite3.Cursor) -> list[dict]:
    return [dict(r) for r in cursor.fetchall()]


def get_setting(conn: sqlite3.Connection, key: str, default: str = "") -> str:
    row = conn.execute("SELECT value FROM settings WHERE key = ?", (key,)).fetchone()
    return row["value"] if row else default


def set_setting(conn: sqlite3.Connection, key: str, value: str) -> None:
    conn.execute(
        "INSERT INTO settings(key, value) VALUES (?, ?) ON CONFLICT(key) DO UPDATE SET value = excluded.value",
        (key, value),
    )
