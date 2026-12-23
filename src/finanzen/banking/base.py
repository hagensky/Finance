"""Schnittstelle zwischen Bank-Connector, Ablaufsteuerung und Oberfläche."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import date
from typing import Protocol

from ..importers.base import ParsedStatement


class BankError(Exception):
    """Fehler mit einer für die Oberfläche bestimmten Meldung."""

    def __init__(self, message: str, forget_pin: bool = False) -> None:
        super().__init__(message)
        self.forget_pin = forget_pin


class SyncCancelled(Exception):
    """Vom Benutzer abgebrochen oder Zeit abgelaufen."""


@dataclass
class Choice:
    id: str
    label: str


@dataclass
class Challenge:
    text: str
    image_data_uri: str | None = None


class Interaction(Protocol):
    """Rückfragen an den Benutzer während eines laufenden Abrufs."""

    def progress(self, message: str) -> None: ...

    def choose(self, title: str, options: list[Choice]) -> str: ...

    def enter_tan(self, challenge: Challenge) -> str: ...

    def await_app_approval(
        self, challenge: Challenge, is_approved: Callable[[], bool], first_wait: float, next_wait: float,
        automatic: bool,
    ) -> None:
        """Wartet auf die Freigabe in der Banking-App und fragt den Status über is_approved ab."""
        ...


@dataclass
class ConnectionSettings:
    bank_code: str
    url: str
    login_name: str
    pin: str
    customer_id: str = ""
    product_id: str = ""
    tan_mechanism: str | None = None
    tan_medium: str | None = None
    client_state: bytes | None = None


@dataclass
class FetchedAccount:
    ref: str  # stabiler Bezug zum Bankkonto innerhalb der Verbindung
    statement: ParsedStatement
    error: str | None = None
    unsupported: bool = False  # Fehler, an dem auch ein späterer Abruf nichts ändert


@dataclass
class FetchResult:
    accounts: list[FetchedAccount] = field(default_factory=list)
    client_state: bytes | None = None
    tan_mechanism: str | None = None
    tan_medium: str | None = None


class BankConnector(Protocol):
    diagnostics: dict

    def fetch(self, interaction: Interaction, since: date) -> FetchResult: ...
