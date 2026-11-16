"""Datenmodelle des Clients.

dataclasses statt pydantic, weil pydantic unter iOS nicht verfügbar ist.
Kennungen sind Texte (UUIDs als Zeichenkette), Zeitpunkte timezone-aware datetimes.
Alle Klassen sind unveränderlich (frozen): Jede Änderung erzeugt ein neues Objekt.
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
class Mitglied:
    """Ein Mitglied einer Sammlung, für die Anzeige "erfasst von Anna"."""

    id: str
    anzeigename: str
    ist_ersteller: bool = False


@dataclass(frozen=True)
class Erfassung:
    """Wer hat das Kennzeichen wann gesehen. Die Kennung vergibt das Gerät."""

    id: str
    erfasst_am: datetime
    erfasst_von: str
    entfernt: bool = False


@dataclass(frozen=True)
class Eintrag:
    """Ein Kennzeichen in einer Sammlung mit allen seinen Erfassungen (wie auf dem Server).

    Die Erfassungen sind nach Kennung sortiert, damit zwei Einträge mit denselben
    Erfassungen auch als gleich gelten, egal in welcher Reihenfolge sie entstanden.
    """

    sammlung_id: str
    kennzeichen: str
    erfassungen: tuple[Erfassung, ...] = ()

    @property
    def gueltige(self) -> tuple[Erfassung, ...]:
        return tuple(e for e in self.erfassungen if not e.entfernt)

    @property
    def sichtbar(self) -> bool:
        """Sichtbar, solange mindestens eine Erfassung nicht entfernt ist."""
        return bool(self.gueltige)

    @property
    def angezeigt(self) -> Erfassung | None:
        """Die früheste nicht entfernte Erfassung (FA-11).

        Bei gleichem Zeitpunkt entscheiden Nutzer-ID und Kennung, wie auf dem Server.
        """
        return min(self.gueltige, key=lambda e: (e.erfasst_am, e.erfasst_von, e.id), default=None)

    def gueltig_erfasst_von(self, nutzer_id: str) -> bool:
        """Hat dieser Nutzer hier eine nicht entfernte Erfassung?"""
        return any(e.erfasst_von == nutzer_id for e in self.gueltige)


@dataclass(frozen=True)
class Operation:
    """Eine Zeile im Änderungsprotokoll: eine lokale Aktion, die noch zum Server muss.

    art ist "sammlung_anlegen", "erfassen" oder "loeschen".
    - sammlung_anlegen: kriterium und bezeichnung sind gesetzt.
    - erfassen: kennzeichen ist gesetzt; op_id ist zugleich die Kennung der Erfassung.
    - loeschen: kennzeichen und erfassungen (die Kennungen, die das Gerät kannte).
    """

    op_id: str
    art: str
    sammlung_id: str
    zeitpunkt: datetime
    kennzeichen: str | None = None
    kriterium: str | None = None
    bezeichnung: str | None = None
    erfassungen: tuple[str, ...] | None = None
