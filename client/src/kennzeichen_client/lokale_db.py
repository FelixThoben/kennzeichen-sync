"""Lokale Datenbank auf dem Gerät (SQLite, Abschnitt 4.3.1).

Die primäre Kopie der Daten: Die App arbeitet immer mit ihr, auch online.
Sie enthält nur die Sammlungen, in denen der Nutzer Mitglied ist (FA-10).

Sechs Tabellen:
- sammlung, eintrag, erfassung: aufgebaut wie auf dem Server
- mitglied:                     Namen der Mitglieder, nur für die Anzeige (Zwischenspeicher)
- aenderungsprotokoll:          noch nicht übertragene Änderungen (Grundlage für Push, FA-13)
- abgleich:                     Anmeldung (Server, Nutzer-ID, Token) und Stand des letzten Abgleichs
"""

import json
import sqlite3
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import datetime
from pathlib import Path

from itertools import groupby

from kennzeichen_client.modell import Eintrag, Erfassung, Mitglied, Operation, Sammlung

# Wird erhöht, wenn sich der Aufbau ändert. Eine ältere Datei wird neu angelegt;
# das ist vertretbar, solange es keine echten Nutzerdaten gibt.
# 1: erste/letzte Erfassung und Löschmarker im Eintrag
# 2: Erfassungen mit eigener Kennung (OR-Set)
# 3: Anmeldung (Server-Adresse, Token) und Namen der Mitglieder für die App
SCHEMA_VERSION = 3

ALTE_TABELLEN = ["aenderungsprotokoll", "mitglied", "erfassung", "eintrag", "sammlung", "abgleich"]

SCHEMA = """
CREATE TABLE IF NOT EXISTS sammlung (
    id           TEXT PRIMARY KEY,
    kriterium    TEXT NOT NULL CHECK (length(kriterium) BETWEEN 1 AND 2),
    bezeichnung  TEXT NOT NULL,
    erstellt_von TEXT NOT NULL
);

-- Gleicher Aufbau wie auf dem Server: Der Eintrag ist nur der Schlüssel aus
-- Sammlung und Kennzeichen, die Angaben stehen in seinen Erfassungen.
CREATE TABLE IF NOT EXISTS eintrag (
    sammlung_id TEXT NOT NULL REFERENCES sammlung (id) ON DELETE CASCADE,
    kennzeichen TEXT NOT NULL,
    PRIMARY KEY (sammlung_id, kennzeichen)
);

-- Zeitpunkte als ISO-Text in UTC. entfernt: 0 = gilt, 1 = entfernt (Löschmarker).
-- "Je Nutzer höchstens eine gültige Erfassung" ist hier bewusst KEINE Bedingung:
-- Beim Abgleich kann kurz eine Erfassung vom zweiten Gerät desselben Nutzers
-- ankommen, bevor die eigene als abgelehnt verworfen ist. Die Regel prüft
-- aktionen.erfassen, der Server erzwingt sie.
CREATE TABLE IF NOT EXISTS erfassung (
    id          TEXT PRIMARY KEY,
    sammlung_id TEXT NOT NULL,
    kennzeichen TEXT NOT NULL,
    erfasst_am  TEXT NOT NULL,
    erfasst_von TEXT NOT NULL,
    entfernt    INTEGER NOT NULL DEFAULT 0 CHECK (entfernt IN (0, 1)),
    FOREIGN KEY (sammlung_id, kennzeichen)
        REFERENCES eintrag (sammlung_id, kennzeichen) ON DELETE CASCADE
);
CREATE INDEX IF NOT EXISTS erfassung_eintrag_idx ON erfassung (sammlung_id, kennzeichen);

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
    erfassungen TEXT,          -- bei loeschen: Kennungen als JSON-Liste
    zeitpunkt   TEXT NOT NULL  -- Gerätezeit der Aktion
);

-- Namen der Mitglieder je Sammlung, damit die App "erfasst von Anna" statt einer
-- UUID anzeigen kann. Wird nach dem Abgleich vom Server aktualisiert.
CREATE TABLE IF NOT EXISTS mitglied (
    sammlung_id   TEXT NOT NULL REFERENCES sammlung (id) ON DELETE CASCADE,
    nutzer_id     TEXT NOT NULL,
    anzeigename   TEXT NOT NULL,
    ist_ersteller INTEGER NOT NULL DEFAULT 0,
    PRIMARY KEY (sammlung_id, nutzer_id)
);

-- Genau eine Zeile: wer ist auf diesem Gerät angemeldet, wie weit ist der Abgleich.
-- Die Datei liegt app-privat; iOS verschlüsselt sie über die Data Protection (NFA-05).
CREATE TABLE IF NOT EXISTS abgleich (
    id         INTEGER PRIMARY KEY CHECK (id = 1),
    server_url TEXT,
    nutzer_id  TEXT,
    token      TEXT,
    stand      TEXT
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
        self._schema_anlegen()

    def _schema_anlegen(self) -> None:
        """Legt die Tabellen an. Eine Datei mit älterem Aufbau wird dabei geleert."""
        version = self.verbindung.execute("PRAGMA user_version").fetchone()[0]
        if version != SCHEMA_VERSION:
            for tabelle in ALTE_TABELLEN:
                self.verbindung.execute(f"DROP TABLE IF EXISTS {tabelle}")
        self.verbindung.executescript(SCHEMA)
        self.verbindung.execute(f"PRAGMA user_version = {SCHEMA_VERSION}")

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

    def anmelden(self, server_url: str, nutzer_id: str, token: str) -> None:
        """Nach der Registrierung: Server, Nutzer und Token merken."""
        self.verbindung.execute(
            "UPDATE abgleich SET server_url = ?, nutzer_id = ?, token = ? WHERE id = 1",
            (server_url, nutzer_id, token),
        )

    def server_url(self) -> str | None:
        return self.verbindung.execute("SELECT server_url FROM abgleich WHERE id = 1").fetchone()[0]

    def server_url_setzen(self, server_url: str) -> None:
        """Z. B. wenn sich die IP des Rechners mit dem Server geändert hat."""
        self.verbindung.execute("UPDATE abgleich SET server_url = ? WHERE id = 1", (server_url,))

    def token(self) -> str | None:
        return self.verbindung.execute("SELECT token FROM abgleich WHERE id = 1").fetchone()[0]

    # --- Namen der Mitglieder (nur Anzeige) ----------------------------------------

    def mitglieder_speichern(self, sammlung_id: str, mitglieder: list[Mitglied]) -> None:
        """Ersetzt die gespeicherten Mitglieder einer Sammlung."""
        with self.transaktion():
            self.verbindung.execute("DELETE FROM mitglied WHERE sammlung_id = ?", (sammlung_id,))
            self.verbindung.executemany(
                "INSERT INTO mitglied (sammlung_id, nutzer_id, anzeigename, ist_ersteller) VALUES (?, ?, ?, ?)",
                [(sammlung_id, m.id, m.anzeigename, int(m.ist_ersteller)) for m in mitglieder],
            )

    def mitglieder(self, sammlung_id: str) -> list[Mitglied]:
        zeilen = self.verbindung.execute(
            """
            SELECT nutzer_id, anzeigename, ist_ersteller FROM mitglied
            WHERE sammlung_id = ? ORDER BY ist_ersteller DESC, anzeigename
            """,
            (sammlung_id,),
        ).fetchall()
        return [Mitglied(i, n, bool(e)) for i, n, e in zeilen]

    def namen(self) -> dict[str, str]:
        """Nutzer-ID -> Anzeigename über alle Sammlungen."""
        return dict(self.verbindung.execute("SELECT nutzer_id, anzeigename FROM mitglied"))

    # --- Stand des letzten Abgleichs ---------------------------------------------

    def stand(self) -> datetime | None:
        """Serverzeit des letzten Pulls (Stand X); None, wenn noch nie abgeglichen wurde."""
        return text_zu_zeit(self.verbindung.execute("SELECT stand FROM abgleich WHERE id = 1").fetchone()[0])

    def stand_setzen(self, stand: datetime | None) -> None:
        self.verbindung.execute("UPDATE abgleich SET stand = ? WHERE id = 1", (zeit_zu_text(stand),))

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
        """Entfernt eine Sammlung samt Einträgen und Erfassungen vom Gerät (z. B. nach Austritt, NFA-03)."""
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

    # --- Einträge und Erfassungen -----------------------------------------------

    _SPALTEN = """e.sammlung_id, e.kennzeichen,
                  f.id, f.erfasst_am, f.erfasst_von, f.entfernt"""

    @staticmethod
    def _zu_eintraegen(zeilen) -> list[Eintrag]:
        """Zeilen aus eintrag JOIN erfassung (nach Eintrag und Kennung sortiert) bündeln."""
        eintraege = []
        for (s_id, kz), gruppe in groupby(zeilen, key=lambda z: z[:2]):
            erfassungen = tuple(
                Erfassung(id_, text_zu_zeit(am), von, bool(entfernt))
                for _, _, id_, am, von, entfernt in gruppe
                if id_ is not None
            )
            eintraege.append(Eintrag(s_id, kz, erfassungen))
        return eintraege

    def eintrag_lesen(self, sammlung_id: str, kennzeichen: str) -> Eintrag | None:
        """Ein Eintrag mit allen Erfassungen, auch den entfernten."""
        zeilen = self.verbindung.execute(
            f"""
            SELECT {self._SPALTEN}
            FROM eintrag e LEFT JOIN erfassung f
                 ON f.sammlung_id = e.sammlung_id AND f.kennzeichen = e.kennzeichen
            WHERE e.sammlung_id = ? AND e.kennzeichen = ?
            ORDER BY f.id
            """,
            (sammlung_id, kennzeichen),
        ).fetchall()
        eintraege = self._zu_eintraegen(zeilen)
        return eintraege[0] if eintraege else None

    def eintrag_schreiben(self, e: Eintrag) -> None:
        """Speichert einen Eintrag samt Erfassungen.

        Erfassungen werden nur hinzugefügt oder als entfernt markiert. Eine bereits
        entfernte Erfassung bleibt entfernt, auch wenn ein älterer Stand
        geschrieben wird (MAX). Zeitpunkt und Person werden übernommen, weil der
        Server einen Zeitpunkt aus der Zukunft kappt (K11).
        """
        with self.transaktion():
            self.verbindung.execute(
                "INSERT OR IGNORE INTO eintrag (sammlung_id, kennzeichen) VALUES (?, ?)",
                (e.sammlung_id, e.kennzeichen),
            )
            self.verbindung.executemany(
                """
                INSERT INTO erfassung (id, sammlung_id, kennzeichen, erfasst_am, erfasst_von, entfernt)
                VALUES (?, ?, ?, ?, ?, ?)
                ON CONFLICT (id) DO UPDATE SET
                    erfasst_am = excluded.erfasst_am,
                    erfasst_von = excluded.erfasst_von,
                    entfernt = max(entfernt, excluded.entfernt)
                """,
                [
                    (f.id, e.sammlung_id, e.kennzeichen, zeit_zu_text(f.erfasst_am), f.erfasst_von, int(f.entfernt))
                    for f in e.erfassungen
                ],
            )

    def eintraege(self, sammlung_id: str) -> list[Eintrag]:
        """Die sichtbaren Einträge einer Sammlung, nach Kennzeichen sortiert (für die Liste)."""
        zeilen = self.verbindung.execute(
            f"""
            SELECT {self._SPALTEN}
            FROM eintrag e LEFT JOIN erfassung f
                 ON f.sammlung_id = e.sammlung_id AND f.kennzeichen = e.kennzeichen
            WHERE e.sammlung_id = ?
            ORDER BY e.kennzeichen, f.id
            """,
            (sammlung_id,),
        ).fetchall()
        return [e for e in self._zu_eintraegen(zeilen) if e.sichtbar]

    def erfassung_verwerfen(self, erfassung_id: str) -> None:
        """Eine Erfassung physisch löschen, etwa weil der Server sie abgelehnt hat.

        Hat der Eintrag danach keine Erfassung mehr, verschwindet auch er.
        """
        with self.transaktion():
            self.verbindung.execute("DELETE FROM erfassung WHERE id = ?", (erfassung_id,))
            self._leere_eintraege_loeschen()

    def eintraege_loeschen(self, sammlung_id: str) -> None:
        """Alle Einträge einer Sammlung samt Erfassungen löschen (vollständiger Abgleich)."""
        self.verbindung.execute("DELETE FROM eintrag WHERE sammlung_id = ?", (sammlung_id,))

    def aufraeumen(self, behalten: set[str]) -> int:
        """Entfernte Erfassungen physisch löschen, die der Server schon kennt (NFA-03).

        behalten: Kennungen, die eine noch nicht übertragene Operation nennt. Diese
        Löschmarker werden noch für den Push gebraucht. Liefert die Zahl der
        gelöschten Erfassungen.
        """
        with self.transaktion():
            entfernt = [z[0] for z in self.verbindung.execute("SELECT id FROM erfassung WHERE entfernt = 1")]
            weg = [(i,) for i in entfernt if i not in behalten]
            self.verbindung.executemany("DELETE FROM erfassung WHERE id = ?", weg)
            self._leere_eintraege_loeschen()
        return len(weg)

    def _leere_eintraege_loeschen(self) -> None:
        self.verbindung.execute(
            """
            DELETE FROM eintrag
            WHERE NOT EXISTS (
                SELECT 1 FROM erfassung f
                WHERE f.sammlung_id = eintrag.sammlung_id AND f.kennzeichen = eintrag.kennzeichen
            )
            """
        )

    # --- Änderungsprotokoll -----------------------------------------------------

    def protokoll_anhaengen(self, op: Operation) -> None:
        self.verbindung.execute(
            """
            INSERT INTO aenderungsprotokoll
                (op_id, art, sammlung_id, kennzeichen, kriterium, bezeichnung, erfassungen, zeitpunkt)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (op.op_id, op.art, op.sammlung_id, op.kennzeichen, op.kriterium, op.bezeichnung,
             None if op.erfassungen is None else json.dumps(list(op.erfassungen)),
             zeit_zu_text(op.zeitpunkt)),
        )

    def ausstehende_operationen(self) -> list[Operation]:
        """Alle noch nicht übertragenen Aktionen in der Reihenfolge, in der sie geschahen."""
        zeilen = self.verbindung.execute(
            """
            SELECT op_id, art, sammlung_id, zeitpunkt, kennzeichen, kriterium, bezeichnung, erfassungen
            FROM aenderungsprotokoll ORDER BY lfd
            """
        ).fetchall()
        return [
            Operation(op_id, art, s_id, text_zu_zeit(zeit), kz, krit, bez,
                      None if ids is None else tuple(json.loads(ids)))
            for op_id, art, s_id, zeit, kz, krit, bez, ids in zeilen
        ]

    def protokoll_entfernen_fuer_sammlung(self, sammlung_id: str) -> None:
        """Ausstehende Operationen einer Sammlung verwerfen (Austritt, Sammlung gelöscht)."""
        self.verbindung.execute("DELETE FROM aenderungsprotokoll WHERE sammlung_id = ?", (sammlung_id,))

    def protokoll_entfernen(self, op_id: str) -> None:
        """Eine Operation aus dem Protokoll nehmen, wenn der Server geantwortet hat."""
        self.verbindung.execute("DELETE FROM aenderungsprotokoll WHERE op_id = ?", (op_id,))

    def anzahl_ausstehend(self) -> int:
        """Zahl der noch nicht übertragenen Änderungen (Anzeige nach FA-13)."""
        return self.verbindung.execute("SELECT count(*) FROM aenderungsprotokoll").fetchone()[0]
