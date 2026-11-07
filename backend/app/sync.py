"""Abgleich zwischen Gerät und Server (Abschnitt 4.3.2).

Push: Das Gerät schickt seine Operationen; jede wird einzeln angenommen oder
      abgelehnt. Doppelt geschickte Operationen ändern nichts.
      - erfassen: Die op_id ist zugleich die Kennung der Erfassung. Je Nutzer
        und Eintrag gilt höchstens eine Erfassung.
      - loeschen: nennt die Kennungen der Erfassungen, die das Gerät kannte.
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
    erfassungen: list[UUID] | None = None  # nur bei loeschen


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

    if op.art == "erfassen":
        if grenze is not None and op.zeitpunkt < grenze:
            # Wurde diese Erfassung schon entfernt und aufgeräumt, ließe sie sich
            # beim erneuten Senden nicht mehr als entfernt erkennen.
            raise ZuAlt()
        eintraege.erfassen(conn, UUID(op.op_id), op.sammlung_id, op.kennzeichen, op.zeitpunkt)
    elif op.art == "loeschen":
        # Auch eine alte Löschung ist unschädlich: Sie entfernt nur die genannten
        # Erfassungen, sofern es sie noch gibt.
        if op.kennzeichen is None or op.erfassungen is None:
            raise ValueError("Kennzeichen und Erfassungen fehlen")
        eintraege.entfernen(conn, op.sammlung_id, op.kennzeichen, op.erfassungen)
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
        except psycopg.errors.UniqueViolation as fehler:
            if fehler.diag.constraint_name == "erfassung_einmal_je_nutzer":
                # Der Nutzer hat das Kennzeichen hier schon erfasst, etwa auf einem
                # zweiten Gerät. Das Gerät verwirft seine lokale Erfassung.
                ergebnisse.append(Ergebnis(op.op_id, "abgelehnt", "schon_erfasst"))
            else:
                ergebnisse.append(Ergebnis(op.op_id, "abgelehnt", "id_vergeben"))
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

    # Geliefert werden die Einträge mit ALLEN Erfassungen, auch den entfernten:
    # Nur so erfährt ein Gerät, dass eine ihm bekannte Erfassung entfernt wurde.
    zeilen = conn.execute(
        f"""
        SELECT {eintraege.SPALTEN}
        FROM eintrag e JOIN erfassung f
             ON f.sammlung_id = e.sammlung_id AND f.kennzeichen = e.kennzeichen
        WHERE %(alles)s
           OR e.geaendert_am > %(ab)s
           OR NOT (e.sammlung_id = ANY (%(bekannte)s::uuid[]))
        ORDER BY e.sammlung_id, e.kennzeichen, f.erfasst_am, f.id
        """,
        {
            "alles": vollstaendig,
            "ab": None if vollstaendig else seit - UEBERLAPPUNG,
            "bekannte": bekannte,
        },
    ).fetchall()
    return PullErgebnis(
        stand=stand,
        vollstaendig=vollstaendig,
        sammlungen=eigene_sammlungen(conn, nutzer_id),
        eintraege=eintraege.gruppieren(zeilen),
    )
