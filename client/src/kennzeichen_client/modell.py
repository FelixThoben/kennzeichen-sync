"""Datenmodelle des Clients.

dataclasses statt pydantic, weil pydantic unter iOS nicht verfügbar ist.
Kennungen sind Texte (UUIDs als Zeichenkette), Zeitpunkte timezone-aware datetimes.
"""

from dataclasses import dataclass
from datetime import datetime


@dataclass(frozen=True)
class Sammlung:
    id: str
    kriterium: str
    bezeichnung: str
    erstellt_von: str


@dataclass(frozen=True)
class Eintrag:
    """Zustand eines Eintrags, aufgebaut wie auf dem Server."""

    sammlung_id: str
    kennzeichen: str
    erfasst_am: datetime | None
    erfasst_von: str | None
    zuletzt_erfasst_am: datetime | None
    zuletzt_erfasst_von: str | None
    geloescht_am: datetime | None

    @property
    def sichtbar(self) -> bool:
        """Sichtbar, wenn erfasst und die letzte Erfassung nicht vor der Löschung liegt."""
        if self.zuletzt_erfasst_am is None:
            return False
        return self.geloescht_am is None or self.zuletzt_erfasst_am >= self.geloescht_am

    @property
    def angezeigt(self) -> tuple[datetime, str] | None:
        """Angezeigter Zeitpunkt und Person: die erste Erfassung (FA-11), nach
        einer Löschung mit erneuter Erfassung die letzte."""
        if not self.sichtbar:
            return None
        if self.geloescht_am is None or self.erfasst_am > self.geloescht_am:
            return self.erfasst_am, self.erfasst_von
        return self.zuletzt_erfasst_am, self.zuletzt_erfasst_von


@dataclass(frozen=True)
class Operation:
    """Eine Zeile im Änderungsprotokoll: eine lokale Aktion, die noch zum Server muss.

    art ist "sammlung_anlegen", "erfassen" oder "loeschen". Je nach Art sind
    kennzeichen bzw. kriterium und bezeichnung gesetzt.
    """

    op_id: str
    art: str
    sammlung_id: str
    zeitpunkt: datetime
    kennzeichen: str | None = None
    kriterium: str | None = None
    bezeichnung: str | None = None
