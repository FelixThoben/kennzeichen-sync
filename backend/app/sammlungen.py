"""Fachlogik zu Sammlungen und Mitgliedschaften, unabhängig von HTTP.

Wird von den Endpunkten in app/routen/sammlungen.py aufgerufen und später auch
vom Sync-Endpunkt, wenn eine offline angelegte Sammlung übertragen wird.

Die Funktionen melden Probleme über eigene Fehlerklassen. Welche HTTP-Antwort
daraus wird, entscheidet app/main.py (Exception-Handler).
"""

from uuid import UUID

import psycopg
from pydantic import BaseModel


# --- Datenmodelle --------------------------------------------------------------

class Sammlung(BaseModel):
    id: UUID
    kriterium: str
    bezeichnung: str
    erstellt_von: UUID


class Mitglied(BaseModel):
    id: UUID
    anzeigename: str
    ist_ersteller: bool


# --- Fehler --------------------------------------------------------------------

class NichtGefunden(Exception):
    """Gibt es nicht ODER man ist kein Mitglied.

    Beides wird absichtlich gleich behandelt: Eine fremde Sammlung soll von
    außen nicht von einer nicht existierenden zu unterscheiden sein (FA-03).
    """

    def __init__(self, meldung: str = "Sammlung nicht gefunden"):
        super().__init__(meldung)
        self.meldung = meldung


class KeineBerechtigung(Exception):
    """Mitglied der Sammlung, aber die Aktion ist dem Ersteller vorbehalten."""


class ErstellerKannNichtAustreten(Exception):
    """Der Ersteller kann nur die ganze Sammlung löschen (Entscheidung 21.10.)."""


class IdBereitsVergeben(Exception):
    """Die mitgeschickte ID gehört zu einer Sammlung eines anderen Nutzers."""


# --- Hilfsfunktion -------------------------------------------------------------

def _ist_ersteller(conn: psycopg.Connection, nutzer_id: UUID, sammlung_id: UUID) -> bool:
    """Prüft, ob der Nutzer Mitglied ist, und liefert, ob er der Ersteller ist.

    Ist er kein Mitglied (oder gibt es die Sammlung nicht): NichtGefunden.
    """
    zeile = conn.execute(
        """
        SELECT s.erstellt_von = %(nutzer)s
        FROM sammlung s
        JOIN mitgliedschaft m ON m.sammlung_id = s.id
        WHERE s.id = %(sammlung)s AND m.nutzer_id = %(nutzer)s
        """,
        {"nutzer": nutzer_id, "sammlung": sammlung_id},
    ).fetchone()
    if zeile is None:
        raise NichtGefunden()
    return zeile[0]


# --- Sammlungen ----------------------------------------------------------------

def sammlung_anlegen(
    conn: psycopg.Connection,
    nutzer_id: UUID,
    sammlung_id: UUID,
    kriterium: str,
    bezeichnung: str,
) -> tuple[Sammlung, bool]:
    """Legt eine Sammlung an und macht den Ersteller zum Mitglied (FA-01).

    Idempotent: Wird dieselbe ID vom selben Nutzer erneut geschickt (z. B. weil
    beim ersten Mal die Antwort verloren ging), passiert nichts und die bestehende
    Sammlung wird zurückgegeben. Rückgabe: (Sammlung, neu angelegt ja/nein).
    """
    neu = conn.execute(
        """
        INSERT INTO sammlung (id, kriterium, bezeichnung, erstellt_von)
        VALUES (%s, %s, %s, %s)
        ON CONFLICT (id) DO NOTHING
        RETURNING id
        """,
        (sammlung_id, kriterium, bezeichnung, nutzer_id),
    ).fetchone() is not None

    if not neu:
        # Mit RLS ist eine fremde Sammlung hier unsichtbar (zeile ist None).
        zeile = conn.execute(
            "SELECT erstellt_von FROM sammlung WHERE id = %s", (sammlung_id,)
        ).fetchone()
        if zeile is None or zeile[0] != nutzer_id:
            raise IdBereitsVergeben()

    conn.execute(
        """
        INSERT INTO mitgliedschaft (nutzer_id, sammlung_id)
        VALUES (%s, %s)
        ON CONFLICT DO NOTHING
        """,
        (nutzer_id, sammlung_id),
    )

    zeile = conn.execute(
        "SELECT id, kriterium, bezeichnung, erstellt_von FROM sammlung WHERE id = %s",
        (sammlung_id,),
    ).fetchone()
    sammlung = Sammlung(id=zeile[0], kriterium=zeile[1], bezeichnung=zeile[2], erstellt_von=zeile[3])
    return sammlung, neu


def eigene_sammlungen(conn: psycopg.Connection, nutzer_id: UUID) -> list[Sammlung]:
    """Alle Sammlungen, in denen der Nutzer Mitglied ist (FA-02)."""
    zeilen = conn.execute(
        """
        SELECT s.id, s.kriterium, s.bezeichnung, s.erstellt_von
        FROM sammlung s
        JOIN mitgliedschaft m ON m.sammlung_id = s.id
        WHERE m.nutzer_id = %s
        ORDER BY s.kriterium, s.bezeichnung
        """,
        (nutzer_id,),
    ).fetchall()
    return [
        Sammlung(id=z[0], kriterium=z[1], bezeichnung=z[2], erstellt_von=z[3])
        for z in zeilen
    ]


def sammlung_loeschen(conn: psycopg.Connection, nutzer_id: UUID, sammlung_id: UUID) -> None:
    """Nur der Ersteller. Mitgliedschaften und Einträge verschwinden per CASCADE mit."""
    if not _ist_ersteller(conn, nutzer_id, sammlung_id):
        raise KeineBerechtigung()
    conn.execute("DELETE FROM sammlung WHERE id = %s", (sammlung_id,))


# --- Mitgliedschaften ----------------------------------------------------------

def mitglieder(conn: psycopg.Connection, nutzer_id: UUID, sammlung_id: UUID) -> list[Mitglied]:
    """Mitglieder einer Sammlung. Nur für Mitglieder sichtbar."""
    _ist_ersteller(conn, nutzer_id, sammlung_id)
    zeilen = conn.execute(
        """
        SELECT n.id, n.anzeigename, n.id = s.erstellt_von
        FROM mitgliedschaft m
        JOIN nutzer n   ON n.id = m.nutzer_id
        JOIN sammlung s ON s.id = m.sammlung_id
        WHERE m.sammlung_id = %s
        ORDER BY n.anzeigename, n.id
        """,
        (sammlung_id,),
    ).fetchall()
    return [Mitglied(id=z[0], anzeigename=z[1], ist_ersteller=z[2]) for z in zeilen]


def einladen(
    conn: psycopg.Connection, nutzer_id: UUID, sammlung_id: UUID, eingeladen_id: UUID
) -> None:
    """Jedes Mitglied darf einladen; der Eingeladene ist sofort Mitglied (FA-04).

    Ist er es schon, passiert nichts. Gibt es die Nutzer-ID nicht, schlägt der
    Fremdschlüssel an -> NichtGefunden.
    """
    _ist_ersteller(conn, nutzer_id, sammlung_id)
    try:
        conn.execute(
            """
            INSERT INTO mitgliedschaft (nutzer_id, sammlung_id)
            VALUES (%s, %s)
            ON CONFLICT DO NOTHING
            """,
            (eingeladen_id, sammlung_id),
        )
    except psycopg.errors.ForeignKeyViolation:
        raise NichtGefunden("Nutzer nicht gefunden")


def mitgliedschaft_beenden(
    conn: psycopg.Connection, nutzer_id: UUID, sammlung_id: UUID, ziel_id: UUID
) -> None:
    """Austritt (ziel_id = eigene ID) oder Entfernen eines anderen (FA-05).

    - Austritt: jedes Mitglied außer dem Ersteller.
    - Entfernen: nur der Ersteller.
    Die Einträge der Person bleiben erhalten (erfasst_von zeigt auf den Nutzer,
    nicht auf die Mitgliedschaft).
    """
    ist_ersteller = _ist_ersteller(conn, nutzer_id, sammlung_id)
    if ziel_id == nutzer_id:
        if ist_ersteller:
            raise ErstellerKannNichtAustreten()
    elif not ist_ersteller:
        raise KeineBerechtigung()

    geloescht = conn.execute(
        "DELETE FROM mitgliedschaft WHERE sammlung_id = %s AND nutzer_id = %s",
        (sammlung_id, ziel_id),
    ).rowcount
    if geloescht == 0:
        raise NichtGefunden("Mitglied nicht gefunden")
