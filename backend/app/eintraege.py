"""Einträge: Operationen anwenden und den aktuellen Zustand lesen.

Die Regeln für das Zusammenführen stehen in der Datenbankfunktion
eintrag_anwenden (Migration 0004). Diese Datei ist nur eine dünne Hülle,
die der Sync-Endpunkt (Woche 7) aufruft.
"""

from datetime import datetime
from uuid import UUID

import psycopg
from pydantic import BaseModel


class Eintrag(BaseModel):
    """Zustand eines Eintrags, wie er in der Datenbank steht."""

    sammlung_id: UUID
    kennzeichen: str
    erfasst_am: datetime | None
    erfasst_von: UUID | None
    zuletzt_erfasst_am: datetime | None
    zuletzt_erfasst_von: UUID | None
    geloescht_am: datetime | None
    geaendert_am: datetime

    @property
    def sichtbar(self) -> bool:
        """Sichtbar, wenn erfasst und die letzte Erfassung nicht vor der Löschung liegt.

        Bei Gleichstand gewinnt das Erfassen.
        """
        if self.zuletzt_erfasst_am is None:
            return False
        return self.geloescht_am is None or self.zuletzt_erfasst_am >= self.geloescht_am

    @property
    def angezeigt(self) -> tuple[datetime, UUID] | None:
        """Welcher Zeitpunkt und welche Person in der App angezeigt werden.

        Normalerweise die erste Erfassung (FA-11). Liegt eine Löschung dazwischen,
        ist die erste Erfassung durch sie überholt; dann gilt die letzte.
        """
        if not self.sichtbar:
            return None
        if self.geloescht_am is None or self.erfasst_am > self.geloescht_am:
            return self.erfasst_am, self.erfasst_von
        return self.zuletzt_erfasst_am, self.zuletzt_erfasst_von


def erfassen(conn: psycopg.Connection, sammlung_id: UUID, kennzeichen: str, zeitpunkt: datetime) -> None:
    """Erfassung anwenden. Urheber ist immer der Nutzer aus dem Nutzerkontext."""
    conn.execute(
        "SELECT eintrag_anwenden(%s, %s, 'erfassen', %s)",
        (sammlung_id, kennzeichen, zeitpunkt),
    )


def loeschen(conn: psycopg.Connection, sammlung_id: UUID, kennzeichen: str, zeitpunkt: datetime) -> None:
    """Löschung anwenden (setzt bzw. verschiebt den Löschmarker)."""
    conn.execute(
        "SELECT eintrag_anwenden(%s, %s, 'loeschen', %s)",
        (sammlung_id, kennzeichen, zeitpunkt),
    )


def lesen(conn: psycopg.Connection, sammlung_id: UUID, kennzeichen: str) -> Eintrag | None:
    """Aktuellen Zustand eines Eintrags lesen (None, wenn es ihn nicht gibt oder er unsichtbar ist)."""
    zeile = conn.execute(
        """
        SELECT sammlung_id, kennzeichen, erfasst_am, erfasst_von,
               zuletzt_erfasst_am, zuletzt_erfasst_von, geloescht_am, geaendert_am
        FROM eintrag
        WHERE sammlung_id = %s AND kennzeichen = %s
        """,
        (sammlung_id, kennzeichen),
    ).fetchone()
    if zeile is None:
        return None
    felder = ["sammlung_id", "kennzeichen", "erfasst_am", "erfasst_von",
              "zuletzt_erfasst_am", "zuletzt_erfasst_von", "geloescht_am", "geaendert_am"]
    return Eintrag(**dict(zip(felder, zeile)))
