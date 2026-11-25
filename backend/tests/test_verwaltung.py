"""Verwaltung aus Sicht der App: registrieren, einladen, entfernen, austreten,
Sammlung löschen über das Client-Paket gegen den echten Server (Abschnitt 4.1.4)."""

import pytest

from kennzeichen_client import aktionen, sync, verwaltung
from kennzeichen_client.lokale_db import LokaleDatenbank
from kennzeichen_client.sync import ServerFehler

from api_verbindung import ApiVerbindung


@pytest.fixture
def geraet(client, tmp_path):
    """geraet("Anna") registriert über das Client-Paket und liefert (db, verbindung)."""
    offen = []

    def _geraet(name):
        db = LokaleDatenbank(tmp_path / f"{name}.sqlite")
        offen.append(db)
        verwaltung.registrieren(db, "http://testserver", name, verbindung=ApiVerbindung(client, None))
        return db, ApiVerbindung(client, db.token())

    yield _geraet
    for db in offen:
        db.schliessen()


@pytest.fixture
def familie(geraet):
    """Anna legt "Familie" an und gleicht ab; Ben ist registriert, aber kein Mitglied."""
    anna, ben = geraet("Anna"), geraet("Ben")
    s = aktionen.sammlung_anlegen(anna[0], "AB", "Familie").id
    sync.abgleichen(*anna)
    return s, anna, ben


def test_registrieren_speichert_anmeldung(geraet):
    db, verbindung = geraet("Anna")

    assert db.server_url() == "http://testserver"
    assert db.nutzer_id() and db.token()
    assert verbindung.anfrage("GET", "/ich")["anzeigename"] == "Anna"   # Token funktioniert


def test_anmelden_mit_schluessel_auf_neuem_geraet(client, tmp_path, familie):
    """Nach dem Abmelden (oder auf einem zweiten Gerät): Mit dem Zugangsschlüssel
    ist man wieder derselbe Nutzer, und der erste Abgleich holt alle Daten."""
    s, (anna_db, anna), _ = familie
    aktionen.erfassen(anna_db, "D AB 1")
    sync.abgleichen(anna_db, anna)
    neu = LokaleDatenbank(tmp_path / "neu.sqlite")

    nutzer_id = verwaltung.anmelden(neu, "http://testserver", anna_db.token(),
                                    verbindung=ApiVerbindung(client, anna_db.token()))
    bericht = sync.abgleichen(neu, ApiVerbindung(client, neu.token()))

    assert nutzer_id == anna_db.nutzer_id()
    assert bericht.pull.vollstaendig
    assert [e.kennzeichen for e in neu.eintraege(s)] == ["D AB 1"]
    neu.schliessen()


def test_anmelden_mit_falschem_schluessel(client, tmp_path):
    db = LokaleDatenbank(tmp_path / "neu.sqlite")

    with pytest.raises(ServerFehler) as fehler:
        verwaltung.anmelden(db, "http://testserver", "falsch", verbindung=ApiVerbindung(client, "falsch"))

    assert fehler.value.status == 401
    assert db.token() is None and db.nutzer_id() is None    # nichts gespeichert
    db.schliessen()


def test_einladen_und_namen(familie):
    s, (anna_db, anna), (ben_db, ben) = familie

    mitglieder = verwaltung.einladen(anna_db, anna, s, ben_db.nutzer_id())
    sync.abgleichen(ben_db, ben)
    verwaltung.namen_aktualisieren(ben_db, ben)

    assert [m.anzeigename for m in mitglieder] == ["Anna", "Ben"]       # Ersteller zuerst
    assert [x.id for x in ben_db.sammlungen()] == [s]
    assert ben_db.namen() == {anna_db.nutzer_id(): "Anna", ben_db.nutzer_id(): "Ben"}


def test_einladen_unbekannter_nutzer(familie):
    s, (anna_db, anna), _ = familie

    with pytest.raises(ServerFehler) as fehler:
        verwaltung.einladen(anna_db, anna, s, "00000000-0000-0000-0000-000000000000")

    assert fehler.value.status == 404


def test_namen_ueberspringen_noch_nicht_uebertragene_sammlung(familie):
    s, (anna_db, anna), _ = familie
    aktionen.sammlung_anlegen(anna_db, "CD", "Urlaub")                # nur lokal

    verwaltung.namen_aktualisieren(anna_db, anna)                       # kein Fehler

    assert [m.anzeigename for m in anna_db.mitglieder(s)] == ["Anna"]


def test_mitglied_entfernen(familie):
    s, (anna_db, anna), (ben_db, ben) = familie
    verwaltung.einladen(anna_db, anna, s, ben_db.nutzer_id())

    mitglieder = verwaltung.mitglied_entfernen(anna_db, anna, s, ben_db.nutzer_id())

    assert [m.anzeigename for m in mitglieder] == ["Anna"]


def test_beitraege_bleiben_nach_entfernen(familie):
    """FA-05: Endet eine Mitgliedschaft, bleiben die Erfassungen der Person in
    der Sammlung erhalten; sie selbst hat danach keinen Zugriff mehr."""
    s, (anna_db, anna), (ben_db, ben) = familie
    verwaltung.einladen(anna_db, anna, s, ben_db.nutzer_id())
    sync.abgleichen(ben_db, ben)
    aktionen.erfassen(ben_db, "D AB 7")
    sync.abgleichen(ben_db, ben)

    verwaltung.mitglied_entfernen(anna_db, anna, s, ben_db.nutzer_id())
    sync.abgleichen(anna_db, anna)
    sync.abgleichen(ben_db, ben)

    eintrag = anna_db.eintrag_lesen(s, "D AB 7")
    assert eintrag.sichtbar and eintrag.angezeigt.erfasst_von == ben_db.nutzer_id()
    assert s not in [x.id for x in ben_db.sammlungen()]          # Ben sieht sie nicht mehr
    assert ben_db.eintraege(s) == []                               # und hat lokal nichts mehr (NFA-03)


def test_nur_ersteller_entfernt_andere(familie, geraet):
    s, (anna_db, anna), (ben_db, ben) = familie
    clara_db, clara = geraet("Clara")
    for wer in (ben_db, clara_db):
        verwaltung.einladen(anna_db, anna, s, wer.nutzer_id())

    with pytest.raises(ServerFehler) as fehler:
        verwaltung.mitglied_entfernen(ben_db, ben, s, clara_db.nutzer_id())

    assert fehler.value.status == 403


def test_austreten_entfernt_alles_lokal(familie):
    s, (anna_db, anna), (ben_db, ben) = familie
    verwaltung.einladen(anna_db, anna, s, ben_db.nutzer_id())
    sync.abgleichen(ben_db, ben)
    aktionen.erfassen(ben_db, "D AB 1")                                 # noch nicht übertragen

    verwaltung.austreten(ben_db, ben, s)

    assert ben_db.sammlungen() == []
    assert ben_db.anzahl_ausstehend() == 0                              # NFA-03, nichts mehr zu senden


def test_ersteller_kann_nicht_austreten(familie):
    s, (anna_db, anna), _ = familie

    with pytest.raises(ServerFehler) as fehler:
        verwaltung.austreten(anna_db, anna, s)

    assert fehler.value.status == 409
    assert [x.id for x in anna_db.sammlungen()] == [s]                  # lokal unverändert


def test_sammlung_loeschen(familie, db):
    s, (anna_db, anna), _ = familie
    aktionen.erfassen(anna_db, "D AB 1")
    sync.abgleichen(anna_db, anna)

    verwaltung.sammlung_loeschen(anna_db, anna, s)

    assert anna_db.sammlungen() == []
    assert db.execute("SELECT count(*) FROM sammlung").fetchone()[0] == 0
