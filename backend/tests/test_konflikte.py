"""Konflikttests mit mehreren Geräten gegen den echten Server (Konfliktmatrix K1-K14).

Jedes Gerät ist eine eigene lokale Datenbank des Client-Pakets und gleicht über
die echte API ab (FastAPI-TestClient statt Netzwerk). Geprüft wird jeweils das
Ergebnis aus Sicht der Nutzer und, dass nach dem Abgleich alle Geräte genau den
Stand des Servers zeigen. Das ist zugleich der Gleichheitstest: Client und
Server führen nach denselben Regeln zusammen.

Grundlage für die Evaluation (Kapitel 5.2).
"""

import random
import uuid
from datetime import datetime, timedelta, timezone

import pytest

from app import eintraege as server_eintraege
from kennzeichen_client import aktionen, sync
from kennzeichen_client.lokale_db import LokaleDatenbank


def vor(**dauer):
    return datetime.now(timezone.utc) - timedelta(**dauer)


class ApiVerbindung:
    """Steht anstelle von sync.Verbindung und schickt die Anfragen an den TestClient."""

    def __init__(self, client, token):
        self.client = client
        self.token = token

    def post(self, pfad, daten):
        antwort = self.client.post(pfad, json=daten, headers={"Authorization": f"Bearer {self.token}"})
        if antwort.status_code != 200:
            raise sync.ServerFehler(antwort.status_code, antwort.text)
        return antwort.json()


class Geraet:
    """Ein Handy: eigene lokale Datenbank, angemeldet als ein Nutzer."""

    def __init__(self, name, nutzer, client, ordner):
        self.name = name
        self.nutzer_id = nutzer["id"]
        self.db = LokaleDatenbank(ordner / f"{name}.sqlite")
        self.db.nutzer_setzen(nutzer["id"])
        self.verbindung = ApiVerbindung(client, nutzer["header"]["Authorization"].split()[1])

    def erfassen(self, kennzeichen, zeitpunkt=None):
        return aktionen.erfassen(self.db, kennzeichen, zeitpunkt or vor(seconds=1))

    def loeschen(self, sammlung_id, kennzeichen, zeitpunkt=None):
        return aktionen.loeschen(self.db, sammlung_id, kennzeichen, zeitpunkt or vor(seconds=1))

    def abgleichen(self):
        return sync.abgleichen(self.db, self.verbindung)

    def sicht(self, sammlung_id):
        """Was das Gerät zeigt: Kennzeichen -> (angezeigte Erfassung, alle gültigen)."""
        return {
            e.kennzeichen: (e.angezeigt.id, frozenset(f.id for f in e.gueltige))
            for e in self.db.eintraege(sammlung_id)
        }

    def kennzeichen(self, sammlung_id):
        return sorted(self.sicht(sammlung_id))

    def angezeigt_von(self, sammlung_id, kennzeichen):
        (e,) = [e for e in self.db.eintraege(sammlung_id) if e.kennzeichen == kennzeichen]
        return e.angezeigt.erfasst_von


@pytest.fixture
def geraete(client, registriere, tmp_path):
    """geraete("Anna", "Ben") -> Geräte; geraete.zweites(anna) für ein zweites Gerät."""
    erzeugt = []

    def _geraete(*namen):
        neu = [Geraet(n, registriere(n), client, tmp_path) for n in namen]
        erzeugt.extend(neu)
        return neu if len(neu) > 1 else neu[0]

    def zweites(geraet, name):
        g = Geraet.__new__(Geraet)
        g.name, g.nutzer_id = name, geraet.nutzer_id
        g.db = LokaleDatenbank(tmp_path / f"{name}.sqlite")
        g.db.nutzer_setzen(geraet.nutzer_id)
        g.verbindung = ApiVerbindung(client, geraet.verbindung.token)
        erzeugt.append(g)
        return g

    _geraete.zweites = zweites
    yield _geraete
    for g in erzeugt:
        g.db.schliessen()


@pytest.fixture
def einladen(client):
    def _einladen(ersteller, sammlung_id, *gaeste):
        header = {"Authorization": f"Bearer {ersteller.verbindung.token}"}
        for gast in gaeste:
            antwort = client.post(f"/sammlungen/{sammlung_id}/mitglieder",
                                  json={"nutzer_id": gast.nutzer_id}, headers=header)
            assert antwort.status_code == 200, antwort.text
    return _einladen


@pytest.fixture
def server_sicht(db):
    """Was der Server zeigt, in derselben Form wie Geraet.sicht."""

    def _sicht(sammlung_id):
        zeilen = db.execute("SELECT kennzeichen FROM eintrag WHERE sammlung_id = %s", (sammlung_id,)).fetchall()
        sicht = {}
        for (kz,) in zeilen:
            e = server_eintraege.lesen(db, sammlung_id, kz)
            if e.sichtbar:
                sicht[kz] = (str(e.angezeigt.id), frozenset(str(f.id) for f in e.gueltige))
        return sicht

    return _sicht


@pytest.fixture
def gemeinsame_sammlung(geraete, einladen):
    """Anna legt die Sammlung AB an, Ben und Clara sind Mitglieder, alle abgeglichen."""
    anna, ben, clara = geraete("Anna", "Ben", "Clara")
    s = aktionen.sammlung_anlegen(anna.db, "AB", "Familie").id
    anna.abgleichen()
    einladen(anna, s, ben, clara)
    for g in (anna, ben, clara):
        g.abgleichen()
    return s, anna, ben, clara


def alle_abgleichen(*geraete):
    """Zweimal reihum: erst geben alle ihre Änderungen ab, dann holen alle alles."""
    for _ in range(2):
        for g in geraete:
            g.abgleichen()


def assert_gleich(server_sicht, sammlung_id, *geraete):
    erwartet = server_sicht(sammlung_id)
    for g in geraete:
        assert g.sicht(sammlung_id) == erwartet, g.name


# --- K1-K6: Erfassen und Löschen -------------------------------------------------

def test_K1_zwei_erfassen_offline(gemeinsame_sammlung, server_sicht):
    s, anna, ben, clara = gemeinsame_sammlung
    ben.erfassen("D AB 1", vor(minutes=5))
    clara.erfassen("D AB 1", vor(minutes=10))

    alle_abgleichen(anna, ben, clara)

    assert anna.kennzeichen(s) == ["D AB 1"]                 # ein Eintrag (FA-11)
    assert anna.angezeigt_von(s, "D AB 1") == clara.nutzer_id  # der frühere
    assert_gleich(server_sicht, s, anna, ben, clara)


def test_K2_loeschen_trifft_unabhaengige_erfassung(gemeinsame_sammlung, server_sicht):
    """Ben löscht, was er kannte; Clara hat das Auto offline selbst gesehen."""
    s, anna, ben, clara = gemeinsame_sammlung
    anna.erfassen("D AB 1")
    alle_abgleichen(anna, ben, clara)

    ben.loeschen(s, "D AB 1")      # offline, kannte nur Annas Erfassung
    clara.erfassen("D AB 1")       # offline, weiß nichts von der Löschung
    alle_abgleichen(ben, clara, anna)

    assert anna.kennzeichen(s) == ["D AB 1"]                 # Claras Erfassung bleibt (FA-12)
    assert anna.angezeigt_von(s, "D AB 1") == clara.nutzer_id
    assert_gleich(server_sicht, s, anna, ben, clara)


def test_K2_loeschen_entfernt_alles_bekannte(gemeinsame_sammlung, server_sicht):
    s, anna, ben, clara = gemeinsame_sammlung
    anna.erfassen("D AB 1")
    clara.erfassen("D AB 1")
    alle_abgleichen(anna, ben, clara)

    ben.loeschen(s, "D AB 1")      # kannte beide Erfassungen
    alle_abgleichen(ben, anna, clara)

    assert [g.kennzeichen(s) for g in (anna, ben, clara)] == [[], [], []]
    assert_gleich(server_sicht, s, anna, ben, clara)


def test_K3_zwei_loeschen_dasselbe(gemeinsame_sammlung, server_sicht):
    s, anna, ben, clara = gemeinsame_sammlung
    anna.erfassen("D AB 1")
    alle_abgleichen(anna, ben, clara)

    ben.loeschen(s, "D AB 1")
    clara.loeschen(s, "D AB 1")
    berichte = [ben.abgleichen(), clara.abgleichen()]
    alle_abgleichen(anna, ben, clara)

    assert all(b.push.abgelehnt == [] for b in berichte)     # keine Ablehnung, kein Fehler
    assert anna.kennzeichen(s) == []
    assert_gleich(server_sicht, s, anna, ben, clara)


def test_K4_neu_erfasst_nach_loeschung(gemeinsame_sammlung, server_sicht):
    s, anna, ben, clara = gemeinsame_sammlung
    anna.erfassen("D AB 1")
    alle_abgleichen(anna, ben, clara)
    ben.loeschen(s, "D AB 1")
    alle_abgleichen(ben, anna, clara)

    clara.erfassen("D AB 1", vor(seconds=30))
    anna.erfassen("D AB 1", vor(seconds=10))  # Anna darf nach der Löschung wieder
    alle_abgleichen(clara, anna, ben)

    assert ben.kennzeichen(s) == ["D AB 1"]
    assert ben.angezeigt_von(s, "D AB 1") == clara.nutzer_id  # früheste nach der Löschung
    assert_gleich(server_sicht, s, anna, ben, clara)


def test_K5_spaeter_abgleich_ergibt_dasselbe(gemeinsame_sammlung, server_sicht):
    """Clara ist lange offline (innerhalb der Frist) und arbeitet weiter."""
    s, anna, ben, clara = gemeinsame_sammlung
    clara.erfassen("D AB 1", vor(days=5))
    clara.erfassen("D AB 2", vor(days=4))
    clara.loeschen(s, "D AB 2", vor(days=3))
    anna.erfassen("D AB 1", vor(days=2))
    ben.erfassen("D AB 3", vor(days=1))
    alle_abgleichen(anna, ben)

    alle_abgleichen(clara, anna, ben)

    assert anna.kennzeichen(s) == ["D AB 1", "D AB 3"]
    assert anna.angezeigt_von(s, "D AB 1") == clara.nutzer_id
    assert_gleich(server_sicht, s, anna, ben, clara)


def test_K6_antwort_geht_verloren(gemeinsame_sammlung, server_sicht, db):
    """Der Server verarbeitet den Push, die Antwort kommt aber nicht an. Das Gerät
    schickt beim nächsten Abgleich alles erneut."""
    s, anna, ben, clara = gemeinsame_sammlung
    anna.erfassen("D AB 1")
    anna.erfassen("D AB 2")
    anna.loeschen(s, "D AB 2")
    ops = [sync._op_zu_json(o) for o in anna.db.ausstehende_operationen()]
    anna.verbindung.post("/sync/push", {"operationen": ops})   # Antwort "verloren"
    vorher = db.execute("SELECT kennzeichen, geaendert_am FROM eintrag ORDER BY 1").fetchall()

    bericht = anna.abgleichen()

    assert bericht.push.angenommen == 3 and bericht.push.abgelehnt == []
    assert db.execute("SELECT kennzeichen, geaendert_am FROM eintrag ORDER BY 1").fetchall() == vorher
    alle_abgleichen(anna, ben, clara)
    assert_gleich(server_sicht, s, anna, ben, clara)


# --- K7-K10: Sammlungen ------------------------------------------------------------

def test_K7_offline_erfasst_inzwischen_entfernt(gemeinsame_sammlung, server_sicht, client):
    s, anna, ben, clara = gemeinsame_sammlung
    ben.erfassen("D AB 1")                                   # offline
    client.delete(f"/sammlungen/{s}/mitglieder/{ben.nutzer_id}",
                  headers={"Authorization": f"Bearer {anna.verbindung.token}"})

    bericht = ben.abgleichen()

    assert [grund for _, grund in bericht.push.abgelehnt] == ["kein_zugriff"]
    assert bericht.pull.sammlungen_weg == [s]
    assert ben.db.sammlungen() == []                         # lokale Daten weg (NFA-03)
    assert ben.db.anzahl_ausstehend() == 0
    assert server_sicht(s) == {}


def test_K8_offline_erfasst_sammlung_inzwischen_geloescht(gemeinsame_sammlung, client, db):
    s, anna, ben, clara = gemeinsame_sammlung
    ben.erfassen("D AB 1")
    client.delete(f"/sammlungen/{s}", headers={"Authorization": f"Bearer {anna.verbindung.token}"})

    bericht = ben.abgleichen()

    assert [grund for _, grund in bericht.push.abgelehnt] == ["kein_zugriff"]
    assert ben.db.sammlungen() == []
    assert db.execute("SELECT count(*) FROM erfassung").fetchone()[0] == 0


def test_K9_zwei_sammlungen_mit_gleichem_kriterium(geraete, server_sicht):
    anna, ben = geraete("Anna", "Ben")
    sa = aktionen.sammlung_anlegen(anna.db, "AB", "Annas").id
    sb = aktionen.sammlung_anlegen(ben.db, "AB", "Bens").id
    anna.erfassen("D AB 1")
    ben.erfassen("D AB 2")

    alle_abgleichen(anna, ben)

    assert sa != sb
    assert anna.kennzeichen(sa) == ["D AB 1"] and [s.id for s in anna.db.sammlungen()] == [sa]
    assert ben.kennzeichen(sb) == ["D AB 2"] and [s.id for s in ben.db.sammlungen()] == [sb]


def test_K10_kennzeichen_in_mehreren_sammlungen(gemeinsame_sammlung, geraete, einladen, server_sicht):
    s, anna, ben, clara = gemeinsame_sammlung
    s2 = aktionen.sammlung_anlegen(anna.db, "AB", "Uni").id
    anna.abgleichen()
    einladen(anna, s2, ben)
    ben.abgleichen()

    anna.erfassen("D AB 1")                                  # landet in s und s2 (FA-07)
    alle_abgleichen(anna, ben, clara)
    ben.loeschen(s2, "D AB 1")                               # nur in s2 (FA-09)
    alle_abgleichen(ben, anna, clara)

    assert anna.kennzeichen(s) == ["D AB 1"] and anna.kennzeichen(s2) == []
    assert_gleich(server_sicht, s, anna, ben, clara)
    assert_gleich(server_sicht, s2, anna, ben)


# --- K11-K14: Uhren, Frist, mehrere Geräte ---------------------------------------

def test_K11_vorgehende_uhr_wird_gekappt(gemeinsame_sammlung, server_sicht):
    s, anna, ben, clara = gemeinsame_sammlung
    ben.erfassen("D AB 1", datetime.now(timezone.utc) + timedelta(days=1))
    clara.erfassen("D AB 1", vor(minutes=1))

    alle_abgleichen(ben, clara, anna)

    erfassungen = ben.db.eintrag_lesen(s, "D AB 1").erfassungen
    assert all(f.erfasst_am <= datetime.now(timezone.utc) for f in erfassungen)
    assert_gleich(server_sicht, s, anna, ben, clara)


def test_K12_laenger_als_frist_offline(gemeinsame_sammlung, server_sicht, db):
    s, anna, ben, clara = gemeinsame_sammlung
    anna.erfassen("D AB 1")
    alle_abgleichen(anna, ben, clara)
    anna.loeschen(s, "D AB 1")
    anna.abgleichen()
    clara.abgleichen()                                       # Clara erfährt es innerhalb der Frist
    # 40 Tage später: Der Löschmarker ist aufgeräumt, Ben war die ganze Zeit offline.
    db.execute("SET session_replication_role = replica")
    db.execute("UPDATE erfassung SET entfernt_am = now() - interval '40 days' WHERE entfernt_am IS NOT NULL")
    db.execute("SET session_replication_role = origin")
    db.execute("SELECT loeschmarker_aufraeumen()")
    ben.db.stand_setzen(vor(days=40))
    ben.erfassen("D AB 2", vor(days=35))                     # vor der Löschgrenze
    ben.erfassen("D AB 3", vor(days=1))

    bericht = ben.abgleichen()

    assert [grund for _, grund in bericht.push.abgelehnt] == ["zu_alt"]
    assert bericht.pull.vollstaendig
    assert ben.kennzeichen(s) == ["D AB 3"]                  # D AB 1 ist auch bei Ben weg
    alle_abgleichen(anna, ben, clara)
    assert_gleich(server_sicht, s, anna, ben, clara)


def test_K13_derselbe_nutzer_auf_zwei_geraeten(gemeinsame_sammlung, geraete, server_sicht):
    s, anna, ben, clara = gemeinsame_sammlung
    tablet = geraete.zweites(anna, "Annas-Tablet")
    tablet.abgleichen()
    anna.erfassen("D AB 1", vor(minutes=5))                  # beide offline
    tablet.erfassen("D AB 1", vor(minutes=3))

    anna.abgleichen()
    bericht = tablet.abgleichen()

    assert [grund for _, grund in bericht.push.abgelehnt] == ["schon_erfasst"]
    alle_abgleichen(anna, tablet, ben, clara)
    (angezeigt, gueltige) = tablet.sicht(s)["D AB 1"]
    assert len(gueltige) == 1                                # höchstens eine je Nutzer
    assert_gleich(server_sicht, s, anna, tablet, ben, clara)


def test_K14_nachgehende_uhr_beim_loeschen(gemeinsame_sammlung, server_sicht):
    """Der Fall aus dem Feedback: Bens Uhr geht eine Stunde nach. Seine Löschung
    trägt einen Zeitpunkt vor der Erfassung und wirkt trotzdem."""
    s, anna, ben, clara = gemeinsame_sammlung
    anna.erfassen("D AB 1", vor(minutes=1))
    alle_abgleichen(anna, ben, clara)

    ben.loeschen(s, "D AB 1", vor(hours=1))
    alle_abgleichen(ben, anna, clara)

    assert [g.kennzeichen(s) for g in (anna, ben, clara)] == [[], [], []]
    assert_gleich(server_sicht, s, anna, ben, clara)


# --- Zufällige Abläufe (NFA-08) ----------------------------------------------------

@pytest.mark.parametrize("seed", range(20))
def test_zufaellige_ablaeufe_konvergieren(seed, gemeinsame_sammlung, geraete, server_sicht):
    """Vier Geräte erfassen, löschen und gleichen in zufälliger Reihenfolge ab,
    mit falsch gehenden Uhren. Am Ende zeigen alle denselben Stand wie der Server."""
    s, anna, ben, clara = gemeinsame_sammlung
    tablet = geraete.zweites(anna, "Annas-Tablet")
    tablet.abgleichen()
    alle = [anna, tablet, ben, clara]
    zufall = random.Random(seed)
    kennzeichen = ["D AB 1", "D AB 2", "D AB 3"]

    for _ in range(40):
        g = zufall.choice(alle)
        aktion = zufall.random()
        if aktion < 0.45:
            g.erfassen(zufall.choice(kennzeichen), vor(minutes=zufall.randint(0, 600)))
        elif aktion < 0.75:
            sichtbar = g.kennzeichen(s)
            if sichtbar:
                g.loeschen(s, zufall.choice(sichtbar), vor(minutes=zufall.randint(0, 600)))
        else:
            g.abgleichen()

    alle_abgleichen(*alle)

    assert_gleich(server_sicht, s, *alle)
    for g in alle:
        assert g.db.anzahl_ausstehend() == 0
        # Je Nutzer höchstens eine gültige Erfassung, auch auf dem Gerät
        for e in g.db.eintraege(s):
            nutzer = [f.erfasst_von for f in e.gueltige]
            assert len(nutzer) == len(set(nutzer))
