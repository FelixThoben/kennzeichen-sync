"""Abgleich zwischen Gerät und Server (Abschnitt 4.3.2).

Push: Das Gerät schickt seine Operationen; jede wird einzeln angenommen oder
      abgelehnt. Doppelt geschickte Operationen ändern nichts.
Pull: Das Gerät bekommt seine Sammlungen und die geänderten Einträge seit
      seinem letzten Stand. Welche Sammlungen das sind, entscheidet RLS.
"""

from dataclasses import dataclass
from datetime import datetime, timedelta
from uuid import UUID

import psycopg

from app import eintraege
from app.eintraege import Eintrag
from app.sammlungen import IdBereitsVergeben, Sammlung, eigene_sammlungen, sammlung_anlegen

# Eine Transaktion, die früher begonnen hat, kann später abschließen als eine
# jüngere. Der Pull liefert deshalb alles ab kurz vor dem Stand X. Doppelt
# gelieferte Einträge schaden nicht.
UEBERLAPPUNG = timedelta(seconds=60)


@dataclass
class OperationIn:
    """Eine Operation, wie das Gerät sie schickt."""

    op_id: str
    art: str  # "sammlung_anlegen", "erfassen" oder "loeschen"
    sammlung_id: UUID
    zeitpunkt: datetime
    kennzeichen: str | None = None
    kriterium: str | None = None
    bezeichnung: str | None = None


class ZuAlt(Exception):
    """Die Operation liegt vor der Löschgrenze."""


@dataclass
class Ergebnis:
    op_id: str
    status: str  # "angenommen" oder "abgelehnt"
    grund: str | None = None


def loeschgrenze(conn: psycopg.Connection) -> datetime | None:
    """Bis wann Löschmarker entfernt wurden; None, wenn noch nie aufgeräumt wurde."""
    return conn.execute("SELECT grenze FROM loeschgrenze WHERE id = 1").fetchone()[0]


def _eine_operation(conn: psycopg.Connection, nutzer_id: UUID, op: OperationIn, grenze: datetime | None) -> None:
    """Wendet eine Operation an. Probleme melden sich als Ausnahme."""
    if op.art == "sammlung_anlegen":
        sammlung_anlegen(conn, nutzer_id, op.sammlung_id, op.kriterium, op.bezeichnung)
        return

    if grenze is not None and op.zeitpunkt < grenze:
        # Ob der Eintrag inzwischen gelöscht wurde, lässt sich nicht mehr feststellen.
        raise ZuAlt()
    if op.art == "erfassen":
        eintraege.erfassen(conn, op.sammlung_id, op.kennzeichen, op.zeitpunkt)
    elif op.art == "loeschen":
        eintraege.loeschen(conn, op.sammlung_id, op.kennzeichen, op.zeitpunkt)
    else:
        raise ValueError("Unbekannte Art")


def push(conn: psycopg.Connection, nutzer_id: UUID, operationen: list[OperationIn]) -> list[Ergebnis]:
    """Wendet die Operationen in der gegebenen Reihenfolge an.

    Jede Operation läuft in einem eigenen Savepoint: Scheitert sie, wird nur
    sie zurückgenommen, die übrigen bleiben bestehen.
    """
    grenze = loeschgrenze(conn)
    ergebnisse = []
    for op in operationen:
        try:
            with conn.transaction():  # innerhalb einer Transaktion = Savepoint
                _eine_operation(conn, nutzer_id, op, grenze)
        except ZuAlt:
            ergebnisse.append(Ergebnis(op.op_id, "abgelehnt", "zu_alt"))
        except IdBereitsVergeben:
            ergebnisse.append(Ergebnis(op.op_id, "abgelehnt", "id_vergeben"))
        except psycopg.errors.InsufficientPrivilege:
            # Kein Mitglied (mehr) oder Sammlung gelöscht: RLS lehnt ab.
            ergebnisse.append(Ergebnis(op.op_id, "abgelehnt", "kein_zugriff"))
        except (psycopg.errors.CheckViolation, psycopg.errors.NotNullViolation, ValueError):
            # Kennzeichen passt nicht, falsche Schreibweise, fehlende Angaben ...
            ergebnisse.append(Ergebnis(op.op_id, "abgelehnt", "ungueltig"))
        else:
            ergebnisse.append(Ergebnis(op.op_id, "angenommen"))
    return ergebnisse


@dataclass
class PullErgebnis:
    stand: datetime
    vollstaendig: bool
    sammlungen: list[Sammlung]
    eintraege: list[Eintrag]


def pull(
    conn: psycopg.Connection, nutzer_id: UUID, seit: datetime | None, bekannte: list[UUID]
) -> PullErgebnis:
    """Liefert die eigenen Sammlungen und die geänderten Einträge.

    - Die Sammlungen kommen immer vollständig. So erkennt das Gerät auch,
      aus welchen es entfernt wurde und welche neu hinzugekommen sind.
    - Einträge: alle seit kurz vor dem Stand X geänderten. Für Sammlungen, die das
      Gerät noch nicht kennt (z. B. gerade eingeladen), alle Einträge.
    - Ist seit leer oder liegt vor der Löschgrenze, kommt alles (vollstaendig=True);
      das Gerät ersetzt dann seine lokalen Daten.
    """
    stand = conn.execute("SELECT now()").fetchone()[0]  # Serverzeit, Beginn der Transaktion
    grenze = loeschgrenze(conn)
    vollstaendig = seit is None or (grenze is not None and seit < grenze)

    zeilen = conn.execute(
        """
        SELECT sammlung_id, kennzeichen, erfasst_am, erfasst_von,
               zuletzt_erfasst_am, zuletzt_erfasst_von, geloescht_am, geaendert_am
        FROM eintrag
        WHERE %(alles)s
           OR geaendert_am > %(ab)s
           OR NOT (sammlung_id = ANY (%(bekannte)s::uuid[]))
        ORDER BY sammlung_id, kennzeichen
        """,
        {
            "alles": vollstaendig,
            "ab": None if vollstaendig else seit - UEBERLAPPUNG,
            "bekannte": bekannte,
        },
    ).fetchall()
    felder = ["sammlung_id", "kennzeichen", "erfasst_am", "erfasst_von",
              "zuletzt_erfasst_am", "zuletzt_erfasst_von", "geloescht_am", "geaendert_am"]
    return PullErgebnis(
        stand=stand,
        vollstaendig=vollstaendig,
        sammlungen=eigene_sammlungen(conn, nutzer_id),
        eintraege=[Eintrag(**dict(zip(felder, z))) for z in zeilen],
    )
