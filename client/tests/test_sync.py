"""Abgleich des Clients, geprüft gegen einen nachgebauten Server.

Der nachgebaute Server liefert feste Antworten und merkt sich, was das Gerät
geschickt hat. So lässt sich jeder Zweig von Push und Pull einzeln prüfen. Das
Zusammenspiel mit dem echten Server prüfen die Konflikttests im Backend
(backend/tests/test_konflikte.py).
"""

from datetime import datetime, timedelta, timezone

import pytest

from kennzeichen_client import aktionen, sync
from kennzeichen_client.aktionen import NichtAngemeldet
from kennzeichen_client.modell import Sammlung
from kennzeichen_client.sync import VerbindungsFehler

T0 = datetime(2026, 10, 1, 10, 0, tzinfo=timezone.utc)
STAND = "2026-11-10T12:00:00+00:00"
ANNA = "00000000-0000-0000-0000-00000000000a"
BEN = "00000000-0000-0000-0000-00000000000b"
S1 = "00000000-0000-0000-0000-000000000001"


def um(minuten):
    return T0 + timedelta(minutes=minuten)


class NachgebauterServer:
    """Steht anstelle von sync.Verbindung. antworten: Pfad -> Funktion(Anfrage) -> Antwort."""

    def __init__(self, **antworten):
        self.antworten = antworten
        self.anfragen = []

    def post(self, pfad, daten):
        self.anfragen.append((pfad, daten))
        return self.antworten[pfad.strip("/").replace("/", "_")](daten)


def alles_angenommen(daten):
    return {"ergebnisse": [{"op_id": o["op_id"], "status": "angenommen", "grund": None}
                           for o in daten["operationen"]]}


def pull_antwort(sammlungen=(), eintraege=(), vollstaendig=False, stand=STAND):
    return lambda daten: {"stand": stand, "vollstaendig": vollstaendig,
                          "sammlungen": list(sammlungen), "eintraege": list(eintraege)}


def sammlung_json(id_=S1, kriterium="AB"):
    return {"id": id_, "kriterium": kriterium, "bezeichnung": "Familie", "erstellt_von": ANNA}


def eintrag_json(kennzeichen, *erfassungen, sammlung_id=S1):
    """erfassungen: (id, minuten, nutzer, entfernt)"""
    return {"sammlung_id": sammlung_id, "kennzeichen": kennzeichen, "geaendert_am": STAND,
            "erfassungen": [{"id": i, "erfasst_am": um(m).isoformat(), "erfasst_von": n, "entfernt": e}
                            for i, m, n, e in erfassungen]}


@pytest.fixture
def geraet(db):
    """Annas Gerät mit der Sammlung S1 (AB), schon einmal abgeglichen."""
    db.nutzer_setzen(ANNA)
    db.sammlung_speichern(Sammlung(S1, "AB", "Familie", ANNA))
    db.stand_setzen(datetime.fromisoformat("2026-11-09T12:00:00+00:00"))
    return db


def sichtbar(db, sammlung_id=S1):
    return [e.kennzeichen for e in db.eintraege(sammlung_id)]


# --- Push ----------------------------------------------------------------------

def test_push_schickt_protokoll_in_reihenfolge_und_leert_es(geraet):
    aktionen.erfassen(geraet, "D AB 1", um(0))
    aktionen.loeschen(geraet, S1, "D AB 1", um(1))
    server = NachgebauterServer(sync_push=alles_angenommen)

    bericht = sync.push(geraet, server)

    (pfad, daten), = server.anfragen
    assert pfad == "/sync/push"
    assert [o["art"] for o in daten["operationen"]] == ["erfassen", "loeschen"]
    assert daten["operationen"][1]["erfassungen"] == [daten["operationen"][0]["op_id"]]
    assert bericht.angenommen == 2
    assert geraet.anzahl_ausstehend() == 0


def test_push_ohne_ausstehende_operationen_fragt_nicht(geraet):
    server = NachgebauterServer()

    sync.push(geraet, server)

    assert server.anfragen == []


def test_abgelehnte_erfassung_wird_lokal_verworfen(geraet):
    (erfasst,) = aktionen.erfassen(geraet, "D AB 1", um(0))
    op_id = erfasst.eintrag.erfassungen[0].id
    server = NachgebauterServer(sync_push=lambda d: {"ergebnisse": [
        {"op_id": op_id, "status": "abgelehnt", "grund": "schon_erfasst"}]})

    bericht = sync.push(geraet, server)

    assert bericht.abgelehnt[0][1] == "schon_erfasst"
    assert geraet.eintrag_lesen(S1, "D AB 1") is None   # samt leerem Eintrag weg
    assert geraet.anzahl_ausstehend() == 0


def test_abgelehnte_sammlung_wird_lokal_entfernt(geraet):
    neu = aktionen.sammlung_anlegen(geraet, "XY", "Urlaub", um(0))
    aktionen.erfassen(geraet, "K XY 1", um(1))
    server = NachgebauterServer(sync_push=lambda d: {"ergebnisse": [
        {"op_id": d["operationen"][0]["op_id"], "status": "abgelehnt", "grund": "id_vergeben"},
        {"op_id": d["operationen"][1]["op_id"], "status": "abgelehnt", "grund": "kein_zugriff"}]})

    sync.push(geraet, server)

    assert neu not in geraet.sammlungen()
    assert geraet.anzahl_ausstehend() == 0


def test_operation_ohne_antwort_bleibt_im_protokoll(geraet):
    aktionen.erfassen(geraet, "D AB 1", um(0))
    server = NachgebauterServer(sync_push=lambda d: {"ergebnisse": []})

    sync.push(geraet, server)

    assert geraet.anzahl_ausstehend() == 1


def test_viele_operationen_gehen_in_paketen(geraet, monkeypatch):
    monkeypatch.setattr(sync, "PAKETGROESSE", 2)
    for i in range(1, 6):
        aktionen.erfassen(geraet, f"D AB {i}", um(i))
    server = NachgebauterServer(sync_push=alles_angenommen)

    sync.push(geraet, server)

    assert [len(d["operationen"]) for _, d in server.anfragen] == [2, 2, 1]
    assert geraet.anzahl_ausstehend() == 0


def test_verbindungsfehler_laesst_alles_wie_es_ist(geraet):
    aktionen.erfassen(geraet, "D AB 1", um(0))

    def nicht_erreichbar(daten):
        raise VerbindungsFehler("kein Netz")

    with pytest.raises(VerbindungsFehler):
        sync.abgleichen(geraet, NachgebauterServer(sync_push=nicht_erreichbar))

    assert geraet.anzahl_ausstehend() == 1
    assert sichtbar(geraet) == ["D AB 1"]


# --- Pull ----------------------------------------------------------------------

def test_pull_schickt_stand_und_bekannte_sammlungen(geraet):
    server = NachgebauterServer(sync_pull=pull_antwort([sammlung_json()]))

    sync.pull(geraet, server)

    (_, daten), = server.anfragen
    assert daten == {"seit": "2026-11-09T12:00:00+00:00", "bekannte_sammlungen": [S1]}
    assert geraet.stand() == datetime.fromisoformat(STAND)


def test_pull_uebernimmt_fremde_erfassungen(geraet):
    server = NachgebauterServer(sync_pull=pull_antwort(
        [sammlung_json()], [eintrag_json("D AB 7", ("b1", 5, BEN, False))]))

    sync.pull(geraet, server)

    (e,) = geraet.eintraege(S1)
    assert (e.kennzeichen, e.angezeigt.erfasst_von) == ("D AB 7", BEN)


def test_pull_vereinigt_mit_eigener_noch_nicht_gesendeter_erfassung(geraet):
    (erfasst,) = aktionen.erfassen(geraet, "D AB 7", um(0))
    server = NachgebauterServer(sync_pull=pull_antwort(
        [sammlung_json()], [eintrag_json("D AB 7", ("b1", 5, BEN, False))]))

    sync.pull(geraet, server)

    (e,) = geraet.eintraege(S1)
    assert {f.erfasst_von for f in e.erfassungen} == {ANNA, BEN}
    assert e.angezeigt.id == erfasst.eintrag.erfassungen[0].id   # Anna war früher


def test_pull_uebernimmt_entfernung(geraet):
    server = NachgebauterServer(sync_pull=pull_antwort(
        [sammlung_json()], [eintrag_json("D AB 7", ("b1", 5, BEN, False))]))
    sync.pull(geraet, server)

    server.antworten["sync_pull"] = pull_antwort(
        [sammlung_json()], [eintrag_json("D AB 7", ("b1", 5, BEN, True))])
    bericht = sync.pull(geraet, server)

    assert sichtbar(geraet) == []
    assert bericht.aufgeraeumt == 1
    assert geraet.eintrag_lesen(S1, "D AB 7") is None   # Marker physisch weg (NFA-03)


def test_pull_behaelt_marker_einer_noch_nicht_gesendeten_loeschung(geraet):
    server = NachgebauterServer(sync_pull=pull_antwort(
        [sammlung_json()], [eintrag_json("D AB 7", ("b1", 5, BEN, False))]))
    sync.pull(geraet, server)
    aktionen.loeschen(geraet, S1, "D AB 7", um(10))      # noch nicht übertragen

    server.antworten["sync_pull"] = pull_antwort([sammlung_json()])
    sync.pull(geraet, server)

    assert geraet.eintrag_lesen(S1, "D AB 7").erfassungen[0].entfernt
    assert sichtbar(geraet) == []


def test_neue_sammlung_wird_angelegt(geraet):
    s2 = "00000000-0000-0000-0000-000000000002"
    server = NachgebauterServer(sync_pull=pull_antwort(
        [sammlung_json(), sammlung_json(s2, "CD")], [eintrag_json("K CD 1", ("c1", 0, BEN, False), sammlung_id=s2)]))

    bericht = sync.pull(geraet, server)

    assert bericht.sammlungen_neu == [s2]
    assert sichtbar(geraet, s2) == ["K CD 1"]


def test_weggefallene_sammlung_wird_samt_daten_entfernt(geraet):
    aktionen.erfassen(geraet, "D AB 1", um(0))
    sync.push(geraet, NachgebauterServer(sync_push=alles_angenommen))
    server = NachgebauterServer(sync_pull=pull_antwort([]))   # z. B. aus der Sammlung entfernt

    bericht = sync.pull(geraet, server)

    assert bericht.sammlungen_weg == [S1]
    assert geraet.sammlungen() == []
    assert geraet.verbindung.execute("SELECT count(*) FROM erfassung").fetchone()[0] == 0  # NFA-03


def test_offline_angelegte_sammlung_bleibt_bis_zum_push(geraet):
    neu = aktionen.sammlung_anlegen(geraet, "XY", "Urlaub", um(0))
    server = NachgebauterServer(sync_pull=pull_antwort([sammlung_json()]))

    sync.pull(geraet, server)   # Server kennt sie noch nicht

    assert neu in geraet.sammlungen()


def test_vollstaendig_ersetzt_lokale_daten(geraet):
    alt = NachgebauterServer(sync_pull=pull_antwort(
        [sammlung_json()], [eintrag_json("D AB 1", ("a1", 0, ANNA, False))]))
    sync.pull(geraet, alt)
    # Länger als 30 Tage offline: D AB 1 wurde inzwischen gelöscht und aufgeräumt
    server = NachgebauterServer(sync_pull=pull_antwort(
        [sammlung_json()], [eintrag_json("D AB 2", ("b2", 0, BEN, False))], vollstaendig=True))

    bericht = sync.pull(geraet, server)

    assert bericht.vollstaendig
    assert sichtbar(geraet) == ["D AB 2"]


def test_vollstaendig_wendet_ausstehende_operationen_erneut_an(geraet):
    aktionen.erfassen(geraet, "D AB 3", um(0))           # noch nicht übertragen
    server = NachgebauterServer(sync_pull=pull_antwort(
        [sammlung_json()], [eintrag_json("D AB 2", ("b2", 0, BEN, False))], vollstaendig=True))

    sync.pull(geraet, server)

    assert sichtbar(geraet) == ["D AB 2", "D AB 3"]
    assert geraet.anzahl_ausstehend() == 1               # geht beim nächsten Push raus


def test_pull_uebernimmt_vom_server_gekappten_zeitpunkt(geraet):
    """K11: Das Gerät erfasst mit einer vorgehenden Uhr, der Server kappt."""
    zukunft = datetime.now(timezone.utc) + timedelta(days=1)
    (erfasst,) = aktionen.erfassen(geraet, "D AB 7", zukunft)
    id_ = erfasst.eintrag.erfassungen[0].id
    server = NachgebauterServer(sync_pull=pull_antwort(
        [sammlung_json()], [eintrag_json("D AB 7", (id_, 0, ANNA, False))]))

    sync.pull(geraet, server)

    assert geraet.eintrag_lesen(S1, "D AB 7").erfassungen[0].erfasst_am == um(0)


def test_doppelt_gelieferter_eintrag_aendert_nichts(geraet):
    antwort = pull_antwort([sammlung_json()], [eintrag_json("D AB 7", ("b1", 5, BEN, False))])
    server = NachgebauterServer(sync_pull=antwort)
    sync.pull(geraet, server)
    vorher = geraet.eintrag_lesen(S1, "D AB 7")

    sync.pull(geraet, server)                             # z. B. durch die Überlappung

    assert geraet.eintrag_lesen(S1, "D AB 7") == vorher


# --- Abgleich ------------------------------------------------------------------

def test_abgleichen_erst_push_dann_pull(geraet):
    aktionen.erfassen(geraet, "D AB 1", um(0))
    server = NachgebauterServer(sync_push=alles_angenommen, sync_pull=pull_antwort([sammlung_json()]))

    sync.abgleichen(geraet, server)

    assert [p for p, _ in server.anfragen] == ["/sync/push", "/sync/pull"]


def test_abgleichen_ohne_anmeldung(db):
    with pytest.raises(NichtAngemeldet):
        sync.abgleichen(db, NachgebauterServer())


# --- Verbindung (urllib) gegen einen kleinen lokalen HTTP-Server -----------------

@pytest.fixture
def http_server():
    """Ein HTTP-Server im eigenen Thread, der die Anfrage zurückspiegelt.
    Ohne gültiges Token antwortet er mit 401."""
    import json
    import threading
    from http.server import BaseHTTPRequestHandler, HTTPServer

    class Spiegel(BaseHTTPRequestHandler):
        def _antworten(self, code, inhalt=None):
            antwort = b"" if inhalt is None else json.dumps(inhalt).encode()
            self.send_response(code)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(antwort)))
            self.end_headers()
            self.wfile.write(antwort)

        def _bearbeiten(self):
            laenge = int(self.headers.get("Content-Length") or 0)
            daten = json.loads(self.rfile.read(laenge)) if laenge else None
            if self.path == "/offen":                           # ohne Anmeldung
                return self._antworten(201, {"token": self.headers.get("Authorization")})
            if self.headers.get("Authorization") != "Bearer geheim":
                return self._antworten(401, {"detail": "Nicht angemeldet"})
            if self.command == "DELETE":
                return self._antworten(204)
            self._antworten(200, {"methode": self.command, "pfad": self.path, "daten": daten})

        do_GET = do_POST = do_DELETE = _bearbeiten

        def log_message(self, *args):
            pass  # keine Ausgabe im Testlauf

    server = HTTPServer(("127.0.0.1", 0), Spiegel)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    yield f"http://127.0.0.1:{server.server_port}"
    server.shutdown()


def test_verbindung_schickt_json_mit_token(http_server):
    antwort = sync.Verbindung(http_server + "/", "geheim").post("/sync/pull", {"seit": None})

    assert antwort == {"methode": "POST", "pfad": "/sync/pull", "daten": {"seit": None}}


def test_verbindung_get_und_delete(http_server):
    v = sync.Verbindung(http_server, "geheim")

    assert v.anfrage("GET", "/sammlungen") == {"methode": "GET", "pfad": "/sammlungen", "daten": None}
    assert v.anfrage("DELETE", "/sammlungen/1") is None          # 204 ohne Inhalt


def test_verbindung_ohne_token(http_server):
    assert sync.Verbindung(http_server, None).anfrage("POST", "/offen", {}) == {"token": None}


def test_verbindung_ungueltiges_token(http_server):
    with pytest.raises(sync.ServerFehler) as fehler:
        sync.Verbindung(http_server, "falsch").post("/sync/pull", {})

    assert fehler.value.status == 401
    assert fehler.value.meldung == "Nicht angemeldet"            # Text des Servers


def test_verbindung_server_nicht_erreichbar():
    with pytest.raises(VerbindungsFehler):
        sync.Verbindung("http://127.0.0.1:1", "geheim", zeitlimit=2).post("/sync/pull", {})
