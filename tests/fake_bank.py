"""Kleiner FinTS-Server, der den Ablauf der DKB nachspielt: Anmeldung mit Freigabe in der App,
Girokonto, Kreditkarte ohne IBAN, auf Wunsch ein Depot und ein Konto, das die Bank nicht herausgibt. Alle Daten sind erfunden."""

from __future__ import annotations

import base64
import re
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer

from fints.formals import (
    BankIdentifier,
    EncryptionAlgorithm,
    KeyName,
    SecurityDateTime,
    SecurityIdentificationDetails,
    SecurityProfile,
)
from fints.segments.message import HNHBK3, HNHBS1, HNVSD1, HNVSK3
from fints.types import SegmentSequence

PIN = "geheim-pin"
LOGIN = "beispielnutzer"
IBAN = "DE02120300000000202051"
CARD = "4998123412344711"

_APP = "940:2:SealOne:Decoupled::DKB-App:::Text:2048:N:1:N:0:0:N:N:00:0:N:0:180:1:1:J:J"
_CHIPTAN = "913:2:QRTAN:QRTAN:1.3.2:chipTAN QR:6:1:TAN:2048:N:1:N:0:0:N:N:00:0:N:0"


def _statement(account: str, *movements: tuple[str, str, str, str]) -> bytes:
    lines = ["", ":20:STARTUMS", f":25:12030000/{account}", ":28C:0", ":60F:C261201EUR0,00"]
    for day, amount, who, what in movements:
        lines += [f":61:{day}{day[2:]}{amount}NMSCNONREF", f":86:105?00LASTSCHRIFT?20SVWZ+{what}?32{who}"]
    lines += [":62F:C261220EUR0,00", "-"]
    return "\r\n".join(lines).encode("iso-8859-1")


DEPOT = "500123456"
DEPOT_STATEMENT = f""":16R:GENL
:28E:1/ONLY
:97A::SAFE//12030000/{DEPOT}
:17B::ACTI//Y
:16S:GENL
:16R:FIN
:35B:ISIN XF0000000001
/DE/XF0001
BEISPIEL ETF
ÜBERSEE
:90B::MRKT//ACTU/EUR98,09
:98A::PRIC//20261218
:93B::AGGR//UNIT/135,25
:19A::HOLD//EUR13266,67
:70E::HOLD//1STK
282,07+EUR
:16S:FIN
:16R:FIN
:35B:ISIN XF0000000002
/DE/XF0002
MUSTER ANLEIHE 26/36
:90A::MRKT//PRCT/94,2
:93B::AGGR//FAMT/3000,
:19A::HOLD//EUR2826,
:16S:FIN
-
"""


class FakeBank:
    """`approve_after` = Zahl der Statusabfragen, bis die Freigabe in der App als erteilt gilt.

    `refusal` = Rückmeldungen, mit denen die Bank jede Anmeldung abbricht. Danach antwortet sie wie die DKB nur noch mit Fehler 400.
    `depot` = Antwort auf die Depotabfrage, ohne Angabe gibt es kein Depot. `depot_tan`: Sie braucht eine eigene Freigabe.
    """

    def __init__(self, approve_after: int = 2, methods: tuple[str, ...] = ("940",), depot: str | None = None,
                 depot_tan: bool = False) -> None:
        self.depot, self.depot_tan, self.pending = depot, depot_tan, ""
        self.approve_after = approve_after
        self.refusal = ""
        self.methods = methods
        self.polls = 0
        self.requests: list[bytes] = []
        self.dialogs = 0
        bank = self

        class Handler(BaseHTTPRequestHandler):
            def do_POST(self):
                message = base64.b64decode(self.rfile.read(int(self.headers["Content-Length"])))
                bank.requests.append(message)
                if bank.refusal and b"+300+0+" not in message[:60]:
                    return self.send_error(400)
                payload = base64.b64encode(bank.answer(message))
                self.send_response(200)
                self.send_header("Content-Length", str(len(payload)))
                self.end_headers()
                self.wfile.write(payload)

            def log_message(self, *args):
                pass

        self.server = HTTPServer(("127.0.0.1", 0), Handler)
        self.url = f"http://127.0.0.1:{self.server.server_port}/fints"
        threading.Thread(target=self.server.serve_forever, daemon=True).start()

    def close(self) -> None:
        self.server.shutdown()
        self.server.server_close()

    def answer(self, message: bytes) -> bytes:
        dialog = re.match(rb"HNHBK:1:3\+\d+\+300\+([^+]+)", message).group(1).decode()
        number = int(re.match(rb"HNHBK:1:3\+\d+\+300\+[^+]+\+(\d+)", message).group(1))
        if dialog == "0":
            self.dialogs += 1
            dialog = f"DIALOG{self.dialogs}"
        reply = SegmentSequence([
            HNHBK3(hbci_version=300, dialog_id=dialog, message_number=number),
            HNVSK3(SecurityProfile("PIN", "1"), "998", "1", SecurityIdentificationDetails("1", None, "0"),
                   SecurityDateTime("1"), EncryptionAlgorithm("2", "2", "13", None, "5", "1"),
                   KeyName(BankIdentifier("280", "12030000"), "0", "S", 0, 0), "0"),
            HNVSD1(),
            HNHBS1(message_number=number),
        ])
        reply.segments[2].data = self.body(message)
        for index, segment in enumerate(reply.find_segments(callback=lambda s: s.header.type not in ("HNVSK", "HNVSD"))):
            segment.header.number = index
        return reply.render_bytes()

    def body(self, message: bytes) -> bytes:
        if self.refusal:
            return f"HIRMG::2+{self.refusal}'".encode("iso-8859-1")
        pin = re.search(rb"HNSHA:\d+:\d+\+[^+]*\+[^+]*\+([^:+']+)", message)
        if not pin or pin.group(1).decode() != PIN:
            return "HIRMG::2+9050::Teilweise fehlerhaft+9931::Anmeldename oder PIN ist falsch'".encode("iso-8859-1")
        out = [b"HIRMG::2+0010::Nachricht entgegengenommen'"]
        if b"'HKVVB:" in message:
            out.append(self._login(message))
        if b"'HKSYN:" in message:
            out.append(b"HISYN::4:5+SYSTEM1'")
        # Freigabestatus in der App (TAN-Prozess S)
        poll = re.search(rb"'HKTAN:(\d+):7\+S\+", message)
        if poll:
            self.polls += 1
            segment = poll.group(1).decode()
            code = "0020::Auftrag ausgeführt" if self.polls >= self.approve_after else "3956::Freigabe steht noch aus"
            out.append(f"HIRMS::2:{segment}+{code}'HITAN::7:{segment}+S++REF1'".encode("iso-8859-1"))
            if self.pending and self.polls >= self.approve_after:
                out.append(self._holdings(self.pending))
                self.pending = ""
        if b"'HKSPA:" in message:
            out.append(f"HISPA::1:4+J:{IBAN}:BYLADEM1001:0000202051::280:12030000'".encode())
        for command, reply in ((b"HKKAZ", self._transactions), (b"HKSAL", self._balance)):
            found = re.search(rb"'" + command + rb":(\d+):7\+([^+]+)\+", message)
            if found:
                out.append(reply(found.group(1).decode(), found.group(2).decode()))
        wanted = re.search(rb"'HKWPD:(\d+):6\+" + DEPOT.encode(), message)
        tan = re.search(rb"'HKTAN:(\d+):7\+4\+HKWPD", message)
        if wanted and tan and self.depot_tan:
            self.pending, self.polls = wanted.group(1).decode(), 0
            segment = tan.group(1).decode()
            out.append(f"HIRMS::2:{segment}+3955::Bitte in der App freigeben'"
                       f"HITAN::7:{segment}+4++REF2+Bitte bestätige die Depotabfrage.'".encode("iso-8859-1"))
        elif wanted:
            out.append(self._holdings(wanted.group(1).decode()))
        return b"".join(out)

    def _holdings(self, segment: str) -> bytes:
        if re.fullmatch(r"\d{4}", self.depot):  # nur ein Rückmeldecode, keine Aufstellung
            return f"HIRMS::2:{segment}+{self.depot}::Keine Aufstellung'".encode()
        data = self.depot.replace("\n", "\r\n").encode("iso-8859-1")
        return f"HIWPD::6:{segment}+@{len(data)}@".encode() + data + b"'"

    def _login(self, message: bytes) -> bytes:
        methods = ":".join(self.methods)
        parts = [
            f"HIRMS::2:3+3050::BPD nicht mehr aktuell+3920::Zugelassene Verfahren:{methods}+0020::Dialog ok'",
            "HIBPA:6:3:4+12+280:12030000+DKB Test+1+1+300+500'",
            "HISPAS:7:1:4+1+1+1+J:J:N:sepade?:xsd?:pain.001.001.02.xsd'",
            "HIKAZS:8:7:4+1+1+1+365:J:N'HISALS:9:7:4+1+1+1'",
            f"HITANS:10:7:4+1+1+1+N:N:0:{_APP}:{_CHIPTAN}'",
            "HICCSS:16:1:4+1+1+1'",  # Überweisungen bietet die Bank an, die Anwendung darf sie nicht nutzen
            f"HIPINS:11:1:4+1+1+1+5:38:6:::HKSPA:N:HKKAZ:J:HKSAL:N:HKCCS:J:HKWPD:{'J' if self.depot_tan else 'N'}'",
            f"HIUPA:12:4:4+{LOGIN}+5+0'",
            f"HIUPD:13:6:4+0000202051::280:12030000+{IBAN}+{LOGIN}+1+EUR+Beispiel+Alex+Girokonto++HKSAL:1+HKKAZ:1'",
            f"HIUPD:14:6:4+{CARD}::280:12030000++{LOGIN}+50+EUR+Beispiel+Alex+Visa Kreditkarte++HKSAL:1+HKKAZ:1'",
            f"HIUPD:15:6:4+999::280:12030000++{LOGIN}+10+EUR+Beispiel+Alex+Altes Sparbuch++HKSAL:1'",
        ]
        if self.depot:
            parts += ["HIWPDS:17:6:4+1+1+1+J:N:N'",
                      f"HIUPD:18:6:4+{DEPOT}::280:12030000++{LOGIN}+30+EUR+Beispiel+Alex+Broker++HKWPD:1'"]
        tan = re.search(rb"'HKTAN:(\d+):7\+4\+HKIDN", message)
        if tan:
            # Wie manche echte Server erst 0030, dann 3955.
            segment = tan.group(1).decode()
            parts.append(f"HIRMS::2:{segment}+0030::Auftrag empfangen+3955::Bitte in der App freigeben'"
                         f"HITAN::7:{segment}+4++REF1+Bitte bestätige die Anmeldung in der DKB-App.'")
        return "".join(parts).encode("iso-8859-1")

    def _transactions(self, segment: str, account: str) -> bytes:
        if IBAN in account:
            data = _statement("0000202051", ("261218", "D45,67", "REWE Markt GmbH", "Einkauf"),
                              ("261215", "C2500,00", "Muster AG", "Gehalt 12/2026"))
        elif CARD in account:
            data = _statement("4711", ("261219", "D12,40", "Café Morgenrot", "Karte"))
        else:
            return f"HIRMS::2:{segment}+9210::Konto 999 nicht freigeschaltet'".encode()
        return f"HIKAZ::7:{segment}+@{len(data)}@".encode() + data + b"'"

    def _balance(self, segment: str, account: str) -> bytes:
        sign, amount = ("C", "1234,56") if IBAN in account else ("D", "12,4")
        number = "0000202051" if IBAN in account else CARD
        return f"HISAL::7:{segment}+::{number}::280:12030000+Konto+EUR+{sign}:{amount}:EUR:20261220'".encode()
