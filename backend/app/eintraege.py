"""Einträge: Erfassungen hinzufügen und entfernen, Zustand lesen.

Ein Eintrag besteht aus einer Menge von Erfassungen, jede mit eigener Kennung
(Migration 0007). Die Regeln stehen in den Datenbankfunktionen
erfassung_hinzufuegen und erfassungen_entfernen; diese Datei ist nur eine dünne
Hülle, die der Sync-Endpunkt aufruft.
"""

from datetime import datetime
from itertools import groupby
from uuid import UUID

import psycopg
from pydantic import BaseModel


class Erfassung(BaseModel):
    """Eine Erfassung: wer hat das Kennzeichen wann gesehen."""

    id: UUID
    erfasst_am: datetime
    erfasst_von: UUID
    entfernt: bool


class Eintrag(BaseModel):
    """Ein Kennzeichen in einer Sammlung mit allen seinen Erfassungen."""

    sammlung_id: UUID
    kennzeichen: str
    geaendert_am: datetime
    erfassungen: list[Erfassung]

    @property
    def gueltige(self) -> list[Erfassung]:
        return [e for e in self.erfassungen if not e.entfernt]

    @property
    def sichtbar(self) -> bool:
        """Sichtbar, solange mindestens eine Erfassung nicht entfernt ist."""
        return bool(self.gueltige)

    @property
    def angezeigt(self) -> Erfassung | None:
        """Die früheste nicht entfernte Erfassung (FA-11).

        Bei gleichem Zeitpunkt entscheiden Nutzer-ID und Kennung, damit auf jedem
        Gerät dieselbe Erfassung angezeigt wird.
        """
        return min(
            self.gueltige,
            key=lambda e: (e.erfasst_am, str(e.erfasst_von), str(e.id)),
            default=None,
        )


# Spalten für gruppieren(): erst der Eintrag, dann je Zeile eine Erfassung.
SPALTEN = """e.sammlung_id, e.kennzeichen, e.geaendert_am,
             f.id, f.erfasst_am, f.erfasst_von, f.entfernt_am IS NOT NULL"""


def gruppieren(zeilen) -> list[Eintrag]:
    """Zeilen aus eintrag JOIN erfassung (nach Eintrag sortiert) zu Einträgen bündeln."""
    eintraege = []
    for (sammlung_id, kennzeichen, geaendert_am), gruppe in groupby(zeilen, key=lambda z: z[:3]):
        eintraege.append(Eintrag(
            sammlung_id=sammlung_id,
            kennzeichen=kennzeichen,
            geaendert_am=geaendert_am,
            erfassungen=[
                Erfassung(id=z[3], erfasst_am=z[4], erfasst_von=z[5], entfernt=z[6])
                for z in gruppe
            ],
        ))
    return eintraege


def erfassen(
    conn: psycopg.Connection, erfassung_id: UUID, sammlung_id: UUID, kennzeichen: str, zeitpunkt: datetime
) -> None:
    """Erfassung hinzufügen. Urheber ist immer der Nutzer aus dem Nutzerkontext."""
    conn.execute(
        "SELECT erfassung_hinzufuegen(%s, %s, %s, %s)",
        (erfassung_id, sammlung_id, kennzeichen, zeitpunkt),
    )


def entfernen(conn: psycopg.Connection, sammlung_id: UUID, kennzeichen: str, erfassung_ids: list[UUID]) -> None:
    """Die genannten Erfassungen entfernen, also die, die das löschende Gerät kannte."""
    conn.execute(
        "SELECT erfassungen_entfernen(%s, %s, %s::uuid[])",
        (sammlung_id, kennzeichen, list(erfassung_ids)),
    )


def lesen(conn: psycopg.Connection, sammlung_id: UUID, kennzeichen: str) -> Eintrag | None:
    """Einen Eintrag mit allen Erfassungen lesen (None, wenn es ihn nicht gibt)."""
    zeilen = conn.execute(
        f"""
        SELECT {SPALTEN}
        FROM eintrag e JOIN erfassung f
             ON f.sammlung_id = e.sammlung_id AND f.kennzeichen = e.kennzeichen
        WHERE e.sammlung_id = %s AND e.kennzeichen = %s
        ORDER BY f.erfasst_am, f.id
        """,
        (sammlung_id, kennzeichen),
    ).fetchall()
    eintraege = gruppieren(zeilen)
    return eintraege[0] if eintraege else None
