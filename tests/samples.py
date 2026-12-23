"""Erfundene Beispieldateien im Aufbau echter Exporte."""

DKB_GIRO = '''\ufeff"Girokonto";"DE02120300000000202051"
""
"Kontostand vom 20.12.2026:";"1.234,56 €"
""
"Buchungsdatum";"Wertstellung";"Status";"Zahlungspflichtige*r";"Zahlungsempfänger*in";"Verwendungszweck";"Umsatztyp";"IBAN";"Betrag (€)";"Gläubiger-ID";"Mandatsreferenz";"Kundenreferenz"
"";"";"Vorgemerkt";"ISSUER";"Kiosk";"VISA Debitkartenumsatz";"Ausgang";"";"-3,50";"";"";""
"18.12.26";"18.12.26";"Gebucht";"ISSUER";"REWE Markt GmbH";"VISA Debitkartenumsatz vom 17.12.2026";"Ausgang";"DE96120300009005290904";"-45,67";"";"";"48376000"
"15.12.26";"15.12.26";"Gebucht";"Muster AG";"Alex Beispiel";"Gehalt 12/2026";"Eingang";"DE75512108001245126199";"2.500";"";"";""
"02.12.26";"02.12.26";"Gebucht";"Alex Beispiel";"Stadtwerke Musterstadt";"Abschlag; Strom ""Dezember""";"Ausgang";"DE21500500009876543210";"-84,00";"DE11ZZZ00000000001";"SW-1001";"RE-1"
'''

DKB_VISA = '''\"Karte";"Visa Kreditkarte";"4998 •••• •••• 4711"
""
"Saldo vom 20.12.2026:";"-120,40 EUR"
""
"Belegdatum";"Wertstellung";"Status";"Beschreibung";"Umsatztyp";"Betrag (€)";"Fremdwährungsbetrag"
"19.12.26";"20.12.26";"Gebucht";"Café Morgenrot";"Im Geschäft";"-12,40";""
"12.12.26";"14.12.26";"Gebucht";"HOTEL ZURICH";"Im Geschäft";"-108,00";"-101,00 CHF"
'''

DKB_GIRO_OLD = '''\"Kontonummer:";"DE02120300000000202051 / Girokonto";

"Von:";"01.01.2022";
"Bis:";"31.01.2022";
"Kontostand vom 31.01.2022:";"987,65 EUR";

"Buchungstag";"Wertstellung";"Buchungstext";"Auftraggeber / Begünstigter";"Verwendungszweck";"Kontonummer";"BLZ";"Betrag (EUR)";"Gläubiger-ID";"Mandatsreferenz";"Kundenreferenz";
"28.01.2022";"28.01.2022";"FOLGELASTSCHRIFT";"Bäckerei Müller";"Rechnung 12";"DE21500500009876543210";"HELADEFFXXX";"-1.012,34";"DE11ZZZ00000000001";"M-1";"K-1";
'''

DKB_VISA_OLD = '''\"Kreditkarte:";"4998********4711";

"Von:";"01.01.2022";
"Saldo:";"-10 EUR";
"Datum:";"31.01.2022";

"Umsatz abgerechnet und nicht im Saldo enthalten";"Wertstellung";"Belegdatum";"Beschreibung";"Betrag (EUR)";"Ursprünglicher Betrag";
"Nein";"28.01.2022";"27.01.2022";"TANKSTELLE";"-55,10";"";
'''

OTHER_BANK = '''Umsatzanzeige;;;;
Buchungstag;Valuta;Name Zahlungsbeteiligter;Verwendungszweck;Betrag
01.12.2026;01.12.2026;Bio Laden;Einkauf;-23,40
02.12.2026;02.12.2026;Kim Muster;Danke;15,00
kein Datum;;;;
'''

MT940 = "\r\n".join([
    ":20:STARTUMS", ":25:12030000/0000202051", ":28C:0", ":60F:C261201EUR1041,23",
    ":61:2612021202D45,67NMSCNONREF",
    ":86:105?00FOLGELASTSCHRIFT?109310?20EREF+RE-4711?21MREF+M-99?22CRED+DE98ZZZ09999999999"
    "?23SVWZ+Rechnung 4711?30BYLADEM1001?31DE21500500009876543210?32Stadtwerke Musterstadt Gmb?33H",
    ":61:2612031203C2500,00NMSCNONREF",
    ":86:153?00LOHN GEHALT?20SVWZ+Gehalt 12/2026?31DE75512108001245126199?32Muster AG",
    ":61:2612041204RC10,00NMSCNONREF",
    ":86:159?00STORNO?20SVWZ+Rueckbuchung Gutschrift?32Shop XY",
    ":62F:C261204EUR3485,56", "-",
])

CAMT = """<?xml version="1.0" encoding="UTF-8"?>
<Document xmlns="urn:iso:std:iso:20022:tech:xsd:camt.052.001.08"><BkToCstmrAcctRpt><Rpt>
<Acct><Id><IBAN>DE02120300000000202051</IBAN></Id><Ccy>EUR</Ccy><Svcr><FinInstnId><Nm>Musterbank</Nm></FinInstnId></Svcr></Acct>
<Bal><Tp><CdOrPrtry><Cd>CLBD</Cd></CdOrPrtry></Tp><Amt Ccy="EUR">500.10</Amt><CdtDbtInd>CRDT</CdtDbtInd><Dt><Dt>2026-12-05</Dt></Dt></Bal>
<Ntry><Amt Ccy="EUR">30.00</Amt><CdtDbtInd>DBIT</CdtDbtInd><Sts><Cd>BOOK</Cd></Sts><BookgDt><Dt>2026-12-03</Dt></BookgDt><ValDt><Dt>2026-12-04</Dt></ValDt>
<NtryDtls><TxDtls><Refs><EndToEndId>E-1</EndToEndId><MndtId>M-1</MndtId></Refs>
<RltdPties><Cdtr><Pty><Nm>Sportverein Musterstadt</Nm><Id><PrvtId><Othr><Id>DE11ZZZ00000000009</Id></Othr></PrvtId></Id></Pty></Cdtr><CdtrAcct><Id><IBAN>DE21500500009876543210</IBAN></Id></CdtrAcct></RltdPties>
<RmtInf><Ustrd>Beitrag</Ustrd><Ustrd>2026</Ustrd></RmtInf></TxDtls></NtryDtls><AddtlNtryInf>LASTSCHRIFT</AddtlNtryInf></Ntry>
<Ntry><Amt Ccy="EUR">30.00</Amt><CdtDbtInd>CRDT</CdtDbtInd><Sts><Cd>BOOK</Cd></Sts><BookgDt><Dt>2026-12-04</Dt></BookgDt>
<NtryDtls><TxDtls><Amt Ccy="EUR">10.00</Amt><RltdPties><Dbtr><Nm>A</Nm></Dbtr></RltdPties></TxDtls><TxDtls><Amt Ccy="EUR">20.00</Amt><RltdPties><Dbtr><Nm>B</Nm></Dbtr></RltdPties></TxDtls></NtryDtls></Ntry>
<Ntry><Amt Ccy="EUR">9.99</Amt><CdtDbtInd>DBIT</CdtDbtInd><Sts><Cd>PDNG</Cd></Sts><BookgDt><Dt>2026-12-05</Dt></BookgDt></Ntry>
</Rpt></BkToCstmrAcctRpt></Document>"""
