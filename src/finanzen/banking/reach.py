"""Warum die Verbindung zum Bankserver scheitert: verständlich für den Benutzer, genau für den Diagnosebericht.

In den Bericht kommen nur Fehlerarten, Statuscodes und der Aussteller des Zertifikats, nie Fehlertexte oder Inhalte.
"""

from __future__ import annotations

import socket
import ssl
import sys
from collections.abc import Iterator
from urllib.parse import urljoin, urlparse

import requests
from requests.adapters import HTTPAdapter
from urllib3.exceptions import NameResolutionError

_TIMEOUT_SECONDS = 60
_LOOK_SECONDS = 10
# Prüfergebnisse von OpenSSL und Windows
_NOT_VALID_TODAY = (9, 10, 0x800B0101)
_WRONG_HOST = (62, 64, 0x800B010F)
_BLOCKED = (10013, 13, 1)  # Windows und Linux: Verbindung nicht erlaubt


class _WindowsCertificates(HTTPAdapter):
    """Prüft Zertifikate wie der Browser mit Windows und nur ersatzweise mit der mitgelieferten Liste.

    Windows kennt auch Aussteller, die der Liste fehlen, und lädt ein Zwischenzertifikat nach, das der Server nicht mitschickt.
    """

    def _context(self) -> ssl.SSLContext:
        import truststore

        return truststore.SSLContext(ssl.PROTOCOL_TLS_CLIENT)

    def init_poolmanager(self, *args, **kwargs):
        super().init_poolmanager(*args, ssl_context=self._context(), **kwargs)

    def proxy_manager_for(self, proxy, **kwargs):
        return super().proxy_manager_for(proxy, **{"ssl_context": self._context(), **kwargs})


class Session(requests.Session):
    """Feste Zeitlimits und keine Weiterleitungen: die PIN geht nur an die eingetragene Adresse."""

    refusal: requests.Response | None = None  # letzte Antwort, falls sie ein Fehler war

    def __init__(self) -> None:
        super().__init__()
        if sys.platform == "win32":
            self.mount("https://", _WindowsCertificates())

    def request(self, method, url, **kwargs):
        kwargs.setdefault("timeout", _TIMEOUT_SECONDS)
        kwargs["allow_redirects"] = False
        self.refusal = None
        response = super().request(method, url, **kwargs)
        if not 200 <= response.status_code <= 299:
            self.refusal = response
        return response


def explain(error: Exception, url: str, refusal: requests.Response | None) -> tuple[str, dict]:
    """Meldung für den Benutzer und Angaben für den Diagnosebericht."""
    target = urlparse(url)
    server = target.hostname or ""
    if refusal is not None:
        return _refused(server, refusal)
    causes = list(_causes(error))
    numbers = [c.errno for c in causes if isinstance(c, OSError) and isinstance(c.errno, int)]
    report = {"server": server, "errors": [type(c).__name__ for c in causes], **({"error_number": numbers[-1]} if numbers else {})}

    def found(*kinds) -> Exception | None:
        return next((c for c in causes if isinstance(c, kinds)), None)

    if certificate := found(ssl.SSLCertVerificationError):
        return _untrusted(server, target.port or 443, certificate, report)
    if found(requests.exceptions.ProxyError):
        problem, text = "proxy", ("Auf deinem Rechner ist ein Proxyserver eingestellt, und über ihn kommt keine Verbindung zur Bank zustande. "
                                  "Unter Windows steht er in den Einstellungen bei „Netzwerk und Internet“, „Proxy“.")
    elif found(ssl.SSLError):
        problem, text = "tls", (f"Die verschlüsselte Verbindung zu {server} kam nicht zustande. Oft liegt das an einem Virenschutz oder einer "
                                "Firewall. Versuche es später noch einmal, und sieh dort nach, wenn es dabei bleibt.")
    elif found(NameResolutionError, socket.gaierror):
        problem, text = "name", f"Die Adresse {server} wurde nicht gefunden. Prüfe, ob das Internet funktioniert und die Serveradresse stimmt."
    elif found(requests.exceptions.Timeout, TimeoutError):
        problem, text = "timeout", (f"{server} hat nicht rechtzeitig geantwortet. Versuche es in einigen Minuten noch einmal. Bleibt es dabei, "
                                    "sperrt vielleicht eine Firewall die Verbindung.")
    elif found(PermissionError) or any(n in _BLOCKED for n in numbers):
        problem, text = "blocked", "Eine Firewall oder ein Virenschutz auf deinem Rechner lässt Finanzen nicht ins Internet. Erlaube es dort für Finanzen."
    elif found(ConnectionRefusedError):
        problem, text = "refused", f"{server} nimmt gerade keine Verbindung an. Versuche es später noch einmal oder prüfe die Serveradresse."
    elif found(ConnectionError):
        problem, text = "aborted", (f"Die Verbindung zu {server} wurde abgebrochen. Versuche es später noch einmal. Bleibt es dabei, sperrt "
                                    "vielleicht eine Firewall oder ein Virenschutz die Verbindung.")
    else:
        problem, text = "other", "Prüfe die Internetverbindung und die Serveradresse. Der Diagnosebericht hilft bei der Fehlersuche."
    return f"Der Bankserver ist nicht erreichbar. {text}", {"problem": problem, **report}


def _causes(error: BaseException | None) -> Iterator[BaseException]:
    seen = set()
    while error is not None and id(error) not in seen:
        seen.add(id(error))
        yield error
        error = error.__cause__ or error.__context__


def _refused(server: str, response: requests.Response) -> tuple[str, dict]:
    """Der Server ist da, nimmt die Anfrage aber nicht an."""
    status = response.status_code
    report = {"problem": "http", "server": server, "http_status": status, "answered_by": response.headers.get("Server", "")[:60]}
    if 300 <= status <= 399:
        address = urlparse(urljoin(response.url, response.headers.get("Location", "")))
        report["redirect_to"] = elsewhere = f"{address.scheme}://{address.hostname}{address.path}"
        return (f"Der Bankserver verweist auf eine andere Adresse ({elsewhere}). Vermutlich hat die Bank ihre Serveradresse geändert. "
                "Finanzen folgt dem nicht von selbst, damit dein Passwort nur an die eingetragene Adresse geht."), report
    if status >= 500:
        return f"Der Bankserver hat gerade eine Störung (Fehler {status}). An deinen Angaben liegt es nicht. Versuche es später noch einmal.", report
    return (f"Der Bankserver ist erreichbar, lehnt die Anfrage aber ab (Fehler {status}). Prüfe die Serveradresse. Stimmt sie, hilft der "
            "Diagnosebericht bei der Fehlersuche."), report


def _untrusted(server: str, port: int, error: ssl.SSLCertVerificationError, report: dict) -> tuple[str, dict]:
    issuer = _issuer(server, port)
    report = {"problem": "certificate", **report, "certificate": error.verify_message, "certificate_code": error.verify_code, "issuer": issuer}
    safe = "Finanzen hat die Verbindung deshalb abgebrochen, dein Passwort wurde nicht übertragen."
    if error.verify_code in _NOT_VALID_TODAY:
        return f"Das Zertifikat von {server} ist heute nicht gültig. {safe} Prüfe Datum und Uhrzeit deines Rechners.", report
    if error.verify_code in _WRONG_HOST:
        return f"Unter {server} meldet sich ein anderer Server. {safe} Prüfe die Serveradresse.", report
    return (f"Die Verbindung zu {server} ist nicht sicher: Das Zertifikat stammt von einer unbekannten Stelle{f' („{issuer}“)' if issuer else ''}. "
            f"{safe} Meist prüft ein Virenschutz verschlüsselte Verbindungen mit. Nimm {server} dort von der Prüfung aus."), report


def _issuer(server: str, port: int) -> str:
    """Wer das abgelehnte Zertifikat ausgestellt hat, etwa ein Virenschutz. Übertragen wird dabei nichts."""
    def look(context: ssl.SSLContext, binary: bool):
        with socket.create_connection((server, port), _LOOK_SECONDS) as plain, context.wrap_socket(plain, server_hostname=server) as secure:
            return secure.getpeercert(binary)

    context = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
    context.check_hostname, context.verify_mode = False, ssl.CERT_NONE
    try:
        certificate = look(context, True)
        # Lesbar liefert Python ein Zertifikat nur nach bestandener Prüfung. Also gilt dieses eine hier als vertrauenswürdig.
        context.load_verify_locations(cadata=certificate)
        context.verify_mode, context.verify_flags = ssl.CERT_REQUIRED, ssl.VERIFY_X509_PARTIAL_CHAIN
        names = {key: value for part in look(context, False)["issuer"] for key, value in part}
    except (OSError, ValueError):
        return ""
    return (names.get("commonName") or names.get("organizationName") or "")[:80]
