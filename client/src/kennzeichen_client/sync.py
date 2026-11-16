"""Abgleich mit dem Server (Abschnitt 4.3.2): erst Push, dann Pull.

Push: Die Operationen aus dem Änderungsprotokoll gehen in der Reihenfolge, in
      der sie entstanden sind, an den Server. Jede Antwort nimmt die Operation
      aus dem Protokoll; eine abgelehnte wird zusätzlich lokal zurückgenommen.
Pull: Das Gerät übernimmt die Sammlungen und die geänderten Einträge des
      Servers und räumt danach Löschmarker auf, die es nicht mehr braucht.

Die Verbindung nutzt nur die Standardbibliothek (urllib), damit der Client ohne
Abhängigkeiten auskommt und in der iOS-App läuft.
"""

import json
import urllib.error
import urllib.request
from dataclasses import dataclass, field
from datetime import datetime

from kennzeichen_client.aktionen import NichtAngemeldet
from kennzeichen_client.lokale_db import LokaleDatenbank
from kennzeichen_client.modell import Eintrag, Erfassung, Operation, Sammlung
from kennzeichen_client.zusammenfuehren import entfernen, hinzufuegen, vereinigen

# Mehr Operationen nimmt der Server in einer Anfrage nicht an (PushAnfrage).
PAKETGROESSE = 1000


class VerbindungsFehler(Exception):
    """Der Server war nicht erreichbar. Es geht nichts verloren: Das Protokoll
    bleibt, wie es ist, und wird beim nächsten Abgleich erneut gesendet."""


class ServerFehler(Exception):
    """Der Server hat mit einem Fehler geantwortet, z. B. 401 bei ungültigem Token.

    meldung ist der Text, den der Server mitschickt (FastAPI: "detail").
    """

    def __init__(self, status: int, meldung: str = ""):
        super().__init__(f"Server antwortet mit {status}: {meldung}")
        self.status = status
        self.meldung = meldung


class Verbindung:
    """Schickt JSON an den Server und liefert die JSON-Antwort.

    token=None für Anfragen ohne Anmeldung (Registrierung).
    """

    def __init__(self, server_url: str, token: str | None, zeitlimit: float = 15):
        self.server_url = server_url.rstrip("/")
        self.token = token
        self.zeitlimit = zeitlimit

    def anfrage(self, methode: str, pfad: str, daten: dict | None = None):
        """Antwort als dict bzw. list; None bei leerer Antwort (204)."""
        kopf = {"Content-Type": "application/json"}
        if self.token is not None:
            kopf["Authorization"] = f"Bearer {self.token}"
        anfrage = urllib.request.Request(
            self.server_url + pfad,
            data=None if daten is None else json.dumps(daten).encode("utf-8"),
            headers=kopf,
            method=methode,
        )
        try:
            with urllib.request.urlopen(anfrage, timeout=self.zeitlimit) as antwort:
                inhalt = antwort.read()
                return json.loads(inhalt) if inhalt else None
        except urllib.error.HTTPError as fehler:
            raise ServerFehler(fehler.code, _meldung(fehler)) from fehler
        except (urllib.error.URLError, TimeoutError, OSError) as fehler:
            raise VerbindungsFehler(str(fehler)) from fehler

    def post(self, pfad: str, daten: dict) -> dict:
        return self.anfrage("POST", pfad, daten)


def _meldung(fehler: urllib.error.HTTPError) -> str:
    """Die Fehlermeldung aus der Antwort des Servers, sonst der HTTP-Grund."""
    try:
        detail = json.loads(fehler.read()).get("detail")
        if isinstance(detail, str):
            return detail
    except (ValueError, AttributeError, OSError):
        pass
    return str(fehler.reason)


# --- Umwandlung von und nach JSON ------------------------------------------------

def _zeit(text: str | None) -> datetime | None:
    return None if text is None else datetime.fromisoformat(text)


def _op_zu_json(op: Operation) -> dict:
    return {
        "op_id": op.op_id,
        "art": op.art,
        "sammlung_id": op.sammlung_id,
        "zeitpunkt": op.zeitpunkt.isoformat(),
        "kennzeichen": op.kennzeichen,
        "kriterium": op.kriterium,
        "bezeichnung": op.bezeichnung,
        "erfassungen": None if op.erfassungen is None else list(op.erfassungen),
    }


def _sammlung_aus_json(s: dict) -> Sammlung:
    return Sammlung(id=s["id"], kriterium=s["kriterium"], bezeichnung=s["bezeichnung"],
                    erstellt_von=s["erstellt_von"])


def _eintrag_aus_json(e: dict) -> Eintrag:
    erfassungen = sorted(
        (Erfassung(f["id"], _zeit(f["erfasst_am"]), f["erfasst_von"], f["entfernt"]) for f in e["erfassungen"]),
        key=lambda f: f.id,
    )
    return Eintrag(e["sammlung_id"], e["kennzeichen"], tuple(erfassungen))


# --- Push ----------------------------------------------------------------------

@dataclass
class PushBericht:
    angenommen: int = 0
    abgelehnt: list[tuple[Operation, str]] = field(default_factory=list)


def _zuruecknehmen(db: LokaleDatenbank, op: Operation) -> None:
    """Die lokale Wirkung einer abgelehnten Operation rückgängig machen."""
    if op.art == "erfassen":
        # z. B. schon_erfasst (zweites Gerät) oder kein_zugriff (nicht mehr Mitglied)
        db.erfassung_verwerfen(op.op_id)
    elif op.art == "sammlung_anlegen":
        # z. B. id_vergeben; die Einträge darin wurden ebenfalls abgelehnt
        db.sammlung_entfernen(op.sammlung_id)
    # Eine abgelehnte Löschung (praktisch nur kein_zugriff) braucht nichts: Die
    # Sammlung verschwindet beim anschließenden Pull ohnehin vom Gerät.


def push(db: LokaleDatenbank, verbindung: Verbindung) -> PushBericht:
    """Alle ausstehenden Operationen an den Server schicken."""
    bericht = PushBericht()
    operationen = db.ausstehende_operationen()
    for start in range(0, len(operationen), PAKETGROESSE):
        paket = operationen[start:start + PAKETGROESSE]
        antwort = verbindung.post("/sync/push", {"operationen": [_op_zu_json(o) for o in paket]})
        ergebnisse = {e["op_id"]: e for e in antwort["ergebnisse"]}
        with db.transaktion():
            for op in paket:
                ergebnis = ergebnisse.get(op.op_id)
                if ergebnis is None:
                    continue  # ohne Antwort bleibt sie im Protokoll
                if ergebnis["status"] == "abgelehnt":
                    _zuruecknehmen(db, op)
                    bericht.abgelehnt.append((op, ergebnis["grund"]))
                else:
                    bericht.angenommen += 1
                db.protokoll_entfernen(op.op_id)
    return bericht


# --- Pull ----------------------------------------------------------------------

@dataclass
class PullBericht:
    vollstaendig: bool
    eintraege: int
    sammlungen_neu: list[str] = field(default_factory=list)
    sammlungen_weg: list[str] = field(default_factory=list)
    aufgeraeumt: int = 0


def _erneut_anwenden(db: LokaleDatenbank, op: Operation, nutzer_id: str) -> None:
    """Eine noch nicht übertragene Operation nach dem vollständigen Abgleich wieder
    anwenden, damit sie nicht verloren geht."""
    if op.art == "erfassen":
        bisher = db.eintrag_lesen(op.sammlung_id, op.kennzeichen)
        db.eintrag_schreiben(hinzufuegen(bisher, op.sammlung_id, op.kennzeichen,
                                         Erfassung(op.op_id, op.zeitpunkt, nutzer_id)))
    elif op.art == "loeschen":
        bisher = db.eintrag_lesen(op.sammlung_id, op.kennzeichen)
        if bisher is not None:
            db.eintrag_schreiben(entfernen(bisher, op.erfassungen or ()))


def _genannte_kennungen(operationen: list[Operation]) -> set[str]:
    """Kennungen von Erfassungen, die noch ausstehende Operationen brauchen."""
    kennungen = set()
    for op in operationen:
        if op.art == "erfassen":
            kennungen.add(op.op_id)
        elif op.art == "loeschen":
            kennungen.update(op.erfassungen or ())
    return kennungen


def pull(db: LokaleDatenbank, verbindung: Verbindung) -> PullBericht:
    """Sammlungen und geänderte Einträge vom Server übernehmen."""
    nutzer_id = db.nutzer_id()
    stand = db.stand()
    lokale = db.sammlungen()
    antwort = verbindung.post("/sync/pull", {
        "seit": None if stand is None else stand.isoformat(),
        "bekannte_sammlungen": [s.id for s in lokale],
    })

    vom_server = [_sammlung_aus_json(s) for s in antwort["sammlungen"]]
    server_ids = {s.id for s in vom_server}
    lokale_ids = {s.id for s in lokale}
    eintraege = [_eintrag_aus_json(e) for e in antwort["eintraege"]]
    bericht = PullBericht(vollstaendig=antwort["vollstaendig"], eintraege=len(eintraege))

    with db.transaktion():
        ausstehend = db.ausstehende_operationen()
        noch_nicht_gesendet = {op.sammlung_id for op in ausstehend if op.art == "sammlung_anlegen"}

        # 1. Sammlungen: weggefallene samt Daten entfernen (NFA-03), außer gerade
        #    offline angelegte, die der Server noch nicht kennt.
        for s in lokale:
            if s.id not in server_ids and s.id not in noch_nicht_gesendet:
                db.sammlung_entfernen(s.id)
                bericht.sammlungen_weg.append(s.id)
        for s in vom_server:
            db.sammlung_speichern(s)
            if s.id not in lokale_ids:
                bericht.sammlungen_neu.append(s.id)

        # 2. Einträge
        if antwort["vollstaendig"]:
            # Erster Abgleich oder Stand vor der Löschgrenze: Den Stand des
            # Servers übernehmen und eigene, noch nicht gesendete Operationen
            # darauf erneut anwenden.
            for s in vom_server:
                db.eintraege_loeschen(s.id)
            for e in eintraege:
                db.eintrag_schreiben(e)
            for op in ausstehend:
                _erneut_anwenden(db, op, nutzer_id)
        else:
            # Gewöhnlicher Fall: vereinigen. Eigene, noch nicht gesendete
            # Erfassungen bleiben dabei erhalten.
            for e in eintraege:
                db.eintrag_schreiben(vereinigen(db.eintrag_lesen(e.sammlung_id, e.kennzeichen), e))

        # 3. Löschmarker, die der Server schon kennt, werden nicht mehr gebraucht.
        bericht.aufgeraeumt = db.aufraeumen(behalten=_genannte_kennungen(ausstehend))

        # 4. Neuer Stand X (Serverzeit)
        db.stand_setzen(_zeit(antwort["stand"]))
    return bericht


# --- Abgleich --------------------------------------------------------------------

@dataclass
class Abgleich:
    push: PushBericht
    pull: PullBericht


def abgleichen(db: LokaleDatenbank, verbindung: Verbindung) -> Abgleich:
    """Erst die eigenen Änderungen senden, dann die der anderen übernehmen.

    Scheitert der Push an der Verbindung, wird auch nicht gepullt; das Protokoll
    bleibt erhalten und der Abgleich kann einfach wiederholt werden.
    """
    if db.nutzer_id() is None:
        raise NichtAngemeldet("Kein Nutzer angemeldet")
    return Abgleich(push=push(db, verbindung), pull=pull(db, verbindung))
