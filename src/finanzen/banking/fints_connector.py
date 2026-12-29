"""FinTS-3.0-Abruf (HBCI PIN/TAN) auf Basis von python-fints, vorkonfiguriert für die DKB.

Sicherheitsleitplanken:
  * Es werden nur lesende Geschäftsvorfälle gesendet (siehe _READ_ONLY_SEGMENTS). Überweisungen
    sind technisch gesperrt, auch falls sie später versehentlich aufgerufen würden.
  * Die PIN bleibt im Arbeitsspeicher und landet weder in Datenbank noch Protokoll.
  * Die Diagnose enthält nur Rückmeldecodes und Fähigkeiten der Bank, keine Konto- oder Umsatzdaten.
"""

from __future__ import annotations

import base64
import logging
import re
from datetime import date
from urllib.parse import urlparse

from fints.client import FinTS3PinTanClient, FinTSOperations, NeedTANResponse
from fints.exceptions import (
    FinTSClientPINError,
    FinTSClientTemporaryAuthError,
    FinTSConnectionError,
    FinTSError,
    FinTSUnsupportedOperation,
)
from fints.formals import KTI1, BankIdentifier
from fints.models import SEPAAccount
from fints.segments.depot import HKWPD5, HKWPD6

from .. import __version__
from ..config import is_loopback
from ..importers.base import ParsedStatement, RawTransaction
from ..importers.camt import parse_bytes as parse_camt
from ..importers.mt535 import parse_positions
from ..importers.mt940 import parse_transactions as parse_mt940
from ..money import to_cents
from . import reach
from .base import (
    BankError,
    Challenge,
    Choice,
    ConnectionSettings,
    FetchedAccount,
    FetchResult,
    Interaction,
    SyncCancelled,
)

# Die Bibliothek protokolliert Nachrichteninhalte. Davon soll nichts in Konsole oder Logdateien gelangen.
for _name in ("fints", "mt940"):
    logging.getLogger(_name).setLevel(logging.CRITICAL + 1)

DKB = {"bank_code": "12030000", "url": "https://fints.dkb.de/fints", "name": "DKB"}

_READ_ONLY_SEGMENTS = frozenset({"HKSPA", "HKSAL", "HKKAZ", "HKCAZ", "HKWPD"})

# Kontoart laut FinTS-Spezifikation (Zehnerstelle) → Kontotyp der Anwendung
_ACCOUNT_TYPES = {0: "giro", 1: "savings", 2: "savings", 3: "depot", 4: "loan", 5: "credit_card", 6: "depot",
                  7: "savings"}


_ABORTED, _NOT_REGISTERED = "9800", "9078"  # Rückmeldecodes: Dialog abgebrochen, FinTS-Produkt nicht registriert


class ReadOnlyClient(FinTS3PinTanClient):
    """python-fints-Client, der nur lesen kann und Rückmeldecodes für die Diagnose sammelt."""

    def __init__(self, *args, **kwargs):
        self.response_log: list[tuple[str, str]] = []
        super().__init__(*args, **kwargs)
        self.connection.session = reach.Session()

    def _process_response(self, dialog, segment, response):
        self.response_log.append((response.code, response.text or ""))
        super()._process_response(dialog, segment, response)

    def _send_with_possible_retry(self, dialog, command_seg, resume_func):
        if command_seg.header.type not in _READ_ONLY_SEGMENTS:
            raise PermissionError(f"{command_seg.header.type} ist gesperrt: die Anwendung liest nur.")
        return super()._send_with_possible_retry(dialog, command_seg, resume_func)

    def _send_pay_with_possible_retry(self, dialog, command_seg, resume_func):
        raise PermissionError("Zahlungsaufträge sind gesperrt: die Anwendung liest nur.")

    def _get_transactions_mt940(self, dialog, hkkaz, account, start_date, end_date, include_pending):
        # Wie in der Bibliothek, aber mit eigenem MT940-Parser (IBAN getrennt vom Namen, richtige
        # Vorzeichen bei Storno). Vorgemerkte Umsätze werden bewusst ignoriert.
        return self._fetch_with_touchdowns(
            dialog,
            lambda touchdown: hkkaz(
                account=hkkaz._fields["account"].type.from_sepa_account(account),
                all_accounts=False, date_start=start_date, date_end=end_date, touchdown_point=touchdown,
            ),
            lambda responses: parse_mt940("".join(s.statement_booked.decode("iso-8859-1") for s in responses)),
            "HIKAZ",
        )

    def get_holdings(self, account):
        """Wie in der Bibliothek, aber mit eigenem MT535-Parser, auch wenn die Bank erst eine Freigabe verlangt."""
        asked = len(self.response_log)

        def positions(responses):
            if not responses and not any(code == "3010" for code, _ in self.response_log[asked:]):  # 3010: keine Einträge
                raise ValueError("Die Bank hat keine Depotaufstellung geliefert.")
            return parse_positions([s.holdings.decode("iso-8859-1") for s in responses]) if responses else []

        with self._get_dialog() as dialog:
            hkwpd = self._find_highest_supported_command(HKWPD5, HKWPD6)
            return self._fetch_with_touchdowns(
                dialog,
                lambda touchdown: hkwpd(account=hkwpd._fields["account"].type.from_sepa_account(account), touchdown_point=touchdown),
                positions,
                "HIWPD",
            )


def _kti1_from_account(cls, account):
    """Kontoverbindung auch für Konten ohne IBAN (Kreditkarten, Depots) vollständig angeben."""
    if account.iban:
        return cls(iban=account.iban, bic=account.bic)
    return cls(
        account_number=account.accountnumber, subaccount_number=account.subaccount,
        bank_identifier=BankIdentifier(country_identifier="280", bank_code=account.blz),
    )


KTI1.from_sepa_account = classmethod(_kti1_from_account)


class FinTSConnector:
    def __init__(self, settings: ConnectionSettings) -> None:
        self.settings = settings
        self.diagnostics: dict = {"app_version": __version__, "bank_code": settings.bank_code, "step": "Start"}
        parsed = urlparse(settings.url)
        if parsed.scheme != "https" and not is_loopback(parsed.hostname or ""):
            raise BankError("Die FinTS-Adresse muss mit https:// beginnen.")
        if not settings.product_id:
            raise BankError(
                "Es fehlt die FinTS-Registrierungsnummer (Produkt-ID). Sie wird einmalig und kostenlos bei der Deutschen Kreditwirtschaft "
                "beantragt (Anleitung unter „Bankverbindung“)."
            )

    # --- Ablauf ---------------------------------------------------------------------------------

    def fetch(self, interaction: Interaction, since: date) -> FetchResult:
        client = None
        try:
            client = self._create_client()
            return self._fetch(client, interaction, since)
        except FinTSClientPINError as exc:
            raise BankError(
                "Die Bank hat die Anmeldung abgelehnt. Bitte Anmeldename und Passwort prüfen, bevor du es erneut "
                "versuchst: nach mehreren Fehlversuchen sperrt die Bank den Zugang." + self._bank_says(client),
                forget_pin=True,
            ) from exc
        except FinTSClientTemporaryAuthError as exc:
            raise BankError(
                "Der Zugang ist bei der Bank vorläufig gesperrt. Bitte im Online-Banking entsperren.", forget_pin=True
            ) from exc
        except FinTSConnectionError as exc:
            message, self.diagnostics["connection"] = reach.explain(
                exc, self.settings.url, client.connection.session.refusal if client else None)
            if self._bank_said(client, _ABORTED):
                # Danach weist der Server alles Weitere ab, auch das Abmelden. Der Grund steht in der Meldung davor.
                message = self._declined(client)
            raise BankError(message) from exc
        except FinTSError as exc:
            raise BankError(self._declined(client)) from exc
        except (BankError, SyncCancelled):
            raise
        except Exception as exc:
            self.diagnostics["exception"] = type(exc).__name__
            if self._bank_said(client, _ABORTED):
                raise BankError(self._declined(client)) from exc
            raise BankError(
                f"Unerwartete Antwort der Bank ({type(exc).__name__}).{self._bank_says(client)} "
                "Der Diagnosebericht hilft bei der Fehlersuche und enthält keine Kontodaten."
            ) from exc
        finally:
            if client is not None:
                self._collect_diagnostics(client)

    def _create_client(self) -> ReadOnlyClient:
        s = self.settings
        client = ReadOnlyClient(
            s.bank_code, s.login_name, s.pin, s.url,
            customer_id=s.customer_id or None, product_id=s.product_id, product_version=__version__,
            from_data=s.client_state,
        )
        if s.client_state is None and s.tan_medium:
            client.selected_tan_medium = s.tan_medium
        return client

    def _fetch(self, client: ReadOnlyClient, interaction: Interaction, since: date) -> FetchResult:
        self._step(interaction, "Verbindung zur Bank wird aufgebaut …")
        self._choose_tan_method(client, interaction)

        result = FetchResult()
        self._step(interaction, "Anmeldung läuft …")
        with client:
            if isinstance(client.init_tan_response, NeedTANResponse):
                client.init_tan_response = self._approve(client, interaction, client.init_tan_response)
            self._step(interaction, "Konten werden abgerufen …")
            sepa_accounts = self._approve(client, interaction, client.get_sepa_accounts())
            for account, info in self._all_accounts(client, sepa_accounts):
                result.accounts.append(self._fetch_account(client, interaction, account, info, since))
        self._step(interaction, "Abruf abgeschlossen, Umsätze werden übernommen …")
        result.client_state = client.deconstruct(including_private=True)
        result.tan_mechanism = client.get_current_tan_mechanism()
        result.tan_medium = client.selected_tan_medium
        return result

    def _step(self, interaction: Interaction, message: str) -> None:
        self.diagnostics["step"] = message
        interaction.progress(message)

    # --- TAN-Verfahren und Freigabe -----------------------------------------------------------------

    def _choose_tan_method(self, client: ReadOnlyClient, interaction: Interaction) -> None:
        if not client.get_current_tan_mechanism():
            client.fetch_tan_mechanisms()
        # python-fints wählt von sich aus das erste Verfahren. Entscheidend ist aber die Wahl des Benutzers.
        mechanisms = {k: m for k, m in client.get_tan_mechanisms().items() if k != "999"}
        if mechanisms:
            wanted = self.settings.tan_mechanism
            if wanted not in mechanisms:
                if len(mechanisms) == 1:
                    wanted = next(iter(mechanisms))
                else:
                    wanted = interaction.choose(
                        "Welches Freigabeverfahren möchtest du verwenden?",
                        [Choice(key, f"{m.name}") for key, m in mechanisms.items()],
                    )
                client.selected_tan_medium = None
            if client.get_current_tan_mechanism() != wanted:
                client.set_tan_mechanism(wanted)
        if client.selected_tan_medium is None and mechanisms and client.is_tan_media_required():
            _, media = client.get_tan_media()
            names = [m.tan_medium_name for m in media if m.tan_medium_name]
            if len(names) > 1:
                client.selected_tan_medium = interaction.choose(
                    "Welches Gerät möchtest du für die Freigabe verwenden?", [Choice(n, n) for n in names]
                )
            else:
                client.selected_tan_medium = names[0] if names else ""

    def _approve(self, client: ReadOnlyClient, interaction: Interaction, response):
        """Starke Kundenauthentifizierung durchführen, bis die Bank das eigentliche Ergebnis liefert."""
        while isinstance(response, NeedTANResponse):
            mechanism = client.get_tan_mechanisms().get(client.get_current_tan_mechanism())
            # Manche Server melden zuerst 0030 und erst danach 3955. Dann fehlt der Bibliothek die Kennzeichnung.
            if str(getattr(mechanism, "zka_id", "") or "").lower().startswith("decoupled"):
                response.decoupled = True
            challenge = Challenge(text=response.challenge or "", image_data_uri=_matrix_image(response))
            if response.decoupled:
                state = {"response": response}

                def is_approved(state=state) -> bool:
                    state["response"] = client.send_tan(state["response"], "")
                    return not (isinstance(state["response"], NeedTANResponse) and state["response"].decoupled)

                automatic = getattr(mechanism, "automated_polling_allowed", None)
                interaction.await_app_approval(
                    challenge, is_approved,
                    first_wait=_seconds(getattr(mechanism, "wait_before_first_poll", None), 5),
                    next_wait=_seconds(getattr(mechanism, "wait_before_next_poll", None), 3),
                    automatic=automatic is not False,
                )
                response = state["response"]
            else:
                response = client.send_tan(response, interaction.enter_tan(challenge))
        return response

    # --- Konten und Umsätze ---------------------------------------------------------------------------

    def _all_accounts(self, client: ReadOnlyClient, sepa_accounts: list[SEPAAccount]) -> list[tuple[SEPAAccount, dict]]:
        """SEPA-Konten plus Konten ohne IBAN (Karten, Depots), die nur in den Benutzerdaten stehen."""
        infos = client.get_information()["accounts"]
        remaining = list(infos)
        result = []
        for account in sepa_accounts:
            info = next(
                (i for i in remaining if (i["iban"] and i["iban"] == account.iban)
                 or (i["account_number"] and i["account_number"] == account.accountnumber)), None)
            if info:
                remaining.remove(info)
            result.append((account, info or {}))
        bic = next((a.bic for a in sepa_accounts if a.bic), "BYLADEM1001")
        for info in remaining:
            if info["account_number"]:
                result.append((
                    SEPAAccount(info["iban"] or None, bic, info["account_number"], info["subaccount_number"] or "",
                                self.settings.bank_code), info))
        return result

    def _fetch_account(self, client: ReadOnlyClient, interaction: Interaction, account: SEPAAccount, info: dict,
                       since: date) -> FetchedAccount:
        kind = _ACCOUNT_TYPES.get((info.get("type") or 1) // 10, "other")
        product = (info.get("product_name") or "").strip()
        digits = re.sub(r"\D", "", account.accountnumber or "")
        statement = ParsedStatement(
            format="FinTS", account_type=kind, institution="DKB" if self.settings.bank_code == DKB["bank_code"] else "",
            iban=account.iban or "", account_name=product or {"giro": "Girokonto", "credit_card": "Kreditkarte",
                                                               "savings": "Sparkonto", "depot": "Depot"}.get(kind, "Konto"),
            card_last4=digits[-4:] if kind == "credit_card" and len(digits) >= 15 else "",
        )
        if statement.institution:
            statement.account_name = f"{statement.institution} {statement.account_name}"
        fetched = FetchedAccount(ref=account.iban or f"{account.accountnumber}/{account.subaccount or ''}", statement=statement)
        if (info.get("currency") or "EUR") != "EUR":
            fetched.error, fetched.unsupported = "Fremdwährungskonten werden noch nicht unterstützt.", True
            return fetched

        self._step(interaction, f"{statement.account_name} wird abgerufen …")
        note = {"type": kind, "product": product, "iban": bool(account.iban),
                "operations": sorted(op.name for op, ok in (info.get("supported_operations") or {}).items() if ok)}
        self.diagnostics.setdefault("accounts", []).append(note)
        try:
            if kind == "depot":
                statement.positions = self._approve(client, interaction, client.get_holdings(account))
                # Nur zählen, welche Angaben die Bank liefert, nie die Angaben selbst.
                note["positions"] = {"count": len(statement.positions),
                                     "isin": sum(bool(p.isin) for p in statement.positions),
                                     "cost": sum(p.cost_cents is not None for p in statement.positions)}
                statement.balance_cents = sum(p.value_cents for p in statement.positions)
                statement.balance_date = date.today()
            else:
                statement.transactions = self._transactions(client, interaction, account, since)
                balance = self._approve(client, interaction, client.get_balance(account))
                if balance is not None:
                    statement.balance_cents = to_cents(balance.amount.amount)
                    statement.balance_date = date(balance.date.year, balance.date.month, balance.date.day)
            note["result"] = "ok"
        except FinTSUnsupportedOperation:
            note["result"] = "nicht unterstützt"
            fetched.error = "Die Bank stellt dieses Konto nicht über FinTS bereit. Bitte per CSV importieren."
            fetched.unsupported = True
        except (SyncCancelled, FinTSClientPINError, FinTSClientTemporaryAuthError, FinTSConnectionError):
            raise
        except Exception as exc:  # noqa: BLE001 – ein Konto darf die übrigen nicht blockieren
            note["result"] = f"Fehler: {type(exc).__name__}"
            fetched.error = f"Abruf nicht möglich.{self._bank_says(client)} Alternativ per CSV importieren."
        return fetched

    def _transactions(self, client: ReadOnlyClient, interaction: Interaction, account: SEPAAccount,
                      since: date) -> list[RawTransaction]:
        today = date.today()
        if client.bpd.find_segment_first("HIKAZS"):
            return self._approve(client, interaction, client.get_transactions(account, since, today)) or []
        booked, _pending = self._approve(client, interaction, client.get_transactions_xml(account, since, today))
        return [tx for document in booked for tx in parse_camt(document).transactions]

    # --- Diagnose ---------------------------------------------------------------------------------------

    def _redact(self, text: str) -> str:
        for secret in (self.settings.pin, self.settings.login_name, self.settings.customer_id):
            if secret:
                text = text.replace(secret, "…")
        text = re.sub(r"\b[A-Z]{2}\d{2}[A-Z0-9 ]{10,}\b", "…", text)
        text = re.sub(r"\s*[\x00-\x1f]+\s*", " – ", text)  # Die DKB schickt statt des Gedankenstrichs ein Steuerzeichen.
        return re.sub(r"\d{5,}", "…", text)

    @staticmethod
    def _bank_said(client: ReadOnlyClient | None, wanted: str) -> bool:
        return client is not None and any(code == wanted for code, _ in client.response_log)

    def _declined(self, client: ReadOnlyClient | None) -> str:
        """Die Bank ist erreichbar, führt den Abruf aber nicht aus."""
        reason = "Die Bank hat den Abruf nicht ausgeführt."
        if self._bank_said(client, _NOT_REGISTERED):
            reason = ("Die Bank kennt deine Registrierungsnummer noch nicht. Prüfe sie auf Tippfehler. Stimmt sie, versuche es in einigen "
                      "Tagen noch einmal: Neue Nummern kennen die Banken manchmal nicht sofort.")
        return reason + self._bank_says(client)

    def _bank_says(self, client: ReadOnlyClient | None) -> str:
        """Letzte Fehlermeldung der Bank, ohne Kennungen."""
        if client is None:
            return ""
        errors = [f"{self._redact(text)} ({code})" for code, text in client.response_log if code.startswith("9")]
        return f" Meldung der Bank: {errors[-1]}." if errors else ""

    def _collect_diagnostics(self, client: ReadOnlyClient) -> None:
        self.diagnostics["responses"] = [
            {"code": code, "text": self._redact(text)} for code, text in client.response_log[-40:]
        ]
        try:
            info = client.get_information()
            operations = info["bank"].get("supported_operations", {})
            self.diagnostics.update(
                bank_name=info["bank"].get("name"),
                bank_operations=sorted(op.name for op, ok in operations.items() if ok and isinstance(op, FinTSOperations)),
                transaction_versions=sorted(s.header.version for s in client.bpd.find_segments("HIKAZS")),
                camt=bool(client.bpd.find_segment_first("HICAZS")),
                tan_mechanisms=[
                    {"function": key, "name": m.name, "method": str(getattr(m, "zka_id", ""))}
                    for key, m in client.get_tan_mechanisms().items()
                ],
            )
        except Exception as exc:  # noqa: BLE001 – Diagnose darf den eigentlichen Fehler nicht verdecken
            self.diagnostics["diagnostics_error"] = type(exc).__name__


def _seconds(value: int | None, default: int) -> float:
    """Von der Bank vorgegebene Wartezeit, mindestens eine Sekunde."""
    return float(max(1, default if value is None else value))


def _matrix_image(response: NeedTANResponse) -> str | None:
    if not response.challenge_matrix:
        return None
    mime, data = response.challenge_matrix
    if mime not in ("image/png", "image/jpeg", "image/gif"):
        return None
    return f"data:{mime};base64,{base64.b64encode(data).decode()}"
