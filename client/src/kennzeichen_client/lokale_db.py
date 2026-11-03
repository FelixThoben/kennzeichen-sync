"""Lokale Datenbank auf dem Gerät (SQLite, Abschnitt 4.3.1).

Die primäre Kopie der Daten: Die App arbeitet immer mit ihr, auch online.
Sie enthält nur die Sammlungen, in denen der Nutzer Mitglied ist (FA-10).

Vier Tabellen:
- sammlung, eintrag:   aufgebaut wie auf dem Server
- aenderungsprotokoll: noch nicht übertragene Änderungen (Grundlage für Push, FA-13)
- abgleich:            eigene Nutzer-ID und Stand des letzten Abgleichs
"""

import sqlite3
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import datetime
from pathlib import Path

from kennzeichen_client.modell import Eintrag, Operation, Sammlung

SCHEMA = """
CREATE TABLE IF NOT EXISTS sammlung (
    id           TEXT PRIMARY KEY,
    kriterium    TEXT NOT NULL CHECK (length(kriterium) BETWEEN 1 AND 2),
    bezeichnung  TEXT NOT NULL,
    erstellt_von TEXT NOT NULL
);

-- Gleicher Aufbau wie auf dem Server: Schlüssel aus Sammlung und Kennzeichen,
-- erste und letzte Erfassung, Löschmarker. Zeitpunkte als ISO-Text in UTC.
CREATE TABLE IF NOT EXISTS eintrag (
    sammlung_id         TEXT NOT NULL REFERENCES sammlung (id) ON DELETE CASCADE,
    kennzeichen         TEXT NOT NULL,
    erfasst_am          TEXT,
    erfasst_von         TEXT,
    zuletzt_erfasst_am  TEXT,
    zuletzt_erfasst_von TEXT,
    geloescht_am        TEXT,
    PRIMARY KEY (sammlung_id, kennzeichen)
);

-- Änderungsprotokoll: jede lokale Aktion, bis der Server sie angenommen hat.
-- lfd hält die Reihenfolge fest, in der die Aktionen geschehen sind.
CREATE TABLE IF NOT EXISTS aenderungsprotokoll (
    lfd         INTEGER PRIMARY KEY AUTOINCREMENT,
    op_id       TEXT NOT NULL UNIQUE,
    art         TEXT NOT NULL CHECK (art IN ('sammlung_anlegen', 'erfassen', 'loeschen')),
    sammlung_id TEXT NOT NULL,
    kennzeichen TEXT,          -- bei erfassen und loeschen
    kriterium   TEXT,          -- bei sammlung_anlegen
    bezeichnung TEXT,          -- bei sammlung_anlegen
    zeitpunkt   TEXT NOT NULL  -- Gerätezeit der Aktion
);

-- Genau eine Zeile: wer ist auf diesem Gerät angemeldet, wie weit ist der Abgleich.
CREATE TABLE IF NOT EXISTS abgleich (
    id        INTEGER PRIMARY KEY CHECK (id = 1),
    nutzer_id TEXT,
    stand     TEXT
);
INSERT OR IGNORE INTO abgleich (id) VALUES (1);
"""


def zeit_zu_text(zeitpunkt: datetime | None) -> str | None:
    """datetime -> ISO-Text. SQLite kennt keinen eigenen Datumstyp."""
    return None if zeitpunkt is None else zeitpunkt.isoformat()


def text_zu_zeit(text: str | None) -> datetime | None:
    return None if text is None else datetime.fromisoformat(text)


class LokaleDatenbank:
    """Zugriff auf die lokale SQLite-Datei eines Geräts."""

    def __init__(self, pfad: str | Path):
        # autocommit=True: Jeder einzelne Befehl wird sofort gespeichert, außer
        # er läuft innerhalb von transaktion(). So entscheidet der Aufrufer, was
        # zusammengehört.
        self.verbindung = sqlite3.connect(pfad, autocommit=True)
        self._in_transaktion = False
        # SQLite prüft Fremdschlüssel nur, wenn man es je Verbindung einschaltet.
        self.verbindung.execute("PRAGMA foreign_keys = ON")
        self.verbindung.executescript(SCHEMA)

    def schliessen(self) -> None:
        self.verbindung.close()

    @contextmanager
    def transaktion(self) -> Iterator[None]:
        """Alles innerhalb des with-Blocks wird gemeinsam gespeichert oder gar nicht.

        Verschachtelt aufgerufen gilt nur der äußerste Block, damit z. B. erfassen()
        mehrere Schreibvorgänge zu einer Einheit zusammenfassen kann.
        """
        if self._in_transaktion:
            yield
            return
        self._in_transaktion = True
        self.verbindung.execute("BEGIN")
        try:
            yield
        except BaseException:
            self.verbindung.execute("ROLLBACK")
            raise
        else:
            self.verbindung.execute("COMMIT")
        finally:
            self._in_transaktion = False

    # --- Angemeldeter Nutzer -----------------------------------------------------

    def nutzer_id(self) -> str | None:
        return self.verbindung.execute("SELECT nutzer_id FROM abgleich WHERE id = 1").fetchone()[0]

    def nutzer_setzen(self, nutzer_id: str) -> None:
        self.verbindung.execute("UPDATE abgleich SET nutzer_id = ? WHERE id = 1", (nutzer_id,))

    # --- Sammlungen -------------------------------------------------------------

    def sammlung_speichern(self, sammlung: Sammlung) -> None:
        """Legt eine Sammlung an oder aktualisiert sie (z. B. nach einem Pull)."""
        with self.transaktion():
            self.verbindung.execute(
                """
                INSERT INTO sammlung (id, kriterium, bezeichnung, erstellt_von)
                VALUES (?, ?, ?, ?)
                ON CONFLICT (id) DO UPDATE SET
                    kriterium = excluded.kriterium,
                    bezeichnung = excluded.bezeichnung,
                    erstellt_von = excluded.erstellt_von
                """,
                (sammlung.id, sammlung.kriterium, sammlung.bezeichnung, sammlung.erstellt_von),
            )

    def sammlung_entfernen(self, sammlung_id: str) -> None:
        """Entfernt eine Sammlung samt Einträgen vom Gerät (z. B. nach Austritt, NFA-03)."""
        with self.transaktion():
            self.verbindung.execute("DELETE FROM sammlung WHERE id = ?", (sammlung_id,))

    def sammlungen(self) -> list[Sammlung]:
        zeilen = self.verbindung.execute(
            "SELECT id, kriterium, bezeichnung, erstellt_von FROM sammlung ORDER BY kriterium, bezeichnung"
        ).fetchall()
        return [Sammlung(*z) for z in zeilen]

    def passende_sammlungen(self, kriterium: str) -> list[Sammlung]:
        """Alle eigenen Sammlungen mit diesem Kriterium. Da das Gerät nur eigene
        Sammlungen kennt, kann hier nie eine fremde auftauchen (FA-03)."""
        zeilen = self.verbindung.execute(
            "SELECT id, kriterium, bezeichnung, erstellt_von FROM sammlung WHERE kriterium = ? ORDER BY bezeichnung",
            (kriterium,),
        ).fetchall()
        return [Sammlung(*z) for z in zeilen]

    # --- Einträge ---------------------------------------------------------------

    _EINTRAG_SPALTEN = (
        "sammlung_id, kennzeichen, erfasst_am, erfasst_von, "
        "zuletzt_erfasst_am, zuletzt_erfasst_von, geloescht_am"
    )

    @staticmethod
    def _zu_eintrag(zeile: tuple) -> Eintrag:
        s_id, kz, ea, ev, za, zv, ga = zeile
        return Eintrag(s_id, kz, text_zu_zeit(ea), ev, text_zu_zeit(za), zv, text_zu_zeit(ga))

    def eintrag_lesen(self, sammlung_id: str, kennzeichen: str) -> Eintrag | None:
        """Ein Eintrag, auch wenn er gerade gelöscht (unsichtbar) ist."""
        zeile = self.verbindung.execute(
            f"SELECT {self._EINTRAG_SPALTEN} FROM eintrag WHERE sammlung_id = ? AND kennzeichen = ?",
            (sammlung_id, kennzeichen),
        ).fetchone()
        return None if zeile is None else self._zu_eintrag(zeile)

    def eintrag_schreiben(self, e: Eintrag) -> None:
        """Speichert den vollständigen Zustand eines Eintrags (neu oder überschreibend)."""
        self.verbindung.execute(
            f"""
            INSERT INTO eintrag ({self._EINTRAG_SPALTEN}) VALUES (?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT (sammlung_id, kennzeichen) DO UPDATE SET
                erfasst_am = excluded.erfasst_am,
                erfasst_von = excluded.erfasst_von,
                zuletzt_erfasst_am = excluded.zuletzt_erfasst_am,
                zuletzt_erfasst_von = excluded.zuletzt_erfasst_von,
                geloescht_am = excluded.geloescht_am
            """,
            (e.sammlung_id, e.kennzeichen, zeit_zu_text(e.erfasst_am), e.erfasst_von,
             zeit_zu_text(e.zuletzt_erfasst_am), e.zuletzt_erfasst_von, zeit_zu_text(e.geloescht_am)),
        )

    def eintraege(self, sammlung_id: str) -> list[Eintrag]:
        """Die sichtbaren Einträge einer Sammlung, nach Kennzeichen sortiert (für die Liste)."""
        zeilen = self.verbindung.execute(
            f"SELECT {self._EINTRAG_SPALTEN} FROM eintrag WHERE sammlung_id = ? ORDER BY kennzeichen",
            (sammlung_id,),
        ).fetchall()
        return [e for e in map(self._zu_eintrag, zeilen) if e.sichtbar]

    # --- Änderungsprotokoll -----------------------------------------------------

    def protokoll_anhaengen(self, op: Operation) -> None:
        self.verbindung.execute(
            """
            INSERT INTO aenderungsprotokoll
                (op_id, art, sammlung_id, kennzeichen, kriterium, bezeichnung, zeitpunkt)
            VALUES (?, ?, ?, ?, ?, ?, ?)
            """,
            (op.op_id, op.art, op.sammlung_id, op.kennzeichen, op.kriterium,
             op.bezeichnung, zeit_zu_text(op.zeitpunkt)),
        )

    def ausstehende_operationen(self) -> list[Operation]:
        """Alle noch nicht übertragenen Aktionen in der Reihenfolge, in der sie geschahen."""
        zeilen = self.verbindung.execute(
            """
            SELECT op_id, art, sammlung_id, zeitpunkt, kennzeichen, kriterium, bezeichnung
            FROM aenderungsprotokoll ORDER BY lfd
            """
        ).fetchall()
        return [
            Operation(op_id, art, s_id, text_zu_zeit(zeit), kz, krit, bez)
            for op_id, art, s_id, zeit, kz, krit, bez in zeilen
        ]

    def anzahl_ausstehend(self) -> int:
        """Zahl der noch nicht übertragenen Änderungen (Anzeige nach FA-13)."""
        return self.verbindung.execute("SELECT count(*) FROM aenderungsprotokoll").fetchone()[0]
