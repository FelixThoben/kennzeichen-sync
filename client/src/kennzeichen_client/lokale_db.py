"""Lokale Datenbank auf dem Gerät (SQLite, Abschnitt 4.3.1).

Die primäre Kopie der Daten: Die App arbeitet immer mit ihr, auch online.
Sie enthält nur die Sammlungen, in denen der Nutzer Mitglied ist (FA-10).

Vier Tabellen:
- sammlung, eintrag:   aufgebaut wie auf dem Server
- aenderungsprotokoll: noch nicht übertragene Änderungen (Grundlage für Push, FA-13)
- abgleich:            eigene Nutzer-ID und Stand des letzten Abgleichs
"""

import sqlite3
from datetime import datetime
from pathlib import Path

from kennzeichen_client.modell import Sammlung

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
        self.verbindung = sqlite3.connect(pfad)
        # SQLite prüft Fremdschlüssel nur, wenn man es je Verbindung einschaltet.
        self.verbindung.execute("PRAGMA foreign_keys = ON")
        self.verbindung.executescript(SCHEMA)

    def schliessen(self) -> None:
        self.verbindung.close()

    # --- Sammlungen -------------------------------------------------------------

    def sammlung_speichern(self, sammlung: Sammlung) -> None:
        """Legt eine Sammlung an oder aktualisiert sie (z. B. nach einem Pull)."""
        with self.verbindung:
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
        with self.verbindung:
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
